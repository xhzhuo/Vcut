"""Goal prompt and review-criteria preset routes."""

from fastapi import APIRouter

from vcut.web.services import presets as service

router = APIRouter()
router.add_api_route("/api/brands/{brand}/prompts", service.list_prompts, methods=["GET"])
router.add_api_route("/api/brands/{brand}/prompts", service.create_prompt, methods=["POST"])
router.add_api_route("/api/brands/{brand}/prompts/{pid}", service.update_prompt, methods=["PUT"])
router.add_api_route("/api/brands/{brand}/prompts/{pid}", service.delete_prompt, methods=["DELETE"])
router.add_api_route("/api/review/default-criteria", service.default_review_criteria, methods=["GET"])
router.add_api_route("/api/review/criteria", service.list_global_review_criteria, methods=["GET"])
router.add_api_route("/api/review/criteria", service.create_review_criteria, methods=["POST"])
router.add_api_route("/api/review/criteria/{pid}", service.update_review_criteria, methods=["PUT"])
router.add_api_route("/api/review/criteria/{pid}", service.delete_review_criteria, methods=["DELETE"])
router.add_api_route("/api/brands/{brand}/review-criteria", service.list_brand_review_criteria, methods=["GET"])

__all__ = ["router"]
