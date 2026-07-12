"""Web entrypoint and static asset smoke tests."""

from fastapi.testclient import TestClient

from tests.web_test_utils import set_web_context
from vcut.web.app import app, WEB_DIR

def test_web_entry_and_static_modules_smoke(monkeypatch, tmp_path) -> None:
    set_web_context(monkeypatch, auth_user="")
    set_web_context(monkeypatch, inputs_dir=tmp_path / "inputs")
    set_web_context(monkeypatch, artifacts_dir=tmp_path / "artifacts")
    set_web_context(monkeypatch, output_dir=tmp_path / "output")
    client = TestClient(app)

    page = client.get("/")
    assert page.status_code == 200
    assert "VCut - AI 视频剪辑" in page.text
    assert "<style>" not in page.text
    assert "<script>" not in page.text

    for asset in ("app.css", "core.js", "manual.js", "auto-slice.js", "manage.js", "outputs.js"):
        response = client.get(f"/static/{asset}")
        assert response.status_code == 200
        assert response.content

    assert client.get("/api/auth/status").json()["logged_in"] is True
    assert client.get("/api/brands").status_code == 200

