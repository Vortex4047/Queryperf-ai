# Parameter Sensitivity Analyzer

QueryPerf's offline parameter sensitivity endpoint compares repeated execution measurements for multiple inputs in the existing disposable SQLite sandbox. It does not use an external AI service and does not connect to production databases.

## API

`POST /api/parameter-sensitivity`

```json
{
  "ddl_schema": "CREATE TABLE orders (customer_id INTEGER, status TEXT);",
  "query": "SELECT * FROM orders WHERE customer_id = ?",
  "parameter_sets": [[1], [42], [900]],
  "strategy": "manual",
  "iterations": 7,
  "workload_profile": "pareto_skewed",
  "scale_multiplier": 1
}
```

For named parameters use objects keyed by the placeholder name without its prefix, such as `[{"customer": 1}, {"customer": 42}]` for `:customer`. Positional parameters use arrays. If `parameter_sets` is omitted or empty and `strategy` is `auto`, the service may derive up to 24 values from sandbox rows for directly mapped columns. Generated values are synthetic workload samples, not evidence about production data. Manual mode requires at least one set.

Inputs are limited to 24 parameter sets, 32 parameter positions, 30 measured iterations, and 4096 UTF-8 bytes per string value. Values must be scalar JSON strings, numbers, booleans, or null. Each SQL execution has a three-second SQLite VM deadline and the whole benchmark has a 60-second execution budget; two warmups are discarded for every group. Only SELECT/WITH/EXPLAIN read queries accepted by the existing sandbox validator run.

Response groups contain bound parameter values, measured count, two warmup executions, total execution count, per-run samples, median, nearest-rank p95, sample standard deviation, result row count (subject to the existing 250-row benchmark cap), status, consistency flag, and the SQLite query plan where available. `status` is `insufficient_data` and the score is null unless at least two groups and three measured repetitions per group exist.

## Discovery and binding

The analyzer recognizes SQLite `?`, `?NNN`, `:name`, `@name`, and `$name`; PostgreSQL `$1` positional placeholders; and MySQL `%s` positional placeholders. PostgreSQL numbered and MySQL `%s` markers are normalized to SQLite positional bindings because this application executes against SQLite. This is adapter normalization, not a claim that the target dialect has been executed. Mixed placeholder styles are rejected. Named sets must contain exactly all distinct names. Positional set counts are checked before binding; values are passed as SQLite bound parameters and never interpolated into SQL.

Column, operator, and usage inference is intentionally conservative: only a nearby simple column predicate is annotated. Ambiguous or expression-based associations remain unknown. Column types come from SQLite schema metadata when the mapping is unique. In/OR shapes, casts, and complex expressions may not be inferred. Discovery masks quoted strings and comments.

## Value generation

For uniquely mapped columns, the service samples actual rows from the disposable synthetic database. Numeric columns use minimum, quartile, median, three-quarter, maximum, most common, and rare observed values; categorical columns use common and rare observed values. Candidate lists are combined into a deterministic Cartesian matrix capped at 24 sets. It does not synthesize arbitrary value guesses. Nullable mapped columns also receive a NULL probe; when no mapped samples can be derived, NULL is the only non-guessed fallback. SQLite comparison with NULL is valid but may yield no rows. Users should use manual representative values when NULL is not meaningful.

The sandbox workload profile (`uniform`, `pareto_skewed`, `bursty_timeseries`, or `high_cardinality`) controls its deterministic synthetic data. Results describe only that sandbox distribution. They do not establish production selectivity or production latency.

## Measurements and interpretation

The service uses the same in-memory sandbox initialization, read-only authorizer, SQL safety validator, progress timeout, deterministic data seeding, and `perf_counter_ns` measurement approach as QueryPerf's existing benchmarks. Each group receives two warmup executions followed by the requested number of samples. Groups execute in request order. The local sandbox has warm-cache behavior and does not emulate database buffer pools, concurrency, network, prepared statement caches, or a production planner.

The score is an interpretable normalized median spread. Let `R = max(group median) / min(group median)`, with the minimum denominator floored at 0.001 ms. Then `score = min(100, 100 * (R - 1) / R)`. Equal medians yield zero; larger observed spread approaches 100. The report includes `R`, between-group coefficient of variation, group count, and iterations. It is descriptive and is not a significance test or a universal risk grade. For uniquely mapped columns, `potential_data_skew_ratio` is the largest `max(value frequency) / median(value frequency)` observed in the sandbox column distribution. A ratio of at least 10 is described as potential sandbox skew; this measurement does not imply production skew.

High latency values and plan strings are observations. Similar row counts with different times may suggest distribution effects, but correlation does not prove causation. Parameter sniffing or plan instability is not claimed unless plans actually differ in a future adapter that exposes parameterized plans. SQLite's plan text is returned per group where available.

## Examples

SQLite named binding:

```json
{"ddl_schema":"CREATE TABLE t (id INTEGER);","query":"SELECT * FROM t WHERE id=:id","parameter_sets":[{"id":1},{"id":100}],"strategy":"manual","iterations":7}
```

PostgreSQL syntax in this SQLite-backed application:

```json
{"ddl_schema":"CREATE TABLE t (id INTEGER);","query":"SELECT * FROM t WHERE id=$1","parameter_sets":[[1],[100]],"strategy":"manual","iterations":7}
```

The second example is normalized and measured in SQLite, not PostgreSQL. PostgreSQL/MySQL server execution and native server plan inspection are not currently implemented.
