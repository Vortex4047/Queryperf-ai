import unittest
from services.transpiler_service import SQLTranspilerService
from main import transpile_sql
from schemas import EngineType, TranspileRequest

class TestSQLTranspiler(unittest.TestCase):
    def test_sqlite_to_postgres_strftime(self):
        sql = "SELECT strftime('%Y', order_date) FROM orders WHERE status LIKE '%DELIVERED%';"
        res = SQLTranspilerService.transpile(sql, EngineType.SQLITE, EngineType.POSTGRES)
        self.assertIn("EXTRACT(YEAR FROM order_date)", res.transpiled_sql)
        self.assertIn("ILIKE", res.transpiled_sql)
        self.assertTrue(len(res.dialects_hints) > 0)

    def test_sqlite_to_mysql_concat_and_year(self):
        sql = "SELECT strftime('%Y', order_date) FROM orders;"
        res = SQLTranspilerService.transpile(sql, EngineType.SQLITE, EngineType.MYSQL)
        self.assertIn("YEAR(order_date)", res.transpiled_sql)

    def test_index_ddl_transpilation_postgres(self):
        idx = ["CREATE INDEX idx_user ON users(email);"]
        res = SQLTranspilerService.transpile("SELECT 1;", EngineType.SQLITE, EngineType.POSTGRES, indexes=idx)
        self.assertTrue(any("CONCURRENTLY" in i for i in res.transpiled_indexes))

    def test_endpoint(self):
        req = TranspileRequest(
            sql="SELECT strftime('%Y', created_at) FROM users;",
            from_engine=EngineType.SQLITE,
            to_engine=EngineType.POSTGRES,
        )
        res = transpile_sql(req)
        self.assertIn("EXTRACT", res.transpiled_sql)


if __name__ == "__main__":
    unittest.main()

