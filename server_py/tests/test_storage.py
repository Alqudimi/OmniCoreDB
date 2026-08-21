"""Tests for server_py/storage.py (MemStorage).

Covers the in-memory CRUD layer for connections, query history,
saved queries, validations, backups, slow queries and performance metrics.
"""

from datetime import datetime

from models import (
    DatabaseType,
    DataValidation,
    InsertConnectionConfig,
    InsertSavedQuery,
    PerformanceMetrics,
)
from storage import MemStorage


def _make_connection(storage: MemStorage, name: str = "c1") -> str:
    config = InsertConnectionConfig(name=name, type=DatabaseType.SQLITE, filePath=":memory:")
    conn = storage.create_connection(config, DatabaseType.SQLITE)
    return conn.id


def test_create_and_get_connection():
    s = MemStorage()
    cid = _make_connection(s)
    conn = s.get_connection(cid)
    assert conn is not None
    assert conn.name == "c1"
    assert conn.type == DatabaseType.SQLITE
    assert len(s.get_all_connections()) == 1


def test_delete_connection_removes_related_state():
    s = MemStorage()
    cid = _make_connection(s)
    s.add_query_history(cid, "SELECT 1", 0.001, success=True, row_count=1)
    s.add_slow_query(cid, "SELECT 1", 5.0, row_count=1)
    s.delete_connection(cid)
    assert s.get_connection(cid) is None
    assert s.get_all_connections() == []
    # Query history and slow queries are scoped per connection and cleared.
    assert s.get_query_history(cid) == []
    assert s.get_slow_queries(cid) == []


def test_query_history_limit_and_clear():
    s = MemStorage()
    cid = _make_connection(s)
    for i in range(60):
        s.add_query_history(cid, f"SELECT {i}", 0.001, success=True, row_count=i)
    assert len(s.get_query_history(cid)) == 50, "get_query_history default limit is 50"
    # history beyond the cap is dropped from storage (capacity 100)
    s.clear_query_history(cid)
    assert s.get_query_history(cid) == []


def test_slow_query_retention_cap():
    s = MemStorage()
    cid = _make_connection(s)
    for i in range(120):
        s.add_slow_query(cid, f"SELECT {i}", float(i), row_count=i)
    # Only the last 100 are kept per connection.
    assert len(s.get_slow_queries(cid, limit=200)) == 100
    recent = s.get_slow_queries(cid, limit=1)
    assert recent[0].query == "SELECT 119"


def test_performance_metrics_retention():
    s = MemStorage()
    cid = _make_connection(s)
    metrics = PerformanceMetrics(
        connectionId=cid,
        timestamp=datetime.utcnow().isoformat(),
        totalQueries=1,
        slowQueries=0,
        avgExecutionTime=0.001,
        p95ExecutionTime=0.002,
        errorRate=0.0,
        activeConnections=1,
    )
    for _ in range(120):
        s.add_performance_metrics(metrics)
    assert len(s.get_performance_metrics(cid, limit=200)) == 100


def test_saved_query_lifecycle():
    s = MemStorage()
    cid = _make_connection(s)
    payload = InsertSavedQuery(name="q1", query="SELECT 1")
    sq = s.create_saved_query(cid, payload)
    assert sq.id is not None
    assert s.get_saved_query(sq.id) is not None
    assert s.get_saved_query("does-not-exist") is None

    updated = s.update_saved_query(sq.id, InsertSavedQuery(name="q2", query="SELECT 2"))
    assert updated.name == "q2"
    assert s.get_saved_queries(cid)[0].name == "q2"

    s.delete_saved_query(sq.id)
    assert s.get_saved_query(sq.id) is None


def test_validation_lifecycle():
    s = MemStorage()
    cid = _make_connection(s)
    # NOTE: DataValidation's model requires id/connectionId, and
    # create_validation only overrides ``id`` — so the input's
    # connectionId must match the target connection to avoid a mismatch.
    v = DataValidation(
        id="", connectionId=cid, tableName="users", columnName="email",
        ruleType="pattern", ruleValue=r".+@.+\..+",
    )
    saved = s.create_validation(cid, v)
    assert saved.connectionId == cid
    assert saved.ruleType == "pattern"
    assert s.get_validations(cid) == [saved]
    s.delete_validation(saved.id)
    assert s.get_validations(cid) == []


def test_backup_metadata_ordering():
    s = MemStorage()
    cid = _make_connection(s)
    s.create_backup_metadata(cid, "b1.sql", "sql", 10, ["t1"])
    s.create_backup_metadata(cid, "b2.sql", "sql", 20, ["t1", "t2"])
    # Newest backup first.
    backups = s.get_backups(cid)
    assert [b.filename for b in backups] == ["b2.sql", "b1.sql"]

    s2 = MemStorage()
    assert s2.get_backups("unknown") == []
    assert s2.get_slow_queries("unknown") == []
    assert s2.get_validations("unknown") == []
    assert s2.get_performance_metrics("unknown") == []
    assert s2.get_query_history("unknown") == []
    assert s2.get_saved_queries("unknown") == []
    assert s2.get_connection("unknown") is None
