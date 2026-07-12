"""Automatic slicing profile, task and confirmation routes."""

from fastapi import APIRouter

from vcut.web.services import auto_slice as service

router = APIRouter()
router.add_api_route("/api/brands/{brand}/slice-profile", service.get_slice_profile, methods=["GET"])
router.add_api_route("/api/brands/{brand}/slice-profile", service.save_slice_profile, methods=["PUT"])
router.add_api_route("/api/brands/{brand}/auto-slice-tasks", service.create_auto_slice_task, methods=["POST"])
router.add_api_route("/api/auto-slice-tasks/{task_id}", service.get_auto_slice_task, methods=["GET"])
router.add_api_route("/api/brands/{brand}/auto-slice/result", service.get_auto_slice_result, methods=["GET"])
router.add_api_route("/api/brands/{brand}/auto-slice/result", service.save_auto_slice_result, methods=["PUT"])
router.add_api_route("/api/brands/{brand}/auto-slice/confirm", service.confirm_auto_slice_result, methods=["POST"])

__all__ = ["router"]
