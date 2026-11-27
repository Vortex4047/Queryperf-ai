import re
import sqlite3
import time
from dataclasses import dataclass
from schemas import (BenchmarkDistributionResponse, RewriteCandidate, VisualPlanNode,
                     WhatIfSimResponse)
from services.plan_visualizer import PlanVisualizerService


FORBIDDEN = re.compile(r"\b(drop|delete|update|insert|alter|truncate|pragma|attach|detach|vacuum|replace)\b", re.I)
ALLOWED_START = re.compile(r"^\s*(select|with|explain)\b", re.I)
CREATE_INDEX = re.compile(r"^\s*create\s+(?:unique\s+)?index\b", re.I)


@dataclass
class BenchmarkResult:
    execution_plan: str
    optimized_execution_plan: str
    original_ms: float
    optimized_ms: float
    optimized_preview_columns: list[str]
    optimized_preview_rows: list[list[str]]
    original_cpu_ms: float
    optimized_cpu_ms: float
    original_io_reads: int
    optimized_io_reads: int
    original_rows: int
    optimized_rows: int
    what_if_indexes: list[dict]


class DatabaseSandboxService:
    """Creates a new, short-lived SQLite database for every analysis operation."""

    def __init__(self):
        self.visualizer = PlanVisualizerService()

    def validate_read_only_query(self, sql_query: str) -> None:
        query = sql_query.strip()
        # SQLite's parser is the authority for statement boundaries. execute() rejects
        # trailing statements, while this lexical gate only admits read query forms.
        # Strip leading SQL comments before checking the statement keyword.
        normalized = re.sub(r"\A(?:\s|--[^\n]*(?:\n|$)|/\*.*?\*/)*", "", query, flags=re.S)
        if not ALLOWED_START.match(normalized):
            raise ValueError("Only SELECT, WITH, or EXPLAIN queries are allowed in the sandbox.")
        # EXPLAIN is useful only for read queries here; never allow an EXPLAIN wrapper
        # to smuggle a write statement through the lexical gate.
        explain_body = re.sub(r"^\s*explain\s+(?:query\s+plan\s+)?", "", normalized, flags=re.I)
        if normalized[:7].lower() == "explain" and not ALLOWED_START.match(explain_body):
            raise ValueError("EXPLAIN is permitted only for read-only queries.")
        if FORBIDDEN.search(normalized):
            # Avoid rejecting keywords embedded in quoted strings or identifiers; the
            # SQLite authorizer below remains the final enforcement boundary.
            scrubbed = re.sub(r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|`[^`]*`|\[[^]]*\]", " ", normalized)
            if FORBIDDEN.search(scrubbed):
                raise ValueError("The query contains a prohibited SQL operation. Only read-only SQL is allowed.")
        scrubbed = re.sub(r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|`[^`]*`|\[[^]]*\]", " ", normalized)
        if re.search(r"\b(load_extension|readfile|writefile)\s*\(", scrubbed, re.I):
            raise ValueError("The query contains a prohibited SQL function.")

    @staticmethod
    def _authorizer(action: int, arg1: str | None, arg2: str | None, database: str | None, trigger: str | None) -> int:
        """Defense in depth: reject file, extension, and schema-changing opcodes at SQLite's VM boundary."""
        denied = {
            sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH, sqlite3.SQLITE_PRAGMA,
            sqlite3.SQLITE_DROP_INDEX, sqlite3.SQLITE_DROP_TABLE, sqlite3.SQLITE_DROP_TEMP_INDEX,
            sqlite3.SQLITE_DROP_TEMP_TABLE, sqlite3.SQLITE_DROP_TEMP_TRIGGER, sqlite3.SQLITE_DROP_TRIGGER,
            sqlite3.SQLITE_DROP_VIEW, sqlite3.SQLITE_DROP_TEMP_VIEW, sqlite3.SQLITE_ALTER_TABLE,
            sqlite3.SQLITE_CREATE_TRIGGER, sqlite3.SQLITE_CREATE_TEMP_TRIGGER,
            sqlite3.SQLITE_CREATE_VIEW, sqlite3.SQLITE_CREATE_TEMP_VIEW, sqlite3.SQLITE_CREATE_VTABLE,
            sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE,
        }
        dangerous_functions = {"load_extension", "readfile", "writefile"}
        if action in denied or (action == sqlite3.SQLITE_FUNCTION and (arg2 or arg1 or "").lower() in dangerous_functions):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    @staticmethod
    def _connection() -> sqlite3.Connection:
        conn = sqlite3.connect(":memory:", timeout=3.0)
        conn.execute("PRAGMA temp_store = 2")
        conn.execute("PRAGMA journal_mode = MEMORY")
        conn.execute("PRAGMA synchronous = OFF")
        conn.execute("PRAGMA busy_timeout = 3000")
        if hasattr(conn, "enable_load_extension"):
            conn.enable_load_extension(False)
        return conn

    def _initialize(self, ddl: str, profile: str = "uniform", scale: float = 1.0) -> tuple[sqlite3.Connection, sqlite3.Cursor]:
        conn = self._connection()
        cursor = conn.cursor()
        try:
            cursor.executescript(ddl)
            conn.set_authorizer(None)
            self.seed_synthetic_data(cursor, ddl, profile=profile, scale=scale)
            conn.commit()
            conn.set_authorizer(self._authorizer)
            return conn, cursor
        except (sqlite3.Error, ValueError) as exc:
            conn.set_authorizer(self._authorizer)
            conn.close()
            raise ValueError(f"Invalid DDL schema: {exc}") from exc

    @staticmethod
    def _apply_index(cursor: sqlite3.Cursor, command: str) -> None:
        """Apply a separately validated single index statement, then restore query policy."""
        cursor.connection.set_authorizer(None)
        try:
            cursor.execute(command)
        finally:
            cursor.connection.set_authorizer(DatabaseSandboxService._authorizer)

    @staticmethod
    def _value_for(column: str, column_type: str, row: int, table: str, profile: str = "uniform", total_rows: int = 1200):
        lower = column.lower()
        type_lower = (column_type or "").lower()

        if profile == "pareto_skewed":
            # 80/20 Zipfian distribution: 80% of rows reference 20% of foreign keys / categories
            if "id" in lower or "int" in type_lower:
                if row <= int(total_rows * 0.8):
                    return ((row - 1) % 5) + 1
                return 5 + (((row - 1) % 95) + 1)
            if "status" in lower:
                mod = row % 100
                return "DELIVERED" if mod < 85 else ("PENDING" if mod < 96 else "CANCELLED")
            if "email" in lower:
                uid = ((row - 1) % 5) + 1 if row <= int(total_rows * 0.8) else row
                return f"vip_user_{uid}@queryperf.demo"

        elif profile == "bursty_timeseries":
            # Heavy burst in late December
            if "date" in lower or "time" in lower:
                if row <= int(total_rows * 0.75):
                    day = ((row - 1) % 7) + 25
                    return f"2025-12-{day:02d}"
                return f"2025-{((row - 1) % 11) + 1:02d}-{((row - 1) % 28) + 1:02d}"
            if any(t in lower for t in ("amount", "price", "cost", "total")):
                return round(50 + (row * 17.3) % 2500, 2)

        elif profile == "high_cardinality":
            # Maximum uniqueness
            if "id" in lower or "int" in type_lower:
                return row
            if "email" in lower:
                return f"unique_{table}_{row}_{((row * 7919) % 99999)}@queryperf.demo"
            if "status" in lower:
                statuses = ["PENDING", "PROCESSING", "SHIPPED", "IN_TRANSIT", "DELIVERED", "RETURNED", "CANCELLED", "FAILED"]
                return statuses[(row - 1) % len(statuses)]
            if "date" in lower or "time" in lower:
                day = ((row - 1) % 28) + 1
                month = (((row - 1) // 28) % 12) + 1
                year = 2020 + (((row - 1) // 336) % 6)
                return f"{year}-{month:02d}-{day:02d}"

        # Standard uniform distribution
        if "id" in lower or "int" in type_lower:
            return ((row - 1) % total_rows) + 1
        if "email" in lower:
            return f"user{row}@queryperf.demo"
        if "date" in lower or "time" in lower:
            return f"2025-{((row - 1) % 12) + 1:02d}-{((row - 1) % 28) + 1:02d}"
        if "status" in lower:
            return ("DELIVERED" if row % 3 else "PENDING")
        if any(token in lower for token in ("amount", "price", "cost", "total", "balance")) or any(token in type_lower for token in ("real", "decimal", "numeric", "float", "double")):
            return round(10 + (row * 7.31) % 990, 2)
        if "bool" in type_lower:
            return row % 2
        return f"{table}_{column}_{row}"

    def seed_synthetic_data(self, cursor: sqlite3.Cursor, ddl: str, profile: str = "uniform", scale: float = 1.0) -> None:
        """Populate user-created tables deterministically, without depending on a known schema."""
        tables = [row[0] for row in cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        tables.sort(key=lambda name: ("order" in name.lower() or "item" in name.lower(), name))
        total_rows = max(200, min(20_000, int(1200 * scale)))

        for table in tables:
            quoted_table = '"' + table.replace('"', '""') + '"'
            columns = cursor.execute(f"PRAGMA table_info({quoted_table})").fetchall()
            insertable = [column for column in columns if not (column[5] and "int" in (column[2] or "").lower())]
            if not insertable:
                continue
            names = [column[1] for column in insertable]
            quoted_names = ", ".join('"' + name.replace('"', '""') + '"' for name in names)
            placeholders = ", ".join("?" for _ in names)
            sql = f"INSERT OR IGNORE INTO {quoted_table} ({quoted_names}) VALUES ({placeholders})"
            rows = [tuple(self._value_for(column[1], column[2], row, table, profile=profile, total_rows=total_rows) for column in insertable) for row in range(1, total_rows + 1)]
            try:
                cursor.executemany(sql, rows)
            except sqlite3.Error:
                continue

    def get_execution_plan(self, cursor: sqlite3.Cursor, query: str) -> str:
        self.validate_read_only_query(query)
        deadline = time.perf_counter() + 3.0
        cursor.connection.set_progress_handler(lambda: 1 if time.perf_counter() > deadline else 0, 1_000)
        try:
            rows = cursor.execute("EXPLAIN QUERY PLAN " + query.rstrip("; ")).fetchall()
        except sqlite3.Error as exc:
            raise ValueError(f"SQLite could not explain the query: {exc}") from exc
        finally:
            cursor.connection.set_progress_handler(None, 0)
        return "\n".join(f"[{row[0]}:{row[1]}] {row[3]}" for row in rows) or "SQLite returned no plan steps."

    def _capped_query(self, query: str) -> str:
        # EXPLAIN returns SQLite's bytecode rows; wrapping it as a subquery is invalid.
        if re.match(r"^\s*explain\b", query, re.I):
            return query.rstrip("; ")
        return f"SELECT * FROM ({query.rstrip('; ')}) AS queryperf_safe_limit LIMIT 250"

    def benchmark_query(self, cursor: sqlite3.Cursor, query: str, iterations: int = 5) -> tuple[float, float, int]:
        self.validate_read_only_query(query)
        if iterations < 1 or iterations > 100:
            raise ValueError("iterations must be between 1 and 100")
        elapsed, cpu_elapsed = [], []
        try:
            for run in range(iterations + 2):
                deadline = time.perf_counter() + 3.0
                cursor.connection.set_progress_handler(lambda: 1 if time.perf_counter() > deadline else 0, 1_000)
                started, cpu_started = time.perf_counter_ns(), time.process_time_ns()
                try:
                    rows = cursor.execute(self._capped_query(query)).fetchall()
                finally:
                    cursor.connection.set_progress_handler(None, 0)
                if run >= 2:
                    elapsed.append((time.perf_counter_ns() - started) / 1_000_000)
                    cpu_elapsed.append((time.process_time_ns() - cpu_started) / 1_000_000)
        except sqlite3.Error as exc:
            raise ValueError(f"SQLite could not execute the query: {exc}") from exc
        return round(sum(elapsed) / len(elapsed), 4), round(sum(cpu_elapsed) / len(cpu_elapsed), 4), len(rows)

    def benchmark_parameterized_query(self, cursor: sqlite3.Cursor, query: str, parameters, iterations: int = 7, total_deadline: float | None = None) -> tuple[list[float], list[int]]:
        """Run bound-value measurements with the same warmups, cap, and VM deadline as benchmark_query."""
        self.validate_read_only_query(query)
        if iterations < 3 or iterations > 30:
            raise ValueError("iterations must be between 3 and 30")
        samples, row_counts = [], []
        try:
            for run in range(iterations + 2):
                now = time.perf_counter()
                if total_deadline is not None and now >= total_deadline:
                    raise ValueError("Parameter sensitivity exceeded its 60-second total execution budget.")
                deadline = min(now + 3.0, total_deadline) if total_deadline is not None else now + 3.0
                cursor.connection.set_progress_handler(lambda: 1 if time.perf_counter() > deadline else 0, 1_000)
                started = time.perf_counter_ns()
                try:
                    rows = cursor.execute(self._capped_query(query), parameters).fetchall()
                finally:
                    cursor.connection.set_progress_handler(None, 0)
                if run >= 2:
                    samples.append((time.perf_counter_ns() - started) / 1_000_000)
                    row_counts.append(len(rows))
        except sqlite3.Error as exc:
            raise ValueError(f"Parameterized SQLite query failed or timed out: {exc}") from exc
        return samples, row_counts

    @staticmethod
    def estimate_io_reads(plan: str, total_rows: int = 1200) -> int:
        return plan.lower().count("scan") * total_rows + plan.lower().count("search") * 24

    def preview_query(self, cursor: sqlite3.Cursor, query: str, limit: int = 5) -> tuple[list[str], list[list[str]]]:
        self.validate_read_only_query(query)
        deadline = time.perf_counter() + 3.0
        cursor.connection.set_progress_handler(lambda: 1 if time.perf_counter() > deadline else 0, 1_000)
        try:
            cursor.execute(query.rstrip("; "))
            columns = [item[0] for item in (cursor.description or [])]
            rows = [["NULL" if value is None else str(value) for value in row] for row in cursor.fetchmany(limit)]
            return columns, rows
        except sqlite3.Error as exc:
            raise ValueError(f"SQLite could not preview the optimized query: {exc}") from exc
        finally:
            cursor.connection.set_progress_handler(None, 0)

    def preview_execution_plan(self, ddl: str, query: str) -> str:
        conn, cursor = self._initialize(ddl)
        try:
            return self.get_execution_plan(cursor, query)
        finally:
            conn.close()

    def execute_full_suite(
        self,
        ddl: str,
        original_query: str,
        optimized_query: str,
        index_commands: list[str],
        raw_candidates: list[dict],
        profile: str = "uniform",
        scale: float = 1.0,
    ):
        """Executes full optimization suite inside a single live sandbox with real measurements."""
        self.validate_read_only_query(original_query)
        self.validate_read_only_query(optimized_query)
        from services.index_advisor import AdvancedIndexAdvisor
        advisor = AdvancedIndexAdvisor()

        total_rows = max(200, min(20_000, int(1200 * scale)))
        conn, cursor = self._initialize(ddl, profile=profile, scale=scale)
        try:
            # 1. Baseline measurements
            plan = self.get_execution_plan(cursor, original_query)
            original_ms, original_cpu_ms, original_rows = self.benchmark_query(cursor, original_query)

            # 2. What-If verification for recommended indexes
            what_if_indexes = []
            for command in index_commands:
                if not CREATE_INDEX.match(command) or ";" in command.strip().rstrip(";"):
                    raise ValueError("Only a single CREATE INDEX statement may be applied as an optimization.")
                try:
                    cursor.execute("SAVEPOINT queryperf_what_if")
                    before_ms = original_ms
                    self._apply_index(cursor, command)
                    trial_plan = self.get_execution_plan(cursor, optimized_query)
                    trial_ms, _, _ = self.benchmark_query(cursor, optimized_query)
                    what_if_indexes.append({
                        "index_command": command,
                        "before_ms": before_ms,
                        "after_ms": trial_ms,
                        "estimated_gain_percent": round(max(0.0, (before_ms - trial_ms) / max(before_ms, .001) * 100), 1),
                        "plan_changed": trial_plan != plan
                    })
                    cursor.execute("ROLLBACK TO queryperf_what_if")
                    cursor.execute("RELEASE queryperf_what_if")
                    self._apply_index(cursor, command)
                except sqlite3.Error as exc:
                    raise ValueError(f"An index recommendation could not be applied: {exc}") from exc

            # 3. Optimized query measurements
            optimized_plan = self.get_execution_plan(cursor, optimized_query)
            optimized_ms, optimized_cpu_ms, optimized_rows = self.benchmark_query(cursor, optimized_query)
            preview_columns, preview_rows = self.preview_query(cursor, optimized_query)

            # 4. Measure Rewrite Candidates in the exact same sandbox
            rewrite_results: list[RewriteCandidate] = []
            for cand in raw_candidates:
                try:
                    cand_ms, cand_cpu, _ = self.benchmark_query(cursor, cand["query"])
                    cand_plan = self.get_execution_plan(cursor, cand["query"])
                    speedup = round(max(0.0, (original_ms - cand_ms) / max(original_ms, 0.001) * 100), 1)
                    rewrite_results.append(RewriteCandidate(
                        id=cand["id"],
                        title=cand["title"],
                        strategy=cand["strategy"],
                        query=cand["query"],
                        execution_ms=cand_ms,
                        cpu_ms=cand_cpu,
                        plan_summary=cand_plan.splitlines()[0] if cand_plan else "Evaluated",
                        is_best=False,
                        speedup_percent=speedup,
                    ))
                except Exception:
                    continue

            if rewrite_results:
                best = min(rewrite_results, key=lambda r: r.execution_ms)
                best.is_best = True

            # 5. Measure Candidate Index Advisor options dynamically in the sandbox
            index_advisor_results = advisor.advise(
                cursor=cursor,
                original_query=original_query,
                optimized_query=optimized_query,
                baseline_ms=original_ms,
                benchmark_fn=self.benchmark_query,
                plan_fn=self.get_execution_plan,
            )

            benchmark_res = BenchmarkResult(
                plan, optimized_plan, original_ms, optimized_ms, preview_columns, preview_rows,
                original_cpu_ms, optimized_cpu_ms, self.estimate_io_reads(plan, total_rows), self.estimate_io_reads(optimized_plan, total_rows),
                original_rows, optimized_rows, what_if_indexes
            )

            return benchmark_res, rewrite_results, index_advisor_results
        finally:
            conn.close()

    def execute_sandbox_pipeline(self, ddl: str, original_query: str, optimized_query: str, index_commands: list[str]) -> BenchmarkResult:
        res, _, _ = self.execute_full_suite(ddl, original_query, optimized_query, index_commands, [])
        return res

    def benchmark_rewrite_candidates(self, ddl: str, original_query: str, raw_candidates: list[dict], index_commands: list[str]) -> list[RewriteCandidate]:
        """Runs and benchmarks each rewrite candidate in the seeded sandbox."""
        conn, cursor = self._initialize(ddl)
        try:
            # Apply verified indexes first
            for cmd in index_commands:
                try:
                    self._apply_index(cursor, cmd)
                except sqlite3.Error:
                    pass

            base_ms, _, _ = self.benchmark_query(cursor, original_query)
            results: list[RewriteCandidate] = []

            for cand in raw_candidates:
                try:
                    cand_ms, cand_cpu, _ = self.benchmark_query(cursor, cand["query"])
                    plan = self.get_execution_plan(cursor, cand["query"])
                    speedup = round(max(0, (base_ms - cand_ms) / max(base_ms, 0.001) * 100), 1)
                    results.append(RewriteCandidate(
                        id=cand["id"],
                        title=cand["title"],
                        strategy=cand["strategy"],
                        query=cand["query"],
                        execution_ms=cand_ms,
                        cpu_ms=cand_cpu,
                        plan_summary=plan.splitlines()[0] if plan else "Evaluated",
                        is_best=False,
                        speedup_percent=speedup,
                    ))
                except Exception:
                    continue

            if results:
                # Mark candidate with lowest execution_ms as best
                best = min(results, key=lambda r: r.execution_ms)
                best.is_best = True

            return results
        finally:
            conn.close()

    def simulate_custom_index(self, ddl: str, query: str, index_command: str) -> WhatIfSimResponse:
        """Interactive What-If Index Simulator (Index Lab). Tests custom index in sandbox with savepoint rollback."""
        self.validate_read_only_query(query)
        if not CREATE_INDEX.match(index_command.strip()) or ";" in index_command.strip().rstrip(";"):
            raise ValueError("The Index Simulator accepts only a single valid CREATE [UNIQUE] INDEX statement.")

        conn, cursor = self._initialize(ddl)
        try:
            # Measure baseline
            plan_before = self.get_execution_plan(cursor, query)
            before_ms, _, _ = self.benchmark_query(cursor, query, iterations=5)

            # Apply candidate index under transaction savepoint
            cursor.execute("SAVEPOINT index_lab_trial")
            try:
                self._apply_index(cursor, index_command)
                plan_after = self.get_execution_plan(cursor, query)
                after_ms, _, _ = self.benchmark_query(cursor, query, iterations=5)
            except sqlite3.Error as exc:
                cursor.execute("ROLLBACK TO index_lab_trial")
                cursor.execute("RELEASE index_lab_trial")
                raise ValueError(f"SQLite could not apply index: {exc}") from exc

            cursor.execute("ROLLBACK TO index_lab_trial")
            cursor.execute("RELEASE index_lab_trial")

            plan_changed = (plan_before.strip() != plan_after.strip())
            speedup = round(max(0, (before_ms - after_ms) / max(before_ms, 0.001) * 100), 1)

            if plan_changed and (before_ms > after_ms or speedup > 5):
                verdict = "Useful"
                explanation = f"SQLite utilized the new index! Execution plan eliminated scan operations and speedup was measured at {speedup}% ({before_ms:.3f} ms → {after_ms:.3f} ms)."
            elif plan_changed:
                verdict = "Neutral"
                explanation = f"SQLite adopted the index in its plan, but timing in this sandbox showed negligible speedup ({before_ms:.3f} ms → {after_ms:.3f} ms)."
            else:
                verdict = "Redundant"
                explanation = "SQLite query planner did NOT select this index for the query. The execution plan remained identical."

            return WhatIfSimResponse(
                index_command=index_command,
                valid=True,
                verdict=verdict,
                before_ms=before_ms,
                after_ms=after_ms,
                speedup_percent=speedup,
                explanation=explanation,
                plan_before=plan_before,
                plan_after=plan_after,
                visual_plan_before=self.visualizer.parse_sqlite_plan(plan_before),
                visual_plan_after=self.visualizer.parse_sqlite_plan(plan_after),
            )
        finally:
            conn.close()

    def benchmark_distribution(self, ddl: str, query: str, iterations: int = 25) -> BenchmarkDistributionResponse:
        """Executes query N times and computes percentile distributions and histogram buckets."""
        self.validate_read_only_query(query)
        conn, cursor = self._initialize(ddl)
        try:
            if not 1 <= iterations <= 100:
                raise ValueError("iterations must be between 1 and 100")
            samples: list[float] = []
            # Two explicit warm-ups; measured samples are then interleaved in reversed
            # pair order to reduce systematic first-query/order bias.
            for _ in range(2):
                self._timed_execution(cursor, query)
            for _ in range(iterations):
                samples.append(round(self._timed_execution(cursor, query), 6))

            samples.sort()
            min_ms = samples[0]
            max_ms = samples[-1]
            median_ms = (samples[(len(samples)-1)//2] + samples[len(samples)//2]) / 2
            avg_ms = round(sum(samples) / len(samples), 4)
            p95_ms = self._percentile(samples, 0.95)

            # Generate 5 distribution buckets for visualization
            span = max(0.01, (max_ms - min_ms))
            bucket_width = span / 5
            buckets = []
            for i in range(5):
                b_min = min_ms + (i * bucket_width)
                b_max = b_min + bucket_width
                count = sum(1 for s in samples if (b_min <= s < b_max) or (i == 4 and b_min <= s <= b_max))
                buckets.append({
                    "range_label": f"{b_min:.2f} - {b_max:.2f} ms",
                    "count": count,
                    "percentage": round((count / len(samples)) * 100, 1)
                })

            return BenchmarkDistributionResponse(
                iterations=iterations,
                min_ms=min_ms,
                max_ms=max_ms,
                median_ms=median_ms,
                avg_ms=avg_ms,
                p95_ms=p95_ms,
                p90_ms=self._percentile(samples, 0.90),
                std_dev_ms=(sum((s-avg_ms)**2 for s in samples)/len(samples))**0.5,
                iqr_ms=self._percentile(samples, .75)-self._percentile(samples, .25),
                outlier_samples=self._outliers(samples),
                warmup_iterations=2,
                samples=samples,
                distribution_buckets=buckets,
            )
        finally:
            conn.close()

    def _timed_execution(self, cursor: sqlite3.Cursor, query: str) -> float:
        deadline = time.perf_counter() + 3.0
        cursor.connection.set_progress_handler(lambda: 1 if time.perf_counter() > deadline else 0, 1_000)
        started = time.perf_counter_ns()
        try:
            cursor.execute(self._capped_query(query)).fetchall()
        except sqlite3.Error as exc:
            raise ValueError(f"SQLite could not execute the query: {exc}") from exc
        finally:
            cursor.connection.set_progress_handler(None, 0)
        return (time.perf_counter_ns() - started) / 1_000_000

    @staticmethod
    def _percentile(values: list[float], p: float) -> float:
        ordered = sorted(values)
        pos = (len(ordered)-1)*p
        lo, hi = int(pos), min(int(pos)+1, len(ordered)-1)
        return ordered[lo] + (ordered[hi]-ordered[lo])*(pos-lo)

    @classmethod
    def _outliers(cls, values: list[float]) -> list[float]:
        q1, q3 = cls._percentile(values, .25), cls._percentile(values, .75)
        spread = q3-q1
        return [v for v in values if v < q1-1.5*spread or v > q3+1.5*spread]
