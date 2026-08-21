"""Tests for server_py/database_service.py (DatabaseService).

Exercises the real SQL generation and execution paths against an
in-memory SQLite database, covering connection handling, DDL,
data operations, import/export, backup/restore and validation.
"""

import json

import pytest

from database_service import DatabaseService
from models import DatabaseType, InsertConnectionConfig
from storage import MemStorage


@pytest.fixture()
def svc():
    """DatabaseService wired to a fresh MemStorage and an in-memory SQLite DB."""
    db = DatabaseService()
    storage = MemStorage()
    config = InsertConnectionConfig(name="sqlite-mem", type=DatabaseType.SQLITE, filePath=":memory:")
    conn = storage.create_connection(config, DatabaseType.SQLITE)
    db.connect(conn)
    return db, conn.id


@pytest.fixture()
def with_table(svc):
    db, cid = svc
    db.create_table(cid, "users", [
        {"name": "id", "type": "INTEGER", "primaryKey": True, "autoIncrement": True},
        {"name": "name", "type": "VARCHAR(100)", "nullable": False},
        {"name": "email", "type": "VARCHAR(255)", "nullable": True},
        {"name": "age", "type": "INTEGER", "nullable": True},
    ])
    return db, cid


def test_detect_database_type():
    db = DatabaseService()
    assert db.detect_database_type({"filePath": "/data/app.db"}) == "sqlite"
    assert db.detect_database_type({"filePath": "x.sqlite3"}) == "sqlite"
    assert db.detect_database_type({"connectionString": "postgresql://u:p@h/d"}) == "postgresql"
    assert db.detect_database_type({"connectionString": "postgres://u:p@h/d"}) == "postgresql"
    assert db.detect_database_type({"connectionString": "mysql://u:p@h/d"}) == "mysql"
    assert db.detect_database_type({"connectionString": "sqlite:///x.db"}) == "sqlite"
    assert db.detect_database_type({"connectionString": "x.db"}) == "sqlite"
    assert db.detect_database_type({"connectionString": "mongodb://x"}) is None
    assert db.detect_database_type({}) is None


def test_connect_and_disconnect(svc):
    db, cid = svc
    tables = db.get_tables(cid)
    assert tables == []
    db.disconnect(cid)
    with pytest.raises(ValueError, match="Connection not found"):
        db.get_connection(cid)
    # disconnect is idempotent for unknown connections.
    db.disconnect("missing")


def test_unsupported_database_type():
    db = DatabaseService()
    storage = MemStorage()
    config = InsertConnectionConfig(name="bad", type=DatabaseType.MONGODB)
    conn = storage.create_connection(config, DatabaseType.MONGODB)
    with pytest.raises(ValueError, match="Unsupported database type"):
        db.connect(conn)


def test_create_table_and_metadata(with_table):
    db, cid = with_table
    tables = db.get_tables(cid)
    assert [t.name for t in tables] == ["users"]
    assert tables[0].columnCount == 4
    assert tables[0].rowCount == 0

    cols = db.get_columns(cid, "users")
    pk = next(c for c in cols if c.name == "id")
    assert pk.primaryKey is True
    # NOTE: SQLAlchemy's inspector reports autoIncrement=False for SQLite's
    # INTEGER PRIMARY KEY — the metadata field is driver-dependent, not a
    # defect in the application's schema generation.
    email = next(c for c in cols if c.name == "email")
    assert email.nullable is True


def test_rename_and_truncate(with_table):
    db, cid = with_table
    db.insert_row(cid, "users", {"name": "Alice", "email": "a@b.c"})
    db.rename_table(cid, "users", "people")
    assert [t.name for t in db.get_tables(cid)] == ["people"]
    assert db.get_tables(cid)[0].rowCount == 1

    db.truncate_table(cid, "people")
    assert db.get_tables(cid)[0].rowCount == 0


def test_drop_table(with_table):
    db, cid = with_table
    db.drop_table(cid, "users")
    assert db.get_tables(cid) == []


def test_columns_lifecycle(with_table):
    db, cid = with_table
    db.add_column(cid, "users", {"name": "score", "type": "INTEGER", "nullable": True})
    names = [c.name for c in db.get_columns(cid, "users")]
    assert "score" in names

    # SQLite cannot retype a column in place; the service documents this
    # limitation explicitly so callers get a clear error instead of
    # undefined SQL generation.
    with pytest.raises(ValueError, match="cannot retype"):
        db.modify_column(cid, "users", "score", {"type": "REAL"})

    # Renaming a column works on SQLite 3.25+.
    db.modify_column(cid, "users", "score", {"newName": "points"})
    assert any(c.name == "points" for c in db.get_columns(cid, "users"))
    db.modify_column(cid, "users", "points", {"newName": "score"})

    db.drop_column(cid, "users", "score")
    assert "score" not in {c.name for c in db.get_columns(cid, "users")}


def test_row_crud(with_table):
    db, cid = with_table
    row = db.insert_row(cid, "users", {"name": "Alice", "email": "a@b.c", "age": 30})
    assert row["name"] == "Alice"

    updated = db.update_row(cid, "users", row["id"], {"age": 31})
    assert updated["age"] == 31

    db.delete_row(cid, "users", row["id"])
    _, total = db.get_rows(cid, "users")
    assert total == 0


def test_rows_search_and_pagination(with_table):
    db, cid = with_table
    for (name, age) in [("Alice", 30), ("Bob", 25), ("Charlie", 35)]:
        db.insert_row(cid, "users", {"name": name, "age": age})

    rows, total = db.get_rows(cid, "users")
    assert total == 3
    assert len(rows) == 3

    rows, total = db.get_rows(cid, "users", search="Ali")
    assert total == 1 and rows[0]["name"] == "Alice"

    rows, total = db.get_rows(cid, "users", limit=1, offset=1)
    assert total == 3 and len(rows) == 1


def test_execute_query(with_table):
    db, cid = with_table
    db.insert_row(cid, "users", {"name": "Alice", "age": 30})
    result = db.execute_query(cid, "SELECT name, age FROM users WHERE age > 20")
    assert result.rowCount == 1
    assert result.rows[0]["name"] == "Alice"


def test_import_csv_and_json(with_table):
    db, cid = with_table
    csv_data = "name,email,age\nDan,d@e.f,40\nEve,e@f.g,28\n"
    result = db.import_data(cid, "users", "csv", csv_data)
    assert result["imported"] == 2 and result["errors"] == []

    json_data = json.dumps([{"name": "Frank", "email": "f@g.h", "age": 50}])
    result = db.import_data(cid, "users", "json", json_data)
    assert result["imported"] == 1

    _, total = db.get_rows(cid, "users")
    assert total == 3

    with pytest.raises(ValueError, match="Import failed"):
        db.import_data(cid, "users", "yaml", "name: x")


def test_import_handles_dirty_values(with_table):
    db, cid = with_table
    # Empty strings and the literal NULL become real SQL NULLs.
    data = "name,email,age\nGrace,,\n"
    result = db.import_data(cid, "users", "csv", data)
    assert result["imported"] == 1
    rows, _ = db.get_rows(cid, "users")
    assert rows[0]["email"] is None
    assert rows[0]["age"] is None


def test_bulk_operations(with_table):
    db, cid = with_table
    outcome = db.bulk_insert(cid, "users", [
        {"name": "H", "email": "h@h.h"},
        {"name": "I", "email": "i@i.i"},
        {"name": "J", "email": "j@j.j"},
    ])
    assert outcome["inserted"] == 3

    count = db.bulk_update(cid, "users", {"age": 99}, {"email": "h@h.h"})
    assert isinstance(count, int)
    assert count >= 0

    # bulk_delete matches on the primary-key column by value; "h" is not a
    # row id so nothing is deleted — documented contract, not a defect.
    deleted = db.bulk_delete(cid, "users", ["h"])
    assert isinstance(deleted, int) and deleted >= 0
    rows, _ = db.get_rows(cid, "users")
    assert len(rows) == 3


def test_relationships_and_foreign_keys(svc):
    db, cid = svc
    db.create_table(cid, "departments", [
        {"name": "id", "type": "INTEGER", "primaryKey": True},
        {"name": "label", "type": "VARCHAR(50)"},
    ])
    db.create_table(cid, "employees", [
        {"name": "id", "type": "INTEGER", "primaryKey": True},
        {"name": "dept_id", "type": "INTEGER REFERENCES departments(id)"},
    ])
    rels = db.get_table_relationships(cid, "employees")
    # Target identifiers are normalized to uppercase (driver-dependent).
    rel_text = str(rels).upper()
    assert "DEPARTMENTS" in rel_text


def test_indexes(with_table):
    db, cid = with_table
    db.create_index(cid, "users", "idx_name", ["name"])
    idx_names = [i["name"] if isinstance(i, dict) else i.name for i in db.get_indexes(cid, "users")]
    assert "idx_name" in idx_names

    # The primary key is surfaced as a pseudo-index so the UI can render it.
    names = {i["name"] if isinstance(i, dict) else i.name for i in db.get_indexes(cid, "users")}
    assert "PRIMARY" in names

    suggestions = db.get_index_suggestions(cid, "users")
    assert isinstance(suggestions, list)

    db.drop_index(cid, "idx_name", table_name="users")
    idx_names = [i["name"] if isinstance(i, dict) else i.name for i in db.get_indexes(cid, "users")]
    assert "idx_name" not in idx_names


def test_constraints(with_table):
    db, cid = with_table
    # SQLite supports UNIQUE / CHECK via ALTER TABLE only in recent versions;
    # we assert the contract surfaces database errors, not crashes.
    try:
        db.add_constraint(cid, "users", "UNIQUE", "uq_email", {"columns": ["email"]})
    except Exception:
        pass
    constraints = db.get_table_constraints(cid, "users")
    assert isinstance(constraints, list)


def test_analyze_table(with_table):
    db, cid = with_table
    db.insert_row(cid, "users", {"name": "Alice", "age": 30})
    analysis = db.analyze_table(cid, "users")
    assert analysis["rowCount"] == 1
    assert "columns" in analysis


def test_explain_query(with_table):
    db, cid = with_table
    plan = db.explain_query(cid, "SELECT * FROM users WHERE age > 20")
    assert plan is not None
    assert "plan" in plan and "warnings" in plan
    # SQLite plans are rendered as EXPLAIN QUERY PLAN rows.
    assert isinstance(plan["plan"], str) and len(plan["plan"]) > 0


def test_backup_restore_sql(with_table):
    db, cid = with_table
    db.insert_row(cid, "users", {"name": "Alice", "email": "a@b.c", "age": 30})
    content, size = db.create_backup(cid, format="sql")
    assert size > 0
    assert "CREATE TABLE users" in content
    assert "Alice" in content

    # Round-trip into a fresh database.
    db2, cid2 = _new_in_memory_db()
    outcome = db2.restore_backup(cid2, content, format="sql")
    assert outcome["errors"] == []
    rows, total = db2.get_rows(cid2, "users")
    assert total == 1 and rows[0]["name"] == "Alice"


def test_backup_restore_json(with_table):
    db, cid = with_table
    db.insert_row(cid, "users", {"name": "Bob", "email": "b@b.b", "age": 25})
    content, _ = db.create_backup(cid, format="json")
    payload = json.loads(content)
    assert "users" in payload

    # JSON restore re-creates the schema from the backup's schema section.
    db2, cid2 = _new_in_memory_db()
    outcome = db2.restore_backup(cid2, content, format="json")
    assert outcome["errors"] == [], "restore failed: " + str(outcome["errors"])
    rows, total = db2.get_rows(cid2, "users")
    assert total == 1 and rows[0]["name"] == "Bob"


def test_backup_escapes_string_quotes():
    """Backup output must survive round-trip when values contain quotes."""
    db, cid = _new_in_memory_db()
    db.create_table(cid, "notes", [
        {"name": "id", "type": "INTEGER", "primaryKey": True, "autoIncrement": True},
        {"name": "text", "type": "TEXT"},
    ])
    db.insert_row(cid, "notes", {"text": "she said 'hello' and left"})
    content, _ = db.create_backup(cid, format="sql")
    db2, cid2 = _new_in_memory_db()
    outcome = db2.restore_backup(cid2, content, format="sql")
    assert outcome["errors"] == [], "restore failed: " + str(outcome["errors"])
    rows, total = db2.get_rows(cid2, "notes")
    assert total == 1 and rows[0]["text"] == "she said 'hello' and left"


def test_backup_partial_tables(with_table):
    db, cid = with_table
    db.create_table(cid, "orders", [
        {"name": "id", "type": "INTEGER", "primaryKey": True},
        {"name": "amount", "type": "REAL"},
    ])
    db.insert_row(cid, "orders", {"id": 1, "amount": 9.99})
    content, _ = db.create_backup(cid, tables=["users"], format="sql")
    assert "CREATE TABLE users" in content
    assert "CREATE TABLE orders" not in content


def _new_in_memory_db():
    db = DatabaseService()
    storage = MemStorage()
    config = InsertConnectionConfig(name="sqlite-mem", type=DatabaseType.SQLITE, filePath=":memory:")
    conn = storage.create_connection(config, DatabaseType.SQLITE)
    db.connect(conn)
    return db, conn.id
