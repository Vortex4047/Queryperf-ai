# QueryPerf AI

QueryPerf AI is a browser-based SQL performance workbench. It runs queries in an isolated SQLite sandbox, compares baseline and optimized candidates, inspects execution plans, and combines measured results with deterministic diagnostics.

The interface is served by FastAPI from `static/`. Query execution uses synthetic data created from the schema supplied with each request; QueryPerf does not connect to an external production database.

## Features

- Benchmark a query and suggested rewrites against generated data and workload profiles.
- Inspect execution plans, query complexity, anti-patterns, index suggestions, and migration SQL.
- Explore index changes with what-if simulation and index storage/write-overhead estimates.
- Compare queries for semantic equivalence and review performance history and dashboard summaries.
- Generate SQL from a natural-language prompt, translate SQL between SQLite, PostgreSQL, and MySQL, and inspect benchmark distributions.
- Review additional diagnostics such as performance predictions, root-cause trees, and performance cliffs.
- Export or print analysis reports from the browser interface.

## Requirements

- Python 3.10 or newer
- pip

## Run locally

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
uvicorn main:app --reload
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). FastAPI's interactive API documentation is available at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs).

On Windows, activate the environment with `.venv\Scripts\activate`.

## API overview

All request and response payloads are defined in `schemas.py`. The main endpoints are:

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Health check and service version |
| `GET` | `/api/history` | List saved query analysis runs |
| `GET` | `/api/dashboard` | Summarize saved run history |
| `POST` | `/api/schema-completions` | Return tables and columns for editor completion |
| `POST` | `/api/optimize` | Analyze, benchmark, and report on a query |
| `POST` | `/api/what-if` | Simulate a proposed index |
| `POST` | `/api/benchmark-distribution` | Run repeated benchmarks and return a distribution |
| `POST` | `/api/equivalence-test` | Compare query result sets for semantic equivalence |
| `POST` | `/api/index-overhead` | Estimate index storage and write overhead |
| `POST` | `/api/nl-to-sql` | Convert a natural-language prompt into SQL |
| `POST` | `/api/transpile` | Translate SQL between supported dialects |
| `POST` | `/api/battle` | Compare candidate queries in the optimization arena |
| `POST` | `/api/cliff-detector` | Detect performance changes across data scale |

The interactive reference at `/docs` includes each endpoint's exact request and response schema.

## Project layout

```text
.
├── api/
│   └── routes.py       # FastAPI route handlers
├── services/           # Query analysis, sandbox, benchmarking, and diagnostics
├── static/             # Browser application (HTML, CSS, JavaScript)
├── tests/              # unittest-based regression and service tests
├── main.py             # FastAPI application, middleware, and server entry point
├── schemas.py          # Pydantic API request and response models
└── requirements.txt    # Python runtime dependencies
```

`main.py` remains the ASGI entry point used by local Uvicorn and the Vercel configuration. HTTP handlers live in `api/routes.py`; domain logic belongs in focused modules under `services/`. The history store uses `.queryperf_history.sqlite` locally and a writable temporary directory in serverless environments. Set `QUERYPERF_DB_PATH` to override the history database location.

## Tests

Run the test suite with:

```sh
python -m unittest discover -s tests -v
```

The tests cover API handlers, the SQLite sandbox, workload profiles, SQL linting and transpilation, plan visualization, equivalence checks, and serverless storage behavior.

## Deployment notes

The repository includes `vercel.json` for Python serverless deployment. Configure `ALLOWED_ORIGINS` as a comma-separated list when serving the API from a different browser origin. The API only accepts `GET` and `POST`, limits request bodies to 150 KB, and applies an in-memory per-client request limit; use an upstream gateway for distributed rate limiting in multi-instance deployments.
