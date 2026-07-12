"""Goal prompt and review-criteria preset routes."""

from fastapi import APIRouter, Depends

from vcut.web.dependencies import get_current_user
from vcut.web.schemas import PresetCreateRequest, PresetResponse, PresetUpdateRequest, payload
from vcut.web.services import presets as service

router = APIRouter()
router.add_api_route("/api/brands/{brand}/prompts", service.list_prompts, methods=["GET"])


async def create_prompt(brand: str, body: PresetCreateRequest, current_user: str = Depends(get_current_user)):
    return await service.create_prompt(brand, payload(body), current_user)


async def update_prompt(brand: str, pid: str, body: PresetUpdateRequest, current_user: str = Depends(get_current_user)):
    return await service.update_prompt(brand, pid, payload(body, exclude_none=True), current_user)


async def create_review_criteria(body: PresetCreateRequest, current_user: str = Depends(get_current_user)):
    return await service.create_review_criteria(payload(body), current_user)


async def update_review_criteria(pid: str, body: PresetUpdateRequest, current_user: str = Depends(get_current_user)):
    return await service.update_review_criteria(pid, payload(body, exclude_none=True), current_user)


router.add_api_route("/api/brands/{brand}/prompts", create_prompt, methods=["POST"], response_model=PresetResponse)
router.add_api_route("/api/brands/{brand}/prompts/{pid}", update_prompt, methods=["PUT"], response_model=PresetResponse)
router.add_api_route("/api/brands/{brand}/prompts/{pid}", service.delete_prompt, methods=["DELETE"])
router.add_api_route("/api/review/default-criteria", service.default_review_criteria, methods=["GET"])
router.add_api_route("/api/review/criteria", service.list_global_review_criteria, methods=["GET"])
router.add_api_route("/api/review/criteria", create_review_criteria, methods=["POST"], response_model=PresetResponse)
router.add_api_route("/api/review/criteria/{pid}", update_review_criteria, methods=["PUT"], response_model=PresetResponse)
router.add_api_route("/api/review/criteria/{pid}", service.delete_review_criteria, methods=["DELETE"])
router.add_api_route("/api/brands/{brand}/review-criteria", service.list_brand_review_criteria, methods=["GET"])

__all__ = ["router"]
