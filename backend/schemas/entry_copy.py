"""按 Unicode 码点计数。空白只用于必填检查，不裁剪原文。"""
from pydantic import BaseModel, ConfigDict, Field, field_validator


class EntryCopyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    first_text: str = Field(max_length=8)
    second_text: str = Field(max_length=10)

    @field_validator("first_text", "second_text")
    @classmethod
    def require_text(cls, text: str) -> str:
        if not text.strip():
            raise ValueError("文案不能为空")
        return text
