"""Unit tests for app.py (ngo-service). No real database or network is used."""
from unittest import mock

import psycopg2
import psycopg2.errors
import psycopg2.extras
import psycopg2.pool
import pytest

from tests.conftest import TEST_DATABASE_URL

VALID_NGO = {
    "name": "Anjos de Patas",
    "email": "contato@anjosdepatas.org",
    "cause": "Proteção Animal",
    "city": "Osasco",
}


# ---------------------------------------------------------------- startup


def test_startup_creates_connection_pool_with_database_url(app_module, pool_cls):
    pool_cls.assert_called_once_with(1, 10, dsn=TEST_DATABASE_URL)


def test_startup_exits_with_code_1_when_database_url_is_missing(monkeypatch, import_app, pool_cls):
    monkeypatch.delenv("DATABASE_URL")

    with pytest.raises(SystemExit) as exc_info:
        import_app()

    assert exc_info.value.code == 1
    pool_cls.assert_not_called()


def test_startup_exits_with_code_1_when_pool_creation_fails(import_app, pool_cls):
    pool_cls.side_effect = psycopg2.OperationalError("could not connect to server")

    with pytest.raises(SystemExit) as exc_info:
        import_app()

    assert exc_info.value.code == 1


# ---------------------------------------------------------------- GET /health


def test_health_returns_ok(client, pool):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok", "service": "ngo-service"}
    pool.getconn.assert_not_called()


# ---------------------------------------------------------------- POST /ngos


def test_create_ngo_returns_201_with_inserted_row(client, pool, conn, cur):
    inserted = {"id": 3, **VALID_NGO}
    cur.fetchone.return_value = inserted

    response = client.post("/ngos", json=VALID_NGO)

    assert response.status_code == 201
    assert response.get_json() == inserted
    sql, params = cur.execute.call_args.args
    assert sql.startswith("INSERT INTO ngos (name, email, cause, city)")
    assert "RETURNING *" in sql
    assert params == (VALID_NGO["name"], VALID_NGO["email"], VALID_NGO["cause"], VALID_NGO["city"])
    conn.commit.assert_called_once()
    conn.rollback.assert_not_called()
    pool.putconn.assert_called_once_with(conn)


def test_create_ngo_uses_dict_cursor(client, conn, cur):
    cur.fetchone.return_value = {"id": 1, **VALID_NGO}

    client.post("/ngos", json=VALID_NGO)

    conn.cursor.assert_called_once_with(cursor_factory=psycopg2.extras.RealDictCursor)


@pytest.mark.parametrize("missing_field", ["name", "email", "cause", "city"])
def test_create_ngo_returns_400_when_field_is_missing(client, pool, cur, missing_field):
    payload = {k: v for k, v in VALID_NGO.items() if k != missing_field}

    response = client.post("/ngos", json=payload)

    assert response.status_code == 400
    assert response.get_json() == {"error": "Campos obrigatórios ausentes"}
    pool.getconn.assert_not_called()
    cur.execute.assert_not_called()


@pytest.mark.parametrize("body", ["{}", "null", "[]"], ids=["empty-object", "null", "empty-list"])
def test_create_ngo_returns_400_when_body_is_empty(client, pool, body):
    response = client.post("/ngos", data=body, content_type="application/json")

    assert response.status_code == 400
    assert response.get_json() == {"error": "Campos obrigatórios ausentes"}
    pool.getconn.assert_not_called()


def test_create_ngo_returns_400_without_json_content_type(client, pool):
    # Observed with Flask 2.2.2 / Werkzeug 2.2.3: get_json() raises BadRequest (400)
    # before the view's own validation runs, so the body is Werkzeug's HTML error page.
    response = client.post("/ngos", data="name=x", content_type="application/x-www-form-urlencoded")

    assert response.status_code == 400
    assert response.get_json(silent=True) is None
    pool.getconn.assert_not_called()


def test_create_ngo_returns_400_when_json_is_malformed(client, pool):
    response = client.post("/ngos", data="{not json", content_type="application/json")

    assert response.status_code == 400
    pool.getconn.assert_not_called()


def test_create_ngo_returns_409_when_email_already_exists(client, pool, conn, cur):
    cur.execute.side_effect = psycopg2.IntegrityError("duplicate key value violates unique constraint")

    response = client.post("/ngos", json=VALID_NGO)

    assert response.status_code == 409
    assert response.get_json() == {"error": "E-mail já cadastrado"}
    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()
    pool.putconn.assert_called_once_with(conn)


def test_create_ngo_returns_500_on_unexpected_database_error(client, pool, conn, cur):
    cur.execute.side_effect = Exception("connection lost")

    response = client.post("/ngos", json=VALID_NGO)

    assert response.status_code == 500
    assert response.get_json() == {"error": "Erro interno"}
    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()
    pool.putconn.assert_called_once_with(conn)


def test_create_ngo_logs_unexpected_errors(client, app_module, cur):
    cur.execute.side_effect = Exception("connection lost")

    with mock.patch.object(app_module.log, "error") as log_error:
        client.post("/ngos", json=VALID_NGO)

    log_error.assert_called_once()
    assert "connection lost" in log_error.call_args.args[0]


def test_create_ngo_returns_500_when_commit_fails(client, pool, conn, cur):
    cur.fetchone.return_value = {"id": 1, **VALID_NGO}
    conn.commit.side_effect = psycopg2.OperationalError("server closed the connection")

    response = client.post("/ngos", json=VALID_NGO)

    assert response.status_code == 500
    conn.rollback.assert_called_once()
    pool.putconn.assert_called_once_with(conn)


# Current behavior, documented and not fixed: these record what app.py does today.


def test_create_ngo_returns_409_for_null_field_known_bug(client, cur):
    # The validation only checks that the keys exist, so {"name": null} reaches the database.
    # The NOT NULL violation is an IntegrityError, so the API wrongly answers
    # "E-mail já cadastrado". Expected: 400.
    cur.execute.side_effect = psycopg2.errors.NotNullViolation("null value in column \"name\"")

    response = client.post("/ngos", json={**VALID_NGO, "name": None})

    assert response.status_code == 409
    assert response.get_json() == {"error": "E-mail já cadastrado"}


def test_create_ngo_returns_500_for_json_list_with_field_names_known_bug(client, pool, conn, cur):
    # `k in data` also works on a list, so this list passes validation; data["name"] then
    # raises TypeError inside the try block and the client gets 500. Expected: 400.
    response = client.post("/ngos", json=["name", "email", "cause", "city"])

    assert response.status_code == 500
    cur.execute.assert_not_called()
    conn.rollback.assert_called_once()
    pool.putconn.assert_called_once_with(conn)


def test_create_ngo_raises_when_pool_is_exhausted_known_bug(client, pool):
    # pool.getconn() is outside the try block, so PoolError is not handled by the view.
    # With TESTING=True the exception reaches the test; in production Flask answers a
    # generic 500 HTML page instead of the JSON error.
    pool.getconn.side_effect = psycopg2.pool.PoolError("connection pool exhausted")

    with pytest.raises(psycopg2.pool.PoolError):
        client.post("/ngos", json=VALID_NGO)


# ---------------------------------------------------------------- GET /ngos


def test_list_ngos_returns_rows_newest_first(client, pool, conn, cur):
    rows = [{"id": 2, **VALID_NGO}, {"id": 1, **VALID_NGO, "email": "info@educamais.org"}]
    cur.fetchall.return_value = rows

    response = client.get("/ngos")

    assert response.status_code == 200
    assert response.get_json() == rows
    cur.execute.assert_called_once_with("SELECT * FROM ngos ORDER BY id DESC")
    pool.putconn.assert_called_once_with(conn)


def test_list_ngos_returns_empty_list_when_table_is_empty(client, cur):
    cur.fetchall.return_value = []

    response = client.get("/ngos")

    assert response.status_code == 200
    assert response.get_json() == []


def test_list_ngos_returns_500_on_database_error(client, pool, conn, cur):
    cur.execute.side_effect = psycopg2.OperationalError("connection lost")

    response = client.get("/ngos")

    assert response.status_code == 500
    assert response.get_json() == {"error": "Erro interno"}
    pool.putconn.assert_called_once_with(conn)


@pytest.mark.parametrize("method", ["put", "delete", "patch"])
def test_ngos_rejects_unsupported_methods(client, method):
    response = getattr(client, method)("/ngos")

    assert response.status_code == 405
