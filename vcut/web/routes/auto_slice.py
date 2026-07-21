"""Automatic slicing profile, task and confirmation routes."""

from fastapi import APIRouter, Depends

from vcut.web.dependencies import get_current_user
from vcut.web.schemas import (
    AutoSliceConfirmRequest,
    AutoSliceResultRequest,
    SliceProfileRequest,
    TaskCreatedResponse,
    payload,
)
from vcut.web.services import auto_slice as service

router = APIRouter()
router.add_api_route("/api/brands/{brand}/slice-profile", service.get_slice_profile, methods=["GET"])


async def save_slice_profile(brand: str, body: SliceProfileRequest, current_user: str = Depends(get_current_user)):
    return await service.save_slice_profile(brand, payload(body), current_user)


async def save_auto_slice_result(brand: str, body: AutoSliceResultRequest, current_user: str = Depends(get_current_user)):
    return await service.save_auto_slice_result(brand, payload(body), current_user)


async def confirm_auto_slice_result(brand: str, body: AutoSliceConfirmRequest, current_user: str = Depends(get_current_user)):
    return await service.confirm_auto_slice_result(brand, payload(body), current_user)


router.add_api_route("/api/brands/{brand}/slice-profile", save_slice_profile, methods=["PUT"])
router.add_api_route("/api/brands/{brand}/auto-slice-tasks", service.create_auto_slice_task, methods=["POST"], response_model=TaskCreatedResponse)
router.add_api_route("/api/auto-slice-tasks/{task_id}", service.get_auto_slice_task, methods=["GET"])
router.add_api_route("/api/brands/{brand}/auto-slice/result", service.get_auto_slice_result, methods=["GET"])
router.add_api_route("/api/brands/{brand}/auto-slice/result", save_auto_slice_result, methods=["PUT"])
router.add_api_route("/api/brands/{brand}/auto-slice/confirm", confirm_auto_slice_result, methods=["POST"])

__all__ = ["router"]
