from fastapi.testclient import TestClient

from backend import config
from backend.main import app


def test_password_protects_everything_but_the_health_check(monkeypatch):
    monkeypatch.setattr(config, "APP_PASSWORD", "open:sesame")
    client = TestClient(app)
    assert client.get("/healthz").status_code == 200
    for path in ("/", "/app.js", "/api/settings"):
        assert client.get(path).status_code == 401
    assert client.get("/api/settings", auth=("me", "wrong")).status_code == 401
    assert client.get("/api/settings", headers={"Authorization": "Basic ???"}).status_code == 401
    assert client.get("/api/settings", auth=("me", "open:sesame")).status_code == 200


def test_no_password_means_open(monkeypatch):
    monkeypatch.setattr(config, "APP_PASSWORD", "")
    assert TestClient(app).get("/api/settings").status_code == 200
