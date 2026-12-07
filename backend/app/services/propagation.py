"""繁殖培育领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService

CLAIM_DELEGATE_ACTIONS = {"登记领苗", "领苗出圃", "凭单领苗", "苗圃发苗"}


class PropagationService(BaseModuleService):
    MODULE = "propagation"
    ENTITY = "繁殖记录"
    OPERATION_TERM = "开始培育"
    ACTION_HOLD = None
    LIST_FIELDS = ["繁殖编号", "母树编号", "繁殖方式", "繁殖数量", "成活数量", "培育地点", "操作人", "操作日期"]
    REQUIRED_FIELDS = ["繁殖编号", "母树编号", "繁殖方式"]
    STATUS_ORDER = ["已繁殖", "培育中", "已成活", "已移栽"]
    ACTION_RULES = {"开始培育": "培育中", "确认成活": "已成活", "登记移栽": "已移栽"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        """苗圃从繁殖记录发起领苗时，统一落到领苗授权单办理，避免绕过授权。"""
        if action in CLAIM_DELEGATE_ACTIONS:
            entry = self.get_entry(entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            values = dict(values or {})
            auth_no = str(
                values.get("授权单号") or values.get("领苗授权单号") or ""
            ).strip()
            if not auth_no:
                return None, "请填写领苗授权单号；实际领苗必须凭已生效的授权单办理"
            from app.services.seedling import claim
            auth, message, _ = claim(
                auth_no,
                values=values,
                actor=str(values.get("操作人") or entry.get("操作人") or "苗圃管理员"),
            )
            return (entry, message) if auth is not None else (None, message)
        return super().run_action(entry_id, action, values)
