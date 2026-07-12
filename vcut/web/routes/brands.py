"""Brand, storage, xlsx and source-file routes."""

from fastapi import APIRouter

from vcut.web.services import brands as service

router = APIRouter()
router.add_api_route("/api/storage", service.storage_usage, methods=["GET"])
router.add_api_route("/api/brands", service.list_brands, methods=["GET"])
router.add_api_route("/api/brands", service.create_brand, methods=["POST"])
router.add_api_route("/api/brands/{brand}", service.delete_brand, methods=["DELETE"])
router.add_api_route("/api/brands/{brand}/xlsx", service.read_brand_xlsx, methods=["GET"])
router.add_api_route("/api/brands/{brand}/files", service.list_brand_files, methods=["GET"])
router.add_api_route("/api/brands/{brand}/files", service.upload_brand_file, methods=["POST"])
router.add_api_route("/api/brands/{brand}/files/{filename}", service.delete_brand_file, methods=["DELETE"])

__all__ = ["router"]
