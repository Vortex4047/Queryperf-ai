import unittest
from services.index_overhead_service import IndexOverheadService
from main import index_overhead_endpoint
from schemas import IndexOverheadRequest

SAMPLE_DDL = """
CREATE TABLE orders (order_id INTEGER PRIMARY KEY, customer_id INTEGER, amount REAL, status TEXT);
"""

class TestIndexOverhead(unittest.TestCase):
    def test_no_indexes(self):
        res = IndexOverheadService.estimate_overhead(SAMPLE_DDL, [], total_rows=1200)
        self.assertEqual(res.total_index_size_kb, 0.0)
        self.assertEqual(res.deployment_verdict, "NO_INDEXES_APPLIED")

    def test_single_index_overhead(self):
        cmds = ["CREATE INDEX idx_orders_cust ON orders(customer_id);"]
        res = IndexOverheadService.estimate_overhead(SAMPLE_DDL, cmds, total_rows=5000, read_speedup_percent=85.0)
        self.assertGreater(res.total_index_size_kb, 0.0)
        self.assertGreater(res.estimated_insert_overhead_percent, 0.0)
        self.assertGreater(res.roi_efficiency_ratio, 1.0)
        self.assertIn(res.deployment_verdict, ["EXCELLENT_ROI", "BALANCED_TRADE_OFF"])
        self.assertEqual(len(res.indexes), 1)
        self.assertEqual(res.indexes[0].table_name, "orders")

    def test_endpoint(self):
        req = IndexOverheadRequest(
            ddl_schema=SAMPLE_DDL,
            index_commands=["CREATE INDEX idx_orders_status ON orders(status);"],
            total_rows=1200,
            read_speedup_percent=45.0,
        )
        res = index_overhead_endpoint(req)
        self.assertGreater(res.total_index_size_kb, 0.0)


if __name__ == "__main__":
    unittest.main()

