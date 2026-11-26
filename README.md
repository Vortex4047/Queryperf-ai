# QueryPerf

QueryPerf is a SQL performance workbench. It runs read-only queries against a disposable SQLite database, measures baseline and candidate execution, inspects query plans, and records run history.

## Run locally

```sh
python -m pip install -r requirements.txt
uvicorn main:app --reload
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000).

## Workbench

- Write a query and schema in the editor, or load a sample scenario.
- Choose a workload profile and data volume, then run an analysis.
- Review timing, query plan, rewrite candidates, benchmark context, and diagnostics.
- Export the result as JSON or print the report.
- Browse prior runs and translate SQL between SQLite, PostgreSQL, and MySQL dialects.

The browser interface is a static app in `static/`. FastAPI endpoints and analysis services remain in `main.py` and `services/`.
