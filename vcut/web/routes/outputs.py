"""Rendered output, edit-plan and feedback routes."""

from fastapi import APIRouter

from vcut.web.services import outputs as service

router = APIRouter()
router.add_api_route("/api/brands/{brand}/outputs", service.list_brand_outputs, methods=["GET"])
router.add_api_route("/api/brands/{brand}/outputs/{filename}/plan", service.get_edit_plan, methods=["GET"])
router.add_api_route("/api/brands/{brand}/outputs/{filename}/feedback", service.save_feedback, methods=["POST"])
router.add_api_route("/api/brands/{brand}/outputs/{filename}", service.rename_output, methods=["PUT"])
router.add_api_route("/api/brands/{brand}/outputs/{filename}", service.delete_output, methods=["DELETE"])
router.add_api_route("/api/brands/{brand}/outputs/{filename}/download", service.download_output, methods=["GET"])

__all__ = ["router"]
