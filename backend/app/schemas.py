"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    # 兼容两种登记写法：扁平字段 values，或直接把业务字段放在请求体顶层。
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None

    @property
    def fields(self) -> dict[str, Any]:
        return self.values or {
            key: value
            for key, value in self.model_extra.items()
            if key not in ("remark",)
        }

    model_config = {"extra": "allow"}


class ActionPayload(BaseModel):
    # 兼容动作名写在 action / 动作 / 动作名 / 操作 下。
    action: str = ""
    动作: str | None = None
    动作名: str | None = None
    操作: str | None = None
    remark: str | None = None
    # 带参数的办理动作（如凭领苗授权单办理领用）从这里传入业务值。
    values: dict[str, Any] = Field(default_factory=dict)
    # 同时接受扁平参数，例如 {"action": "开工领用", "接收片区": "西坡"}
    model_config = {"extra": "allow"}

    @property
    def action_name(self) -> str:
        return (
            self.action
            or self.动作
            or self.动作名
            or self.操作
            or ""
        ).strip()

    @property
    def fields(self) -> dict[str, Any]:
        merged = {
            key: value
            for key, value in self.model_extra.items()
            if key not in ("remark", "values")
        }
        merged.update(self.values)
        return merged
