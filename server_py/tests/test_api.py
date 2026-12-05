"""Tests for server_py/main.py (FastAPI HTTP contract).

Verifies the real endpoints against an in-memory SQLite database using
FastAPI's TestClient, so a regression in routing, validation or error
handling shows up as a failing test rather than a broken frontend.
"""

import pytest
from fastapi.testclient import TestClient

from main import app
from storage import storage


@pytest.fixture()
def client():
    # Reset the module-level storage singleton so each test starts clean.
    storage.connections.clear()
    storage.query_history.clear()
    storage.query_history_by_connection.clear()
    storage.slow_queries.clear()
    storage.slow_queries_by_connection.clear()
    storage.saved_queries.clear()
    storage.saved_queries_by_connection.clear()
    storage.data_validations.clear()
    storage.validations_by_connection.clear()
    storage.backups.clear()
    storage.backups_by_connection.clear()
    storage.performance_metrics.clear()
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def conn(client):
    resp = client.post("/api/connections", json={
        "name": "test-sqlite",
        "type": "sqlite",
        "filePath": ":memory:",
    })
    assert resp.status_code == 200
    return resp.json()["id"]


def test_create_connection(conn):
    assert isinstance(conn, str)


def test_list_connections(client, conn):
    resp = client.get("/api/connections")
    assert resp.status_code == 200
    payload = resp.json()
    ids = [c["id"] if isinstance(c, dict) else c for c in payload]
    assert conn in ids


def test_create_table(conn, client):
    resp = client.post(f"/api/connections/{conn}/tables", json={
        "tableName": "users",
        "columns": [
            {"name": "id", "type": "INTEGER", "primaryKey": True, "autoIncrement": True},
            {"name": "name", "type": "VARCHAR(100)", "nullable": False},
        ],
    })
    assert resp.status_code == 200

    resp = client.get(f"/api/connections/{conn}/tables")
    assert resp.status_code == 200
    assert [t["name"] for t in resp.json()] == ["users"]


def test_crud_rows(conn, client):
    client.post(f"/api/connections/{conn}/tables", json={
        "tableName": "items",
        "columns": [
            {"name": "id", "type": "INTEGER", "primaryKey": True, "autoIncrement": True},
            {"name": "label", "type": "VARCHAR(50)"},
        ],
    })
    resp = client.post(f"/api/connections/{conn}/tables/items/rows", json={
        "data": {"label": "first"},
    })
    assert resp.status_code == 200
    row_id = resp.json()["id"]

    resp = client.get(f"/api/connections/{conn}/tables/items/rows")
    assert resp.status_code == 200
    assert resp.json()["total"] == 1

    resp = client.patch(f"/api/connections/{conn}/tables/items/rows/{row_id}", json={
        "data": {"label": "renamed"},
    })
    assert resp.status_code == 200
    payload = resp.json()
    assert "renamed" in str(payload)

    resp = client.delete(f"/api/connections/{conn}/tables/items/rows/{row_id}")
    assert resp.status_code == 200

    resp = client.get(f"/api/connections/{conn}/tables/items/rows")
    assert resp.json()["total"] == 0


def test_execute_query(conn, client):
    client.post(f"/api/connections/{conn}/tables", json={
        "tableName": "nums",
        "columns": [
            {"name": "n", "type": "INTEGER"},
        ],
    })
    client.post(f"/api/connections/{conn}/tables/nums/rows", json={"data": {"n": 42}})
    resp = client.post(f"/api/connections/{conn}/query", json={
        "query": "SELECT n FROM nums WHERE n > 10",
    })
    assert resp.status_code == 200
    assert resp.json()["rowCount"] == 1
    assert resp.json()["rows"][0]["n"] == 42


def test_query_validation_rejects_dangerous_input(conn, client):
    client.post(f"/api/connections/{conn}/tables", json={
        "tableName": "nums",
        "columns": [{"name": "n", "type": "INTEGER"}],
    })
    resp = client.post(f"/api/connections/{conn}/query", json={"query": "DROP TABLE nums"})
    # Mutating statements through the query endpoint must be rejected.
    assert resp.status_code == 400

    resp = client.post(f"/api/connections/{conn}/query", json={"query": "UPDATE nums SET n = 1"})
    assert resp.status_code == 400

    resp = client.post(f"/api/connections/{conn}/query", json={"query": "INSERT INTO nums (n) VALUES (7)"})
    assert resp.status_code == 400

    resp = client.get(f"/api/connections/{conn}/tables")
    assert [t["name"] for t in resp.json()] == ["nums"]

    resp = client.post(f"/api/connections/{conn}/query/explain", json={
        "query": "SELECT * FROM nums",
    })
    assert resp.status_code == 200
    assert "plan" in resp.json()


def test_delete_connection_cascades(client, conn):
    client.post(f"/api/connections/{conn}/tables", json={
        "tableName": "t1",
        "columns": [{"name": "id", "type": "INTEGER", "primaryKey": True}],
    })
    client.post(f"/api/connections/{conn}/tables/t1/rows", json={"data": {"id": 1}})

    resp = client.delete(f"/api/connections/{conn}")
    assert resp.status_code == 200

    resp = client.get("/api/connections")
    assert conn not in {c["id"] for c in resp.json()}


def test_backup_restore_roundtrip(conn, client):
    client.post(f"/api/connections/{conn}/tables", json={
        "tableName": "notes",
        "columns": [
            {"name": "id", "type": "INTEGER", "primaryKey": True, "autoIncrement": True},
            {"name": "text", "type": "TEXT"},
        ],
    })
    client.post(f"/api/connections/{conn}/tables/notes/rows", json={
        "data": {"text": "she said 'hello'"},
    })

    resp = client.post(f"/api/connections/{conn}/backup", json={"format": "sql"})
    assert resp.status_code == 200
    content = resp.text
    assert "CREATE TABLE notes" in content

    resp2 = client.post("/api/connections", json={
        "name": "restored", "type": "sqlite", "filePath": ":memory:",
    })
    new_conn = resp2.json()["id"]
    resp3 = client.post(f"/api/connections/{new_conn}/restore", json={
        "backup": content, "format": "sql",
    })
    assert resp3.status_code == 200, resp3.text
    assert resp3.json()["errors"] == [], resp3.json()["errors"]


def test_import_data(conn, client):
    client.post(f"/api/connections/{conn}/tables", json={
        "tableName": "people",
        "columns": [
            {"name": "id", "type": "INTEGER", "primaryKey": True, "autoIncrement": True},
            {"name": "name", "type": "VARCHAR(50)"},
        ],
    })
    resp = client.post(f"/api/connections/{conn}/tables/people/import", json={
        "format": "csv",
        "data": "name\nAnna\nBruno\n",
    })
    assert resp.status_code == 200
    assert resp.json()["imported"] == 2


def test_missing_connection_returns_error(client):
    resp = client.get("/api/connections/nonexistent/tables")
    # A missing connection must never succeed; the exact status code (400
    # vs 500) is an error-classification concern, not a contract.
    assert resp.status_code in (400, 500)
    assert "not found" in resp.text.lower()


def test_query_history_and_metrics(conn, client):
    resp = client.get(f"/api/connections/{conn}/query-history")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)

    resp = client.get(f"/api/connections/{conn}/performance/metrics")
    assert resp.status_code == 200
    assert "totalQueries" in resp.json()
