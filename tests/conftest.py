"""Shared fixtures for the ngo-service tests.

app.py has side effects at import time: it reads DATABASE_URL (sys.exit(1) when missing)
and creates the PostgreSQL connection pool at module level. So every test sets the
environment and patches psycopg2.pool.SimpleConnectionPool *before* importing the module,
and gets a freshly imported module.
"""
import importlib
import sys
from unittest import mock

import pytest

TEST_DATABASE_URL = "postgresql://test:test@localhost:5432/test"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    """Set every variable app.py reads, and keep a local .env file out of the tests."""
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("PORT", "8081")
    # load_dotenv() would fill in DATABASE_URL from a local .env in the "missing variable" test.
    monkeypatch.setattr("dotenv.load_dotenv", lambda *args, **kwargs: False)


@pytest.fixture
def import_app():
    """Return a function that imports a fresh copy of app.py."""
    def _import():
        sys.modules.pop("app", None)
        return importlib.import_module("app")

    yield _import
    sys.modules.pop("app", None)


@pytest.fixture
def pool_cls():
    """psycopg2.pool.SimpleConnectionPool, patched so no real database is touched."""
    with mock.patch("psycopg2.pool.SimpleConnectionPool") as cls:
        yield cls


@pytest.fixture
def pool(pool_cls):
    return pool_cls.return_value


@pytest.fixture
def conn(pool):
    connection = mock.MagicMock(name="conn")
    pool.getconn.return_value = connection
    return connection


@pytest.fixture
def cur(conn):
    cursor = mock.MagicMock(name="cur")
    conn.cursor.return_value.__enter__.return_value = cursor
    return cursor


@pytest.fixture
def app_module(import_app, pool_cls, conn, cur):
    module = import_app()
    module.app.config["TESTING"] = True
    return module


@pytest.fixture
def client(app_module):
    return app_module.app.test_client()
