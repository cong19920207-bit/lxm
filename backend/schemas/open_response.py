"""Response metadata for the public v1 contract. Keep the original wire payloads intact."""
from typing import Generic, TypeVar

from pydantic import BaseModel, Field

Payload = TypeVar("Payload")


class OpenResult(BaseModel, Generic[Payload]):
    code: int = Field(description="0 表示成功，非零时按业务码处理。")
    message: str
    data: Payload | None


class DetailError(BaseModel):
    detail: str


OPEN_ERRORS = {
    401: {"model": DetailError, "description": "缺少有效的 Bearer API Key 或账号已禁用"},
    503: {"model": OpenResult[None], "description": "服务维护中（20126）"},
}


def result(payload, description: str):
    """Document the JSON structure without filtering optional keys on old clients."""
    return {200: {"model": OpenResult[payload], "description": description}}
