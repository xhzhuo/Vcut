"""Stable method/path contract for the public Web API."""

from vcut.web.app import app


EXPECTED_ROUTES = {
    ("GET", "/"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),
    ("GET", "/api/auth/status"),
    ("GET", "/api/storage"),
    ("GET", "/api/brands"),
    ("POST", "/api/brands"),
    ("DELETE", "/api/brands/{brand}"),
    ("GET", "/api/brands/{brand}/xlsx"),
    ("GET", "/api/brands/{brand}/files"),
    ("POST", "/api/brands/{brand}/files"),
    ("DELETE", "/api/brands/{brand}/files/{filename}"),
    ("GET", "/api/brands/{brand}/slice-profile"),
    ("PUT", "/api/brands/{brand}/slice-profile"),
    ("POST", "/api/brands/{brand}/auto-slice-tasks"),
    ("GET", "/api/auto-slice-tasks/{task_id}"),
    ("GET", "/api/brands/{brand}/auto-slice/result"),
    ("PUT", "/api/brands/{brand}/auto-slice/result"),
    ("POST", "/api/brands/{brand}/auto-slice/confirm"),
    ("POST", "/api/tasks"),
    ("GET", "/api/tasks"),
    ("GET", "/api/tasks/{task_id}"),
    ("POST", "/api/tasks/{task_id}/abort"),
    ("GET", "/api/tasks/{task_id}/download"),
    ("GET", "/api/tasks/{task_id}/download/{variant_index}"),
    ("GET", "/api/brands/{brand}/outputs"),
    ("GET", "/api/brands/{brand}/outputs/{filename}/plan"),
    ("POST", "/api/brands/{brand}/outputs/{filename}/feedback"),
    ("PUT", "/api/brands/{brand}/outputs/{filename}"),
    ("DELETE", "/api/brands/{brand}/outputs/{filename}"),
    ("GET", "/api/brands/{brand}/outputs/{filename}/download"),
    ("GET", "/api/brands/{brand}/prompts"),
    ("POST", "/api/brands/{brand}/prompts"),
    ("PUT", "/api/brands/{brand}/prompts/{pid}"),
    ("DELETE", "/api/brands/{brand}/prompts/{pid}"),
    ("GET", "/api/review/default-criteria"),
    ("GET", "/api/review/criteria"),
    ("POST", "/api/review/criteria"),
    ("PUT", "/api/review/criteria/{pid}"),
    ("DELETE", "/api/review/criteria/{pid}"),
    ("GET", "/api/brands/{brand}/review-criteria"),
}


def test_public_api_method_path_contract() -> None:
    actual = {
        (method, route.path)
        for route in app.routes
        if route.path == "/" or route.path.startswith("/api/")
        for method in (route.methods or set())
    }
    assert actual == EXPECTED_ROUTES
