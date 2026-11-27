# SQL safety

Sandbox query inputs are restricted to one read query (`SELECT`, read-only `WITH`, or `EXPLAIN` of a read query). SQLite parses and prepares submitted SQL; its authorizer denies writes, schema changes, transaction control, attachment, pragmas, and dangerous file/extension functions. SQLite's `execute()` rejects multiple statements. The lexical gate rejects common unsafe forms early but is not the security boundary.

DDL setup is a separate trusted-input path used to create the isolated in-memory schema and deterministic sample rows. User query SQL runs after schema initialization with the restrictive authorizer enabled. Query execution uses a progress callback deadline and bounded result materialization for benchmarks. The in-memory database is discarded after each operation. SQLite cannot provide a strict memory quota through Python's standard interface, so pathological query memory use is not fully bounded; this is a local simulation sandbox, not a hostile multi-tenant SQL service.

Errors are translated to client-safe validation messages by the API. Read-only validation must stay enabled for every query execution path; privileged DDL/index setup must not be reused for user queries.
