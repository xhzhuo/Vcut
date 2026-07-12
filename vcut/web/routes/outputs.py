"""Rendered output, edit-plan and feedback routes."""

from fastapi import APIRouter, Depends

from vcut.web.dependencies import get_current_user
from vcut.web.schemas import FeedbackRequest, RenameOutputRequest, RenameOutputResponse, payload
from vcut.web.services import outputs as service

router = APIRouter()
router.add_api_route("/api/brands/{brand}/outputs", service.list_brand_outputs, methods=["GET"])
router.add_api_route("/api/brands/{brand}/outputs/{filename}/plan", service.get_edit_plan, methods=["GET"])


async def save_feedback(brand: str, filename: str, body: FeedbackRequest, current_user: str = Depends(get_current_user)):
    return await service.save_feedback(brand, filename, payload(body), current_user)


async def rename_output(brand: str, filename: str, body: RenameOutputRequest, current_user: str = Depends(get_current_user)):
    return await service.rename_output(brand, filename, payload(body), current_user)


router.add_api_route("/api/brands/{brand}/outputs/{filename}/feedback", save_feedback, methods=["POST"])
router.add_api_route("/api/brands/{brand}/outputs/{filename}", rename_output, methods=["PUT"], response_model=RenameOutputResponse)
router.add_api_route("/api/brands/{brand}/outputs/{filename}", service.delete_output, methods=["DELETE"])
router.add_api_route("/api/brands/{brand}/outputs/{filename}/download", service.download_output, methods=["GET"])

__all__ = ["router"]
