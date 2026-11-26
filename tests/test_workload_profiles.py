import unittest
import sqlite3
from services.db_service import DatabaseSandboxService
from schemas import OptimizationRequest, EngineType
from main import optimize

SAMPLE_DDL = """
CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, name TEXT, email TEXT);
CREATE TABLE orders (order_id INTEGER PRIMARY KEY, customer_id INTEGER, amount REAL, status TEXT, order_date DATE);
"""

class TestWorkloadProfiles(unittest.TestCase):
    def test_pareto_skewed_seeding(self):
        sandbox = DatabaseSandboxService()
        conn, cursor = sandbox._initialize(SAMPLE_DDL, profile="pareto_skewed", scale=1.0)
        try:
            rows = cursor.execute("SELECT customer_id, count(*) FROM orders GROUP BY customer_id ORDER BY count(*) DESC").fetchall()
            # In pareto skew, customer IDs 1..5 should have massive majority of rows
            top_5_counts = sum(r[1] for r in rows if r[0] <= 5)
            self.assertGreaterEqual(top_5_counts, 800)
        finally:
            cursor.close()
            conn.close()

    def test_bursty_timeseries_seeding(self):
        sandbox = DatabaseSandboxService()
        conn, cursor = sandbox._initialize(SAMPLE_DDL, profile="bursty_timeseries", scale=1.0)
        try:
            dec_rows = cursor.execute("SELECT count(*) FROM orders WHERE order_date >= '2025-12-01'").fetchone()[0]
            self.assertGreaterEqual(dec_rows, 800)
        finally:
            cursor.close()
            conn.close()

    def test_scale_multiplier(self):
        sandbox = DatabaseSandboxService()
        conn, cursor = sandbox._initialize(SAMPLE_DDL, profile="uniform", scale=2.0)
        try:
            total_orders = cursor.execute("SELECT count(*) FROM orders").fetchone()[0]
            self.assertEqual(total_orders, 2400)
        finally:
            cursor.close()
            conn.close()

    def test_optimize_with_workload_profile(self):
        req = OptimizationRequest(
            ddl_schema=SAMPLE_DDL,
            slow_query="SELECT * FROM orders WHERE status = 'DELIVERED';",
            workload_profile="pareto_skewed",
            scale_multiplier=1.5,
        )
        res = optimize(req)
        self.assertIsNotNone(res.workload_profile_info)
        self.assertEqual(res.workload_profile_info.profile, "pareto_skewed")
        self.assertEqual(res.workload_profile_info.rows_per_table, 1800)
        self.assertIsNotNone(res.semantic_equivalence)
        self.assertTrue(res.semantic_equivalence.is_equivalent)


if __name__ == "__main__":
    unittest.main()
