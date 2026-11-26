import unittest
from services.equivalence_service import SemanticEquivalenceService
from main import equivalence_test
from schemas import EquivalenceTestRequest

SAMPLE_DDL = """
CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, email TEXT);
CREATE TABLE orders (order_id INTEGER PRIMARY KEY, user_id INTEGER, amount REAL, status TEXT);
"""

class TestSemanticEquivalence(unittest.TestCase):
    def test_identical_queries(self):
        query = "SELECT * FROM users WHERE id = 1;"
        res = SemanticEquivalenceService.verify(SAMPLE_DDL, query, query)
        self.assertTrue(res.is_equivalent)
        self.assertEqual(res.verdict, "IDENTICAL_EQUIVALENCE")
        self.assertEqual(res.soundness_score, 100)
        self.assertEqual(res.checksum_original, res.checksum_optimized)

    def test_set_equivalent_different_ordering(self):
        q1 = "SELECT id, name FROM users WHERE id <= 5 ORDER BY id ASC;"
        q2 = "SELECT id, name FROM users WHERE id <= 5 ORDER BY id DESC;"
        res = SemanticEquivalenceService.verify(SAMPLE_DDL, q1, q2)
        self.assertTrue(res.is_equivalent)
        self.assertEqual(res.verdict, "ORDER_AGNOSTIC_EQUIVALENCE")
        self.assertGreaterEqual(res.soundness_score, 90)

    def test_cardinality_mismatch(self):
        q1 = "SELECT * FROM users WHERE id <= 10;"
        q2 = "SELECT * FROM users WHERE id <= 5;"
        res = SemanticEquivalenceService.verify(SAMPLE_DDL, q1, q2)
        self.assertFalse(res.is_equivalent)
        self.assertEqual(res.verdict, "CARDINALITY_MISMATCH")
        self.assertNotEqual(res.row_count_original, res.row_count_optimized)

    def test_schema_mismatch(self):
        q1 = "SELECT id, name FROM users WHERE id = 1;"
        q2 = "SELECT id, name, email FROM users WHERE id = 1;"
        res = SemanticEquivalenceService.verify(SAMPLE_DDL, q1, q2)
        self.assertFalse(res.is_equivalent)
        self.assertEqual(res.verdict, "SCHEMA_PROJECTION_MISMATCH")

    def test_endpoint(self):
        req = EquivalenceTestRequest(
            ddl_schema=SAMPLE_DDL,
            original_query="SELECT id FROM users WHERE id = 1;",
            candidate_query="SELECT id FROM users WHERE id = 1;",
        )
        res = equivalence_test(req)
        self.assertTrue(res.is_equivalent)
        self.assertEqual(res.soundness_score, 100)


if __name__ == "__main__":
    unittest.main()

