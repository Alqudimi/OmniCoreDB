"""Shared fixtures for OmniCoreDB server test suite.

All tests run against a SQLite in-memory database via the real
DatabaseService, so they exercise the actual SQL generation paths
used by the application.
"""

import os

# Application modules live in the parent directory.
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database_service import DatabaseService
from main import app
from models import DatabaseType
from storage import MemStorage
from storage import storage as global_storage


@pytest.fixture(autouse=True)
def _reset_globals():
    """Reset the global singletons between tests so tests are isolated."""
    global_storage.connections = {}
    global_storage.slow_queries = {}
    global_storage.slow_queries_by_connection = {}
    global_storage.performance_metrics = {}
    global_storage.query_history = {}
    global_storage.query_history_by_connection = {}
    global_storage.saved_queries = {}
    global_storage.saved_queries_by_connection = {}
    global_storage.data_validations = {}
    global_storage.validations_by_connection = {}
    global_storage.backups = {}
    global_storage.backups_by_connection = {}
    db_service.connections = {}
    yield
    db_service.connections = {}


@pytest.fixture()
def mem_storage():
    return MemStorage()


@pytest.fixture()
def db_service():
    """Fresh DatabaseService instance (no persistent state)."""
    return DatabaseService()


@pytest.fixture()
def conn_config(db_service, mem_storage):
    """Create and connect an in-memory SQLite connection.

    Returns (connection_id, connection_config).
    """
    from models import InsertConnectionConfig

    config = InsertConnectionConfig(
        name="test sqlite",
        type=DatabaseType.SQLITE,
        filePath=":memory:",
    )
    connection = mem_storage.create_connection(config, DatabaseType.SQLITE)
    db_service.connect(connection)
    return connection.id, connection


@pytest.fixture()
def api_client(mem_storage, db_service):
    """FastAPI TestClient sharing the test storage/service instances."""
    import database_service as ds_mod
    import main as main_mod
    from storage import storage as g_storage

    # Point the modules the app imports at the isolated instances.
    main_mod.db_service = db_service
    main_mod.storage = mem_storage
    g_storage.__dict__.update(mem_storage.__dict__)
    ds_mod.db_service = db_service

    with TestClient(app) as client:
        yield client


@pytest.fixture()
def simple_table(conn_config, db_service, mem_storage):
    """Create a simple table and return (connection_id, table_name)."""
    connection_id, _ = conn_config
    db_service.create_table(
        connection_id,
        "users",
        [
            {"name": "id", "type": "INTEGER", "primaryKey": True, "autoIncrement": True},
            {"name": "name", "type": "VARCHAR(100)", "nullable": False},
            {"name": "email", "type": "VARCHAR(255)"},
        ],
    )
    return connection_id, "users"
