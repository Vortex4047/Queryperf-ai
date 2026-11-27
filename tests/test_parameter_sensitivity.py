import pytest
from fastapi.testclient import TestClient

from main import app
from schemas import ParameterSensitivityRequest
from services.parameter_sensitivity_service import ParameterSensitivityService


client = TestClient(app)
DDL = "CREATE TABLE orders (customer_id INTEGER, status TEXT, amount REAL);"


def analyze(query, parameter_sets, **kwargs):
    return client.post("/api/parameter-sensitivity", json={"ddl_schema": DDL, "query": query,
        "parameter_sets": parameter_sets, "iterations": 3, **kwargs})


def test_discovers_named_and_infers_predicate():
    params = ParameterSensitivityService.discover("SELECT * FROM orders WHERE customer_id = :customer")
    assert [(p.key, p.column, p.operator, p.usage) for p in params] == [("customer", "customer_id", "=", "equality")]


def test_named_parameters_execute_and_return_statistics():
    response = analyze("SELECT * FROM orders WHERE customer_id = :customer", [{"customer": 1}, {"customer": 2}])
    assert response.status_code == 200
    data = response.json()
    assert data["sample_size_sufficient"] is True
    assert len(data["groups"]) == 2
    assert data["groups"][0]["execution_count"] == 3
    assert data["groups"][0]["median_ms"] >= 0
    assert data["parameters"][0]["inferred_type"] == "INTEGER"


def test_reused_named_parameter_with_different_columns_is_flagged_ambiguous():
    params = ParameterSensitivityService.discover("SELECT * FROM orders WHERE customer_id=:value OR amount=:value")
    assert len(params) == 1
    assert params[0].mapping_ambiguous is True
    response = analyze("SELECT * FROM orders WHERE customer_id=:value OR amount=:value", [{"value": 1}, {"value": 2}])
    assert response.status_code == 200


def test_positional_and_multiple_parameters():
    response = analyze("SELECT * FROM orders WHERE customer_id = ? AND amount >= ?", [[1, 10], [5, 20]])
    assert response.status_code == 200
    assert [p["position"] for p in response.json()["parameters"]] == [1, 2]


def test_postgres_and_mysql_positional_adapter_normalization():
    pg = analyze("SELECT * FROM orders WHERE customer_id = $1", [[1], [2]])
    my = analyze("SELECT * FROM orders WHERE customer_id = %s", [[1], [2]])
    assert pg.status_code == my.status_code == 200


def test_sqlite_numbered_positional_binding():
    response = analyze("SELECT * FROM orders WHERE customer_id = ?2", [[0, 1], [0, 2]])
    assert response.status_code == 200
    assert response.json()["parameters"][0]["position"] == 2


def test_null_and_boundary_values_are_bound_as_data():
    response = analyze("SELECT * FROM orders WHERE customer_id >= ?", [[None], [1], [1200]])
    assert response.status_code == 200
    assert [g["parameter_values"]["1"] for g in response.json()["groups"]] == [None, 1, 1200]


def test_automatic_generation_uses_sandbox_data_for_skew_profile():
    response = analyze("SELECT * FROM orders WHERE customer_id = ?", [], strategy="auto", workload_profile="pareto_skewed")
    assert response.status_code == 200
    groups = response.json()["groups"]
    assert len(groups) >= 2
    assert all(g["status"] == "success" for g in groups)


def test_auto_generation_includes_null_for_nullable_column():
    response = analyze("SELECT * FROM orders WHERE status = ?", [], strategy="auto")
    assert response.status_code == 200
    assert any(group["parameter_values"]["1"] is None for group in response.json()["groups"])


@pytest.mark.parametrize("values", [[[1, 2]], [{"customer": 1}], [[{"unsafe": "object"}]], [[float("inf")]]])
def test_invalid_parameter_shapes_or_values_are_rejected(values):
    response = analyze("SELECT * FROM orders WHERE customer_id = ?", values)
    assert response.status_code == 400


def test_named_parameter_mapping_must_be_exact():
    response = analyze("SELECT * FROM orders WHERE customer_id = :customer", [{"other": 1}, {"other": 2}])
    assert response.status_code == 400


def test_known_sql_column_type_rejects_incompatible_values():
    response = analyze("SELECT * FROM orders WHERE customer_id = ?", [["not-an-integer"], [2]])
    assert response.status_code == 400


def test_parameter_size_and_set_count_limits():
    too_long = analyze("SELECT * FROM orders WHERE status = ?", [["x" * 4097], ["PENDING"]])
    too_many = client.post("/api/parameter-sensitivity", json={"ddl_schema": DDL,
        "query": "SELECT * FROM orders WHERE customer_id = ?", "parameter_sets": [[i] for i in range(25)], "strategy": "manual"})
    assert too_long.status_code == 400
    assert too_many.status_code == 422


def test_query_timeout_is_reported_without_synthetic_success():
    response = analyze("WITH RECURSIVE t(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM t WHERE x<100000000) SELECT sum(x) FROM t WHERE x = ?", [[1], [2]])
    assert response.status_code == 400
    assert "timed out" in response.json()["detail"].lower() or "interrupted" in response.json()["detail"].lower()


def test_inconsistent_row_counts_are_reported_and_one_group_is_insufficient():
    single = analyze("SELECT * FROM orders WHERE customer_id = ?", [[1]])
    assert single.status_code == 200
    assert single.json()["status"] == "insufficient_data"
    assert single.json()["sensitivity_score"] is None


def test_inconsistent_repeated_results_are_flagged():
    response = client.post("/api/parameter-sensitivity", json={"ddl_schema": DDL,
        "query": "SELECT * FROM orders WHERE customer_id = ? AND abs(random()) % 2 = 0",
        "parameter_sets": [[1], [2]], "iterations": 10, "strategy": "manual"})
    assert response.status_code == 200
    assert any(not group["consistent_row_count"] for group in response.json()["groups"])


def test_unsafe_queries_and_unknown_query_parameters_rejected():
    unsafe = analyze("DELETE FROM orders WHERE customer_id = ?", [[1], [2]])
    missing = analyze("SELECT * FROM orders", [[1], [2]])
    assert unsafe.status_code == 400
    assert missing.status_code == 400
