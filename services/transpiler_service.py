import re
from schemas import EngineType, TranspileResponse


class SQLTranspilerService:
    """Transpiles SQL queries and DDL across SQLite, PostgreSQL, and MySQL dialects with optimization hints."""

    @classmethod
    def transpile(
        cls,
        sql: str,
        from_engine: EngineType = EngineType.SQLITE,
        to_engine: EngineType = EngineType.POSTGRES,
        indexes: list[str] | None = None,
    ) -> TranspileResponse:
        transpiled = sql.strip()
        hints: list[str] = []
        planner_notes: list[str] = []

        # If already same engine, return formatted
        if from_engine == to_engine:
            return TranspileResponse(
                target_engine=to_engine,
                transpiled_sql=transpiled,
                transpiled_indexes=indexes or [],
                dialects_hints=["Source and target engines are identical."],
                planner_differences=["No dialect translation needed."],
            )

        # 1. Date/Time function conversions
        if from_engine == EngineType.SQLITE:
            if to_engine == EngineType.POSTGRES:
                # strftime('%Y', col) -> TO_CHAR(col, 'YYYY') or EXTRACT(YEAR FROM col)
                transpiled = re.sub(
                    r"strftime\s*\(\s*['\"]%Y['\"]\s*,\s*([^)]+)\)",
                    r"EXTRACT(YEAR FROM \1)",
                    transpiled,
                    flags=re.IGNORECASE,
                )
                transpiled = re.sub(
                    r"strftime\s*\(\s*['\"]%Y-%m-%d['\"]\s*,\s*([^)]+)\)",
                    r"TO_CHAR(\1, 'YYYY-MM-DD')",
                    transpiled,
                    flags=re.IGNORECASE,
                )
                transpiled = re.sub(
                    r"strftime\s*\(\s*['\"]%m['\"]\s*,\s*([^)]+)\)",
                    r"EXTRACT(MONTH FROM \1)",
                    transpiled,
                    flags=re.IGNORECASE,
                )
                # date('now', '-X days')
                transpiled = re.sub(
                    r"date\s*\(\s*['\"]now['\"]\s*,\s*['\"]-(\d+)\s+days?['\"]\s*\)",
                    r"(CURRENT_DATE - INTERVAL '\1 days')",
                    transpiled,
                    flags=re.IGNORECASE,
                )
                # Case-insensitive LIKE -> ILIKE
                transpiled = re.sub(
                    r"\b([a-zA-Z0-9_.]+)\s+LIKE\s+('%[^']*%')",
                    r"\1 ILIKE \2",
                    transpiled,
                    flags=re.IGNORECASE,
                )
                hints.append("Converted SQLite strftime() to PostgreSQL EXTRACT()/TO_CHAR() for native temporal index support.")
                hints.append("Converted ASCII case-insensitive LIKE to PostgreSQL ILIKE operator.")
                planner_notes.append("PostgreSQL optimizer uses Bitmap Heap Scan when multiple indexes match; ensure 'work_mem' is sized properly for large sorting sets.")

            elif to_engine == EngineType.MYSQL:
                # strftime('%Y', col) -> YEAR(col)
                transpiled = re.sub(
                    r"strftime\s*\(\s*['\"]%Y['\"]\s*,\s*([^)]+)\)",
                    r"YEAR(\1)",
                    transpiled,
                    flags=re.IGNORECASE,
                )
                transpiled = re.sub(
                    r"strftime\s*\(\s*['\"]%Y-%m-%d['\"]\s*,\s*([^)]+)\)",
                    r"DATE_FORMAT(\1, '%Y-%m-%d')",
                    transpiled,
                    flags=re.IGNORECASE,
                )
                # || concat -> CONCAT
                transpiled = re.sub(
                    r"([a-zA-Z0-9_.'\"]+)\s*\|\|\s*([a-zA-Z0-9_.'\"]+)",
                    r"CONCAT(\1, \2)",
                    transpiled,
                )
                hints.append("Converted SQLite strftime() to MySQL YEAR() and DATE_FORMAT().")
                hints.append("Converted pipe concatenation (||) to MySQL CONCAT() function.")
                planner_notes.append("MySQL InnoDB relies heavily on leftmost prefix index rules and filesort buffers; consider covering indexes to avoid table lookups.")

        elif from_engine == EngineType.POSTGRES:
            if to_engine == EngineType.SQLITE:
                transpiled = re.sub(r"ILIKE", "LIKE", transpiled, flags=re.IGNORECASE)
                transpiled = re.sub(
                    r"EXTRACT\s*\(\s*YEAR\s+FROM\s+([^)]+)\)",
                    r"strftime('%Y', \1)",
                    transpiled,
                    flags=re.IGNORECASE,
                )
                transpiled = re.sub(
                    r"TO_CHAR\s*\(\s*([^,]+)\s*,\s*['\"]YYYY['\"]\s*\)",
                    r"strftime('%Y', \1)",
                    transpiled,
                    flags=re.IGNORECASE,
                )
                hints.append("Converted PostgreSQL ILIKE to SQLite standard LIKE.")
                hints.append("Converted PostgreSQL EXTRACT/TO_CHAR to SQLite strftime().")
                planner_notes.append("SQLite in-memory sandbox uses single-threaded execution with transient temporary B-trees for unindexed ORDER BY.")

        # Transpile index statements
        transpiled_indexes: list[str] = []
        for cmd in (indexes or []):
            cmd_clean = cmd.strip().rstrip(";")
            if to_engine == EngineType.POSTGRES:
                # CREATE INDEX CONCURRENTLY IF NOT EXISTS idx ON tbl USING btree (cols);
                if "CONCURRENTLY" not in cmd_clean.upper():
                    cmd_clean = re.sub(
                        r"CREATE\s+INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)\s+ON\s+(\w+)\s*\(([^)]+)\)",
                        r"CREATE INDEX CONCURRENTLY IF NOT EXISTS \1 ON \2 USING btree (\3)",
                        cmd_clean,
                        flags=re.IGNORECASE,
                    )
            elif to_engine == EngineType.MYSQL:
                # ALTER TABLE tbl ADD INDEX idx (cols);
                match = re.search(r"CREATE\s+INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)\s+ON\s+(\w+)\s*\(([^)]+)\)", cmd_clean, re.IGNORECASE)
                if match:
                    idx_name, tbl_name, cols = match.groups()
                    cmd_clean = f"ALTER TABLE {tbl_name} ADD INDEX {idx_name} ({cols})"
            transpiled_indexes.append(cmd_clean + ";")

        if not hints:
            hints.append("Standard ANSI SQL query syntax is compatible with target engine.")

        return TranspileResponse(
            target_engine=to_engine,
            transpiled_sql=transpiled,
            transpiled_indexes=transpiled_indexes,
            dialects_hints=hints,
            planner_differences=planner_notes or ["Execution planner differences are minimal for standard relational projections."],
        )

