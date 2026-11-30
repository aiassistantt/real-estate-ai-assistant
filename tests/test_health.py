from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_returns_ok() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "Real Estate AI Assistant"
    assert body["version"] == "0.1.0"
    assert body["environment"] == "local"


def test_health_does_not_expose_secrets() -> None:
    response = client.get("/health")

    assert "database" not in response.text.lower()
    assert "password" not in response.text.lower()
    assert "token" not in response.text.lower()


def test_request_id_is_returned_and_echoed() -> None:
    response = client.get("/health", headers={"X-Request-ID": "test-request-1"})

    assert response.headers["X-Request-ID"] == "test-request-1"


def test_invalid_request_id_is_replaced() -> None:
    response = client.get("/health", headers={"X-Request-ID": "bad id\n"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] != "bad id\n"
    assert len(response.headers["X-Request-ID"]) == 32


def test_not_found_returns_safe_json() -> None:
    response = client.get("/does-not-exist")

    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "http_error"
    assert "request_id" in body["error"]
