"""Typed HTTP payloads for the VCut Web API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class LoginRequest(ApiModel):
    user: str = ""
    username: str = ""
    password: str = ""


class BrandCreateRequest(ApiModel):
    name: str = ""


class TaskCreateRequest(ApiModel):
    brand: str = ""
    goal: str = ""
    labels: list[str] = Field(default_factory=list)
    variants: int = 1
    unique_src_video: bool = False
    use_understanding: bool = False
    review_criteria: str = ""
    selection_optimizer: bool = False

    @field_validator("variants", mode="before")
    @classmethod
    def parse_variants(cls, value: Any) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            raise ValueError("生成变体数量必须是数字") from None


class SliceProfileRequest(ApiModel):
    labels: list[dict[str, Any]] = Field(default_factory=list)


class AutoSliceResultRequest(ApiModel):
    segments: list[dict[str, Any]] = Field(default_factory=list)


class AutoSliceConfirmRequest(ApiModel):
    overwrite: bool = False


class PresetCreateRequest(ApiModel):
    name: str = ""
    content: str = ""


class PresetUpdateRequest(ApiModel):
    name: str | None = None
    content: str | None = None


class FeedbackRequest(ApiModel):
    rating: int | float = 0
    comment: str = ""
    tags: list[str] = Field(default_factory=list)


class RenameOutputRequest(ApiModel):
    name: str = ""


class TaskCreatedResponse(ApiModel):
    id: str
    status: str


class PresetResponse(ApiModel):
    id: str
    name: str
    content: str


class OkResponse(ApiModel):
    ok: bool


class RenameOutputResponse(ApiModel):
    ok: bool
    new_name: str


def payload(model: ApiModel, *, exclude_none: bool = False) -> dict[str, Any]:
    return model.model_dump(exclude_none=exclude_none)


__all__ = [
    "AutoSliceConfirmRequest",
    "AutoSliceResultRequest",
    "BrandCreateRequest",
    "FeedbackRequest",
    "LoginRequest",
    "OkResponse",
    "PresetCreateRequest",
    "PresetResponse",
    "PresetUpdateRequest",
    "RenameOutputRequest",
    "RenameOutputResponse",
    "SliceProfileRequest",
    "TaskCreateRequest",
    "TaskCreatedResponse",
    "payload",
]
