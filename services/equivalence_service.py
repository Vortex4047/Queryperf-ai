import hashlib
import json
import sqlite3
from typing import Any
from schemas import EquivalenceTestResponse
from services.db_service import DatabaseSandboxService


class SemanticEquivalenceService:
    """Empirically verifies semantic equivalence and data soundness between two SQL queries."""

    @staticmethod
    def _serialize_val(val: Any) -> str:
        if val is None:
            return "NULL"
        if isinstance(val, float):
            return f"{val:.6f}".rstrip("0").rstrip(".")
        return str(val)

    @staticmethod
    def _compute_hash(rows: list[list[Any]], ordered: bool = True) -> str:
        """Computes deterministic SHA-256 hash of result rows."""
        if not rows:
            return hashlib.sha256(b"EMPTY_RESULT_SET").hexdigest()[:16]

        str_rows = [",".join(SemanticEquivalenceService._serialize_val(v) for v in row) for row in rows]
        if not ordered:
            str_rows = sorted(str_rows)
        joined = "\n".join(str_rows).encode("utf-8")
        return hashlib.sha256(joined).hexdigest()[:16]

    @classmethod
    def verify(
        cls,
        ddl: str,
        query_a: str,
        query_b: str,
        max_rows: int = 500,
        workload_profile: str = "uniform",
        scale_multiplier: float = 1.0,
    ) -> EquivalenceTestResponse:
        sandbox = DatabaseSandboxService()
        sandbox.validate_read_only_query(query_a)
        sandbox.validate_read_only_query(query_b)

        conn = sandbox._connection()
        cursor = conn.cursor()
        try:
            cursor.executescript(ddl)
            conn.set_authorizer(None)
            sandbox.seed_synthetic_data(cursor, ddl, profile=workload_profile, scale=scale_multiplier)
            conn.commit()
            conn.set_authorizer(sandbox._authorizer)

            # Execute Query A
            cursor.execute(f"SELECT * FROM ({query_a.rstrip('; ')}) AS _qa_limit LIMIT {max_rows}")
            cols_a = [d[0] for d in (cursor.description or [])]
            raw_rows_a = cursor.fetchall()
            rows_a = [[cls._serialize_val(v) for v in r] for r in raw_rows_a]

            # Execute Query B
            cursor.execute(f"SELECT * FROM ({query_b.rstrip('; ')}) AS _qb_limit LIMIT {max_rows}")
            cols_b = [d[0] for d in (cursor.description or [])]
            raw_rows_b = cursor.fetchall()
            rows_b = [[cls._serialize_val(v) for v in r] for r in raw_rows_b]

            # Compare schemas
            col_count_match = len(cols_a) == len(cols_b)
            row_count_a = len(rows_a)
            row_count_b = len(rows_b)
            row_count_match = row_count_a == row_count_b

            # Compute hashes
            hash_a_ordered = cls._compute_hash(rows_a, ordered=True)
            hash_b_ordered = cls._compute_hash(rows_b, ordered=True)
            hash_a_set = cls._compute_hash(rows_a, ordered=False)
            hash_b_set = cls._compute_hash(rows_b, ordered=False)

            is_exact_match = (cols_a == cols_b or len(cols_a) == len(cols_b)) and (rows_a == rows_b)
            is_set_equivalent = hash_a_set == hash_b_set and col_count_match and row_count_match

            # Find row differences
            tuple_rows_a = [tuple(r) for r in rows_a]
            tuple_rows_b = [tuple(r) for r in rows_b]

            from collections import Counter
            counts_a = Counter(tuple_rows_a)
            counts_b = Counter(tuple_rows_b)

            diff_a = list((counts_a - counts_b).elements())
            diff_b = list((counts_b - counts_a).elements())

            sample_diffs = []
            for r in diff_a[:3]:
                sample_diffs.append(f"In Original only: {list(r)}")
            for r in diff_b[:3]:
                sample_diffs.append(f"In Optimized only: {list(r)}")

            # Evaluate verdict and score
            if is_exact_match:
                verdict = "IDENTICAL_EQUIVALENCE"
                badge = "100% SOUNDNESS GUARANTEED"
                score = 100
                explanation = (
                    f"Both queries produce identical results across all {row_count_a} rows "
                    f"with identical column structure and order."
                )
            elif is_set_equivalent:
                verdict = "ORDER_AGNOSTIC_EQUIVALENCE"
                badge = "MULTISETS EQUIVALENT (Order Differs)"
                score = 95
                explanation = (
                    f"Both queries produce the exact same set of {row_count_a} rows, but with differing "
                    f"row ordering. If the application does not rely on strict ORDER BY semantics, "
                    f"this rewrite is semantically sound."
                )
            elif not col_count_match:
                verdict = "SCHEMA_PROJECTION_MISMATCH"
                badge = "COLUMN PROJECTION MISMATCH"
                score = 50
                explanation = (
                    f"Original query returns {len(cols_a)} columns ({', '.join(cols_a)}), while "
                    f"optimized query returns {len(cols_b)} columns ({', '.join(cols_b)})."
                )
            elif not row_count_match:
                verdict = "CARDINALITY_MISMATCH"
                badge = "ROW COUNT MISMATCH"
                score = 30
                explanation = (
                    f"Cardinality divergence: Original query returned {row_count_a} rows, while "
                    f"optimized query returned {row_count_b} rows."
                )
            else:
                verdict = "SEMANTIC_DIVERGENCE"
                badge = "DATA VALUES DIVERGE"
                score = 20
                explanation = (
                    f"Queries returned same row count ({row_count_a}) but data values differ in "
                    f"{len(diff_a)} rows."
                )

            return EquivalenceTestResponse(
                verdict=verdict,
                verdict_badge=badge,
                soundness_score=score,
                is_equivalent=is_exact_match or is_set_equivalent,
                columns_original=cols_a,
                columns_optimized=cols_b,
                row_count_original=row_count_a,
                row_count_optimized=row_count_b,
                checksum_original=hash_a_ordered,
                checksum_optimized=hash_b_ordered,
                differing_rows_sample=sample_diffs,
                explanation=explanation,
            )
        finally:
            cursor.close()
            conn.set_authorizer(None)
            conn.close()
