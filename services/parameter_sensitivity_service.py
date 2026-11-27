"""Deterministic parameter sensitivity analysis over the existing SQLite sandbox."""
import math
import re
import statistics
import time
from itertools import product

from schemas import DiscoveredParameter, ParameterSensitivityResponse
from services.db_service import DatabaseSandboxService


PARAM_RE = re.compile(r"\?[0-9]*|[:@$][A-Za-z_][A-Za-z0-9_]*|\$[0-9]+|%s")


def _mask_sql(sql: str) -> str:
    """Blank literals/comments so placeholder and nearby predicate scans ignore them."""
    return re.sub(r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|`[^`]*`|--[^\n]*|/\*.*?\*/", lambda m: " " * len(m.group()), sql, flags=re.S)


class ParameterSensitivityService:
    MAX_PARAMETER_SETS = 24
    MAX_VALUE_BYTES = 4096

    @classmethod
    def discover(cls, query: str) -> list[DiscoveredParameter]:
        masked = _mask_sql(query)
        matches = list(PARAM_RE.finditer(masked))
        if not matches:
            return []
        styles = {"named" if m.group().startswith((":", "@", "$")) and not m.group()[1:].isdigit() else "postgres" if m.group().startswith("$") else "mysql" if m.group() == "%s" else "positional" for m in matches}
        if len(styles) > 1:
            # A mixed placeholder syntax has no safe universal binding map.
            return [DiscoveredParameter(key=m.group(), position=i + 1, style="ambiguous", inferred_type="unknown", mapping_ambiguous=True) for i, m in enumerate(matches)]
        style = next(iter(styles))
        if style == "positional" and any(m.group() == "?" for m in matches) and any(m.group().startswith("?") and m.group() != "?" for m in matches):
            return [DiscoveredParameter(key=m.group(), position=i + 1, style="ambiguous", inferred_type="unknown", mapping_ambiguous=True) for i, m in enumerate(matches)]
        result = []
        seen_named = {}
        pg_max = max((int(m.group()[1:]) for m in matches), default=0) if style == "postgres" else 0
        for i, match in enumerate(matches):
            token = match.group()
            if style == "named":
                key = token[1:]
                pos = i + 1
            elif style == "postgres":
                pos = int(token[1:]); key = str(pos)
            else:
                pos = int(token[1:]) if token.startswith("?") and token[1:].isdigit() else i + 1
                key = str(pos)
            # Infer only a directly adjacent simple-column comparison.
            before, after = masked[max(0, match.start() - 100):match.start()], masked[match.end():match.end() + 100]
            left = re.search(r"([\w.\"`\[\]]+)\s*(=|<>|!=|<=|>=|<|>|\bLIKE\b|\bGLOB\b|\bMATCH\b|\bIN\s*\()\s*$", before, re.I)
            right = re.match(r"\s*(=|<>|!=|<=|>=|<|>|\bLIKE\b|\bGLOB\b)\s*([\w.\"`\[\]]+)", after, re.I)
            column, operator = (None, None)
            if left:
                column, operator = left.group(1).strip('"`[]'), left.group(2).upper()
            elif right:
                operator, column = right.group(1).upper(), right.group(2).strip('"`[]')
            usage = "equality" if operator in {"=", "!=", "<>"} else "range" if operator in {"<", ">", "<=", ">="} else "membership" if operator and operator.startswith("IN") else "pattern" if operator in {"LIKE", "GLOB", "MATCH"} else "unknown"
            previous = next((p for p in result if p.key == key and style in {"named", "postgres"} or p.position == pos and style == "positional" and token.startswith("?") and token[1:].isdigit()), None)
            if previous:
                if (previous.column, previous.operator) != (column, operator):
                    previous.mapping_ambiguous = True
                    previous.column = None
                    previous.operator = None
                    previous.usage = "unknown"
                continue
            result.append(DiscoveredParameter(key=key, position=pos, style=style, inferred_type="unknown", column=column, operator=operator, usage=usage, mapping_ambiguous=style == "ambiguous"))
        # SQLite numbered placeholders are addressed by their explicit position.
        if style == "postgres" and pg_max > 32:
            raise ValueError("Parameter position exceeds the supported maximum (32).")
        if style == "positional" and max((p.position for p in result), default=0) > 32:
            raise ValueError("Parameter position exceeds the supported maximum (32).")
        return result

    @staticmethod
    def _sqlite_query(query: str, parameters: list[DiscoveredParameter]) -> str:
        style = parameters[0].style if parameters else ""
        if style == "postgres":
            return re.sub(r"\$([0-9]+)", r"?\1", query)
        if style == "mysql":
            return query.replace("%s", "?")
        return query

    @classmethod
    def _normalize_set(cls, raw, params):
        if len(params) > 32:
            raise ValueError("Queries may use at most 32 parameters.")
        style = params[0].style if params else ""
        if style == "named":
            if not isinstance(raw, dict) or set(raw) != {p.key for p in params}:
                raise ValueError("Each named parameter set must provide exactly the discovered parameter names.")
            values = {k: v for k, v in raw.items()}
            for k, v in values.items(): cls._validate_value(v, k)
            return values
        if isinstance(raw, dict) or not isinstance(raw, list):
            raise ValueError("Positional parameter sets must be JSON arrays.")
        if style == "postgres":
            required = max((p.position for p in params), default=0)
            if len(raw) != required:
                raise ValueError(f"Each positional set must contain {required} values (including skipped PostgreSQL positions).")
        else:
            required = max((p.position for p in params), default=0) if any(p.position > len(params) for p in params) else len(params)
            if len(raw) != required:
                raise ValueError(f"Each positional set must contain {required} values.")
        for i, value in enumerate(raw): cls._validate_value(value, str(i + 1))
        return tuple(raw)

    @classmethod
    def _validate_value(cls, value, label):
        if value is not None and not isinstance(value, (str, int, float, bool)):
            raise ValueError(f"Parameter {label} must be a scalar string, number, boolean, or null.")
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"Parameter {label} must be finite.")
        if isinstance(value, int) and not isinstance(value, bool) and not -(2**63) <= value < 2**63:
            raise ValueError(f"Parameter {label} is outside SQLite's signed 64-bit integer range.")
        if isinstance(value, str) and len(value.encode("utf-8")) > cls.MAX_VALUE_BYTES:
            raise ValueError(f"Parameter {label} exceeds 4096 UTF-8 bytes.")

    @classmethod
    def _validate_affinity(cls, params, binding):
        for parameter in params:
            declared = parameter.inferred_type.upper()
            if declared in {"", "UNKNOWN", "AFFINITY-UNSPECIFIED"}:
                continue
            value = binding.get(parameter.key) if isinstance(binding, dict) else (binding[parameter.position - 1] if parameter.position <= len(binding) else None)
            if value is None:
                continue
            numeric = any(token in declared for token in ("INT", "REAL", "FLOA", "DOUB", "NUM", "DEC"))
            textual = any(token in declared for token in ("CHAR", "CLOB", "TEXT", "STRING"))
            if numeric and (not isinstance(value, (int, float)) or isinstance(value, bool)):
                raise ValueError(f"Parameter {parameter.key} must be numeric for column type {declared}.")
            if textual and not isinstance(value, str):
                raise ValueError(f"Parameter {parameter.key} must be a string for column type {declared}.")

    @classmethod
    def _generated_sets(cls, cursor, params):
        candidates = []
        cursor.connection.set_authorizer(None)
        try:
            schema_names = [(r[0], r[1], r[2], r[3]) for r in cursor.execute('SELECT m.name, p.name, p."notnull", p.pk FROM sqlite_master m JOIN pragma_table_info(m.name) p WHERE m.type=\'table\' AND m.name NOT LIKE \'sqlite_%\'')]
        finally:
            cursor.connection.set_authorizer(DatabaseSandboxService._authorizer)
        for p in params:
            picks = []
            if not p.mapping_ambiguous and p.column:
                column = p.column
                qualifier = column.rsplit(".", 1)[0] if "." in column else None
                column = column.rsplit(".", 1)[-1]
                hits = [(t, c, nn, pk) for t, c, nn, pk in schema_names if c.lower() == column.lower() and (not qualifier or t.lower() == qualifier.lower())]
                if len(hits) == 1:
                    table, column, notnull, primary_key = hits[0]
                    qtable, qcol = '"' + table.replace('"', '""') + '"', '"' + column.replace('"', '""') + '"'
                    rows = cursor.execute(f"SELECT {qcol}, COUNT(*) FROM {qtable} WHERE {qcol} IS NOT NULL GROUP BY {qcol} ORDER BY COUNT(*) DESC, {qcol} LIMIT 100").fetchall()
                    vals = [row[0] for row in rows]
                    if vals and all(isinstance(value, (int, float)) for value in vals):
                        ordered = sorted(vals)
                        picks = [ordered[0], ordered[len(ordered)//4], ordered[len(ordered)//2], ordered[(3*len(ordered))//4], ordered[-1], vals[0], vals[-1]]
                    elif vals:
                        picks = [vals[0], vals[-1]]
                    if not notnull and not primary_key:
                        picks.append(None)
            # Unknown/ambiguous mappings receive only a safe NULL probe, never a guessed value.
            candidates.append(list(dict.fromkeys(picks)) or [None])

        combinations = []
        baseline = [values[0] for values in candidates]
        combinations.append(tuple(baseline))
        # First vary one parameter at a time so the bounded matrix covers every
        # discovered dimension before spending slots on cross-product pairs.
        for index, values in enumerate(candidates):
            for value in values[1:]:
                candidate = list(baseline)
                candidate[index] = value
                combinations.append(tuple(candidate))
                if len(combinations) >= cls.MAX_PARAMETER_SETS:
                    break
            if len(combinations) >= cls.MAX_PARAMETER_SETS:
                break
        generated = []
        for combination in combinations:
            if params[0].style == "named":
                binding = {parameter.key: value for parameter, value in zip(params, combination)}
            else:
                binding = [None] * max(parameter.position for parameter in params)
                for parameter, value in zip(params, combination):
                    binding[parameter.position - 1] = value
            if binding not in generated:
                generated.append(binding)
            if len(generated) >= cls.MAX_PARAMETER_SETS:
                break
        if len(generated) < cls.MAX_PARAMETER_SETS:
            for combination in product(*candidates):
                if params[0].style == "named":
                    binding = {parameter.key: value for parameter, value in zip(params, combination)}
                else:
                    binding = [None] * max(parameter.position for parameter in params)
                    for parameter, value in zip(params, combination):
                        binding[parameter.position - 1] = value
                if binding not in generated:
                    generated.append(binding)
                if len(generated) >= cls.MAX_PARAMETER_SETS:
                    break
        return generated

    @classmethod
    def analyze(cls, request) -> ParameterSensitivityResponse:
        sandbox = DatabaseSandboxService()
        sandbox.validate_read_only_query(request.query)
        params = cls.discover(request.query)
        if any(p.style == "ambiguous" for p in params):
            raise ValueError("Mixed or ambiguous placeholder styles cannot be benchmarked safely.")
        if not params:
            raise ValueError("No supported SQL parameters were found in the query.")
        if request.strategy == "manual" and not request.parameter_sets:
            raise ValueError("Manual strategy requires at least one parameter set.")
        raw_sets = request.parameter_sets or cls._generated_sets_from_schema(sandbox, request, params)
        if not 1 <= len(raw_sets) <= cls.MAX_PARAMETER_SETS:
            raise ValueError(f"Provide between 1 and {cls.MAX_PARAMETER_SETS} parameter sets.")
        normalized = [cls._normalize_set(item, params) for item in raw_sets]
        conn, cursor = sandbox._initialize(request.ddl_schema, profile=request.workload_profile, scale=request.scale_multiplier)
        try:
            query = cls._sqlite_query(request.query, params)
            skew_ratios = []
            conn.set_authorizer(None)
            try:
                for parameter in params:
                    if parameter.column:
                        matches = []
                        for table_row in cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
                            if "." in parameter.column and table_row[0].lower() != parameter.column.rsplit(".", 1)[0].lower(): continue
                            for col in cursor.execute('PRAGMA table_info("' + table_row[0].replace('"', '""') + '")').fetchall():
                                if col[1].lower() == parameter.column.rsplit(".", 1)[-1].lower(): matches.append((table_row[0], col[1], col[2] or ""))
                        if len(matches) == 1:
                            table, column, declared_type = matches[0]
                            parameter.inferred_type = declared_type or "affinity-unspecified"
                            qtable = '"' + table.replace('"', '""') + '"'
                            qcolumn = '"' + column.replace('"', '""') + '"'
                            frequencies = [row[0] for row in cursor.execute(f"SELECT COUNT(*) FROM {qtable} WHERE {qcolumn} IS NOT NULL GROUP BY {qcolumn}").fetchall()]
                            if len(frequencies) > 1 and statistics.median(frequencies) > 0:
                                skew_ratios.append(max(frequencies) / statistics.median(frequencies))
            finally:
                conn.set_authorizer(sandbox._authorizer)
            for binding in normalized:
                cls._validate_affinity(params, binding)
            samples_by_group = []
            plans = []
            total_deadline = time.perf_counter() + 60.0
            for raw, binding in zip(raw_sets, normalized):
                samples, counts = sandbox.benchmark_parameterized_query(cursor, query, binding, request.iterations, total_deadline=total_deadline)
                try:
                    plan_deadline = min(time.perf_counter() + 3.0, total_deadline)
                    conn.set_progress_handler(lambda: 1 if time.perf_counter() > plan_deadline else 0, 1000)
                    plan = "\n".join(str(row[3]) for row in cursor.execute("EXPLAIN QUERY PLAN " + query.rstrip("; "), binding).fetchall())
                except Exception: plan = None
                finally: conn.set_progress_handler(None, 0)
                plans.append(plan)
                samples_by_group.append((raw, samples, counts))
            rows = []
            for i, (raw, samples, counts) in enumerate(samples_by_group):
                ordered = sorted(samples)
                p95 = ordered[min(len(ordered)-1, math.ceil(.95 * len(ordered))-1)]
                values = raw if isinstance(raw, dict) else {p.key: raw[p.position-1] for p in params}
                rows.append({"parameter_values": values, "execution_count": len(samples), "warmup_count": 2, "total_execution_count": len(samples) + 2, "samples_ms": [round(sample, 4) for sample in samples], "median_ms": round(statistics.median(samples), 4), "p95_ms": round(p95, 4), "stddev_ms": round(statistics.stdev(samples), 4) if len(samples)>1 else 0.0, "result_row_count": counts[-1] if counts else 0, "consistent_row_count": len(set(counts)) <= 1, "status": "success", "query_plan": plans[i]})
            medians = [r["median_ms"] for r in rows]
            baseline = statistics.median(medians) if medians else 0
            cv = (statistics.stdev(medians) / baseline) if len(medians) > 1 and baseline > 0 else None
            ratio = (max(medians) / max(min(medians), 0.001)) if len(medians) > 1 else None
            sufficient = len(rows) >= 2 and request.iterations >= 3
            score = round(min(100.0, 100 * (ratio - 1) / max(ratio, 1)) if sufficient and ratio is not None else 0, 1) if sufficient else None
            observations = []
            potential_data_skew = max(skew_ratios) if skew_ratios else None
            if potential_data_skew is not None and potential_data_skew >= 10:
                observations.append(f"Sandbox column frequencies have a max-to-median ratio of {potential_data_skew:.1f}×; this indicates potential skew in the current sandbox data only.")
            if not request.parameter_sets and request.workload_profile == "pareto_skewed": observations.append("Samples came from the sandbox's configured Pareto-skewed synthetic profile; this does not establish production skew.")
            if ratio is not None and ratio >= 2: observations.append(f"Observed {ratio:.2f}× median latency spread across supplied parameter groups.")
            if cv is not None and cv >= .25: observations.append("Median latency varies materially across groups; this is an observed association, not proof of causation.")
            if any(r["median_ms"] > 0 and r["stddev_ms"] / r["median_ms"] >= .25 for r in rows): observations.append("At least one parameter group has high within-group latency variation (sample standard deviation is at least 25% of its median).")
            if any(not r["consistent_row_count"] for r in rows): observations.append("Result row counts changed across repetitions for at least one parameter group.")
            if any(p.usage == "range" for p in params) and len({r["result_row_count"] for r in rows}) > 1: observations.append("Range-boundary samples returned different row counts, indicating observed boundary-sensitive result volume.")
            if len({plan for plan in plans if plan is not None}) > 1: observations.append("SQLite returned different query-plan text across parameter groups.")
            if not observations: observations.append("No material between-group latency spread was observed in this sandbox run.")
            summary = (f"Sensitivity score {score}/100, computed as 100 × (max median / min median − 1) / (max median / min median)." if sufficient else "Insufficient data: at least two parameter groups and three measured repetitions per group are required for a score.")
            slowest = max(rows, key=lambda row: row["median_ms"])["parameter_values"] if rows else None
            return ParameterSensitivityResponse(status="complete" if sufficient else "insufficient_data", parameters=params, groups=rows, sensitivity_score=score, score_method="Normalized median latency ratio: 100 × (R−1)/R, where R=max(group medians)/min(group medians); capped at 100. Equal medians score 0.", metrics={"median_spread_ratio": round(ratio, 4) if ratio is not None else None, "between_group_cv": round(cv, 4) if cv is not None else None, "potential_data_skew_ratio": round(potential_data_skew, 4) if potential_data_skew is not None else None, "group_count": len(rows), "iterations_per_group": request.iterations}, summary=summary, observations=observations, sample_size_sufficient=sufficient, query_plan=plans[0] if plans and len(set(plans)) == 1 else None, value_source="manual" if request.parameter_sets else "synthetic_sandbox", slowest_parameter_values=slowest)
        finally:
            conn.close()

    @classmethod
    def _generated_sets_from_schema(cls, sandbox, request, params):
        conn, cursor = sandbox._initialize(request.ddl_schema, profile=request.workload_profile, scale=request.scale_multiplier)
        try: return cls._generated_sets(cursor, params)
        finally: conn.close()
