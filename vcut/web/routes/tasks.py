"""Manual render task routes."""

from fastapi import APIRouter, Depends

from vcut.web.dependencies import get_current_user
from vcut.web.schemas import TaskCreateRequest, TaskCreatedResponse, payload
from vcut.web.services import manual_tasks as service

router = APIRouter()


async def create_task(body: TaskCreateRequest, current_user: str = Depends(get_current_user)):
    return await service.create_task(payload(body), current_user)


router.add_api_route("/api/tasks", create_task, methods=["POST"], response_model=TaskCreatedResponse)
router.add_api_route("/api/tasks", service.list_tasks, methods=["GET"])
router.add_api_route("/api/tasks/{task_id}", service.get_task, methods=["GET"])
router.add_api_route("/api/tasks/{task_id}/abort", service.abort_task, methods=["POST"])
router.add_api_route("/api/tasks/{task_id}/download", service.download_task, methods=["GET"])
router.add_api_route("/api/tasks/{task_id}/download/{variant_index}", service.download_task_variant, methods=["GET"])

__all__ = ["router"]
