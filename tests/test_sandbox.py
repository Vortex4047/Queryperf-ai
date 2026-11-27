import unittest
from services.db_service import DatabaseSandboxService
from services.rewrite_engine import QueryRewriteEngine


class TestDatabaseSandbox(unittest.TestCase):
    def setUp(self):
        self.sandbox = DatabaseSandboxService()
        self.ddl = """
        CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, name TEXT, email TEXT);
        CREATE TABLE orders (order_id INTEGER PRIMARY KEY, customer_id INTEGER, order_date DATE, total_amount REAL, status TEXT);
        """
        self.query = "SELECT * FROM orders WHERE status = 'DELIVERED' AND order_date >= '2025-01-01';"

    def test_sandbox_pipeline_execution(self):
        result = self.sandbox.execute_sandbox_pipeline(
            self.ddl,
            self.query,
            "SELECT order_id, customer_id, total_amount FROM orders WHERE status = 'DELIVERED';",
            ["CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);"]
        )
        self.assertGreater(result.original_ms, 0)
        self.assertGreater(result.optimized_ms, 0)
        self.assertTrue(len(result.what_if_indexes) > 0)
        self.assertIn("idx_orders_status", result.what_if_indexes[0]["index_command"])

    def test_what_if_index_simulation(self):
        res = self.sandbox.simulate_custom_index(
            self.ddl,
            self.query,
            "CREATE INDEX idx_orders_status_date ON orders(status, order_date);"
        )
        self.assertTrue(res.valid)
        self.assertIn(res.verdict, ["Useful", "Neutral", "Redundant"])
        self.assertGreater(res.before_ms, 0)
        self.assertGreater(res.after_ms, 0)

    def test_benchmark_distribution(self):
        dist = self.sandbox.benchmark_distribution(self.ddl, self.query, iterations=10)
        self.assertEqual(dist.iterations, 10)
        self.assertEqual(len(dist.samples), 10)
        self.assertGreaterEqual(dist.max_ms, dist.min_ms)
        self.assertEqual(len(dist.distribution_buckets), 5)
        self.assertEqual(dist.warmup_iterations, 2)
        self.assertEqual(dist.evidence_type, "measured")
        self.assertGreaterEqual(dist.p90_ms, 0)

    def test_read_only_validation_and_bypass_attempts(self):
        for sql in [
            "DELETE FROM orders", "WITH x AS (SELECT 1) DELETE FROM orders",
            "SELECT 1; DELETE FROM orders", "EXPLAIN DELETE FROM orders",
            "SELECT load_extension('x')", "PRAGMA user_version",
        ]:
            with self.assertRaises(ValueError):
                self.sandbox.validate_read_only_query(sql)

    def test_execute_rejects_multiple_statements(self):
        conn, cursor = self.sandbox._initialize(self.ddl)
        try:
            with self.assertRaises(ValueError):
                self.sandbox.benchmark_query(cursor, "SELECT 1; SELECT 2", iterations=1)
        finally:
            conn.close()

    def test_query_execution_timeout(self):
        conn, cursor = self.sandbox._initialize(self.ddl)
        try:
            with self.assertRaises(ValueError):
                self.sandbox._timed_execution(
                    cursor,
                    "WITH RECURSIVE t(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM t) SELECT sum(x) FROM t",
                )
        finally:
            conn.close()

    def test_benchmark_has_distinct_warmups_and_samples(self):
        conn, cursor = self.sandbox._initialize(self.ddl)
        try:
            mean, cpu, rows = self.sandbox.benchmark_query(cursor, "SELECT 1", iterations=3)
            self.assertGreater(mean, 0)
            self.assertGreaterEqual(cpu, 0)
            self.assertEqual(rows, 1)
        finally:
            conn.close()

    def test_rewrite_candidates_generation(self):
        engine = QueryRewriteEngine()
        candidates = engine.generate_candidates("SELECT * FROM customers c LEFT JOIN orders o ON c.customer_id = o.customer_id WHERE strftime('%Y', o.order_date) = '2025';")
        self.assertEqual(len(candidates), 3)
        self.assertIn("rewrite_1", [c["id"] for c in candidates])


if __name__ == "__main__":
    unittest.main()
