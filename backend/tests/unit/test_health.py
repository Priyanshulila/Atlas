import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.health import get_checks


def ok() -> None:
    pass


def broken() -> None:
    raise ConnectionError("password authentication failed for user 'atlas' at db-host")


@pytest.fixture
def client():
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_live(client):
    assert client.get("/api/v1/health/live").json() == {"status": "ok"}


def test_ready_when_all_up(client):
    app.dependency_overrides[get_checks] = lambda: {"postgres": ok, "redis": ok}
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_ready_reports_failure_without_leaking_details(client):
    app.dependency_overrides[get_checks] = lambda: {"postgres": broken, "redis": ok}
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["services"]["postgres"]["status"] == "down"
    assert response.json()["services"]["redis"]["status"] == "up"
    assert "db-host" not in response.text
