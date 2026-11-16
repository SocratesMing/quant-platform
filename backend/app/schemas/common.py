"""通用响应包装。"""

from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class ApiResponse(BaseModel, Generic[T]):
    code: int = 0
    message: str = "ok"
    data: T | None = None

    @classmethod
    def ok(cls, data: T, message: str = "ok") -> ApiResponse[T]:
        return cls(code=0, message=message, data=data)

    @classmethod
    def fail(cls, message: str, code: int = 1) -> ApiResponse[T]:
        return cls(code=code, message=message, data=None)


class Page(BaseModel, Generic[T]):
    total: int = 0
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=200)
    items: list[T] = Field(default_factory=list)
