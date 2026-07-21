"""Web entrypoint and static asset smoke tests."""

import re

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
    assert "__STATIC_VERSION__" not in page.text
    asset_versions = re.findall(r"/static/(?:app\.css|core\.js|manual\.js|auto-slice\.js|manage\.js|outputs\.js)\?v=(\d+)", page.text)
    assert len(asset_versions) == 6
    assert len(set(asset_versions)) == 1

    for asset in ("app.css", "core.js", "manual.js", "auto-slice.js", "manage.js", "outputs.js"):
        response = client.get(f"/static/{asset}?v={asset_versions[0]}")
        assert response.status_code == 200
        assert response.content

    manual_asset = client.get(f"/static/manual.js?v={asset_versions[0]}")
    assert "selection-mode-selector" not in manual_asset.text
    assert "生成版本数量" in manual_asset.text

    assert client.get("/api/auth/status").json()["logged_in"] is True
    assert client.get("/api/brands").status_code == 200


def test_manual_ui_describes_current_selection_and_quality_flow() -> None:
    page = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    app_css = (WEB_DIR / "static" / "app.css").read_text(encoding="utf-8")
    core_js = (WEB_DIR / "static" / "core.js").read_text(encoding="utf-8")
    manual_js = (WEB_DIR / "static" / "manual.js").read_text(encoding="utf-8")
    manage_js = (WEB_DIR / "static" / "manage.js").read_text(encoding="utf-8")

    assert 'name="viewport"' not in page
    assert "@media" not in app_css
    assert "生成版本数量" in page
    assert "下载版本" in manual_js
    assert "变体" not in page
    assert "变体" not in manual_js
    assert "变体" not in core_js
    assert "15秒短视频" not in page
    assert "成片检查标准" not in page
    assert "内容审核标准" in page
    assert "程序硬检查 + Reviewer；失败时最多完整重选一次" in page
    assert "selection-mode-selector" not in page
    assert "多方案优化" not in page
    assert "selection_optimizer" not in manual_js
    assert "多段结果不能全部同源" in page
    assert "效果待真实素材验证" in page
    assert "更精准" not in page
    assert 'data-stage="quality">检查成片' in page
    assert "内容审核已通过" in page
    assert "成片技术检查已通过" in page
    assert "stage === 'complete' || (stage === 'render' && pct >= 95) ? 'quality'" in manual_js
    assert "review.json、render_quality.json" in manual_js
    assert "data.status === 'aborting'" in manual_js
    assert "data.status === 'abort_failed'" in manual_js
    assert "后台处理已停止" in manual_js
    assert "showError('剪辑已中止')" not in manual_js
    assert "不会保留未完成成片" in page
    assert "内容审核标准" in manage_js


def test_auto_slice_label_editor_uses_progressive_disclosure() -> None:
    app_css = (WEB_DIR / "static" / "app.css").read_text(encoding="utf-8")
    auto_slice_js = (WEB_DIR / "static" / "auto-slice.js").read_text(encoding="utf-8")

    assert "expandedSliceLabelIndex" in auto_slice_js
    assert 'class="slice-label-toggle"' in auto_slice_js
    assert 'class="slice-label-body"' in auto_slice_js
    assert 'class="slice-advanced"' in auto_slice_js
    assert "syncSliceProfileFromForm();" in auto_slice_js
    assert "确定删除" in auto_slice_js
    assert "aria-expanded" in auto_slice_js
    assert ".slice-label-card.is-expanded" in app_css
    assert ".slice-label-body" in app_css
    assert ".slice-advanced" in app_css


def test_desktop_workspace_uses_stable_fullscreen_shell() -> None:
    page = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    app_css = (WEB_DIR / "static" / "app.css").read_text(encoding="utf-8")
    core_js = (WEB_DIR / "static" / "core.js").read_text(encoding="utf-8")
    manual_js = (WEB_DIR / "static" / "manual.js").read_text(encoding="utf-8")
    auto_slice_js = (WEB_DIR / "static" / "auto-slice.js").read_text(encoding="utf-8")

    assert 'class="app-shell"' in page
    assert 'class="app-sidebar"' in page
    assert 'class="workspace-header"' in page
    assert 'class="workspace-scroll"' in page
    assert 'class="workspace-footer"' in page
    assert 'class="editor-layout"' in page
    assert 'class="generation-aside"' in page
    assert 'class="progress-layout"' in page
    assert 'class="progress-main"' in page
    assert 'class="progress-aside"' in page
    assert 'id="progress-percent"' in page
    assert 'id="progress-stage-heading"' in page
    assert 'class="slice-workbench"' in page
    assert 'id="slice-label-editor"' in page
    assert 'class="management-toolbar"' in page
    assert "updateWorkspaceChrome" in core_js
    assert "updateGenerationSummary" in manual_js
    assert "updateProgressSummary" in manual_js
    assert "#progress-section .stage-tag" in manual_js
    assert "adjustVariants" in manual_js
    assert "updateActiveSliceNav" in auto_slice_js
    assert "height: 100vh" in app_css
    assert "--sidebar-width: 216px" in app_css
    assert "--aside-width: 320px" in app_css
    assert "min-width: 1120px" in app_css
    assert "grid-template-columns: minmax(0, 1fr) var(--aside-width)" in app_css
    assert ".progress-section { width: 100%" in app_css
    assert "width: min(100%, 960px)" not in app_css
