"""Smoke test: verify in-memory SQLite connect/create_table works end-to-end."""

from database_service import DatabaseService
from models import DatabaseType, InsertConnectionConfig
from storage import MemStorage


def test_smoke_sqlite_memory():
    storage = MemStorage()
    svc = DatabaseService()
    config = InsertConnectionConfig(name="t", type=DatabaseType.SQLITE, filePath=":memory:")
    conn = storage.create_connection(config, DatabaseType.SQLITE)
    svc.connect(conn)

    svc.create_table(conn.id, "users", [
        {"name": "id", "type": "INTEGER", "primaryKey": True, "autoIncrement": True},
        {"name": "name", "type": "VARCHAR(100)", "nullable": False},
        {"name": "email", "type": "VARCHAR(255)"},
    ])
    tables = svc.get_tables(conn.id)
    assert [t.name for t in tables] == ["users"]
    assert tables[0].rowCount == 0

    svc.insert_row(conn.id, "users", {"name": "Alice", "email": "a@b.c"})
    rows, total = svc.get_rows(conn.id, "users")
    assert total == 1
    assert rows[0]["name"] == "Alice"
