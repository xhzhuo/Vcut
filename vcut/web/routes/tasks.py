"""Manual render task routes."""

from fastapi import APIRouter

from vcut.web.services import manual_tasks as service

router = APIRouter()
router.add_api_route("/api/tasks", service.create_task, methods=["POST"])
router.add_api_route("/api/tasks", service.list_tasks, methods=["GET"])
router.add_api_route("/api/tasks/{task_id}", service.get_task, methods=["GET"])
router.add_api_route("/api/tasks/{task_id}/abort", service.abort_task, methods=["POST"])
router.add_api_route("/api/tasks/{task_id}/download", service.download_task, methods=["GET"])
router.add_api_route("/api/tasks/{task_id}/download/{variant_index}", service.download_task_variant, methods=["GET"])

__all__ = ["router"]
