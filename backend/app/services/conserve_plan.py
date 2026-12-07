"""养护方案领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService

CLAIM_DELEGATE_ACTIONS = {"凭单开工", "开工领用", "领苗开工"}


class ConservePlanService(BaseModuleService):
    MODULE = "conserve_plan"
    ENTITY = "养护方案"
    OPERATION_TERM = "提交审批"
    ACTION_HOLD = None
    LIST_FIELDS = ["方案编号", "古树编号", "养护类型", "养护措施", "实施周期", "经费预算", "编制人", "编制日期"]
    REQUIRED_FIELDS = ["方案编号", "古树编号", "养护类型"]
    STATUS_ORDER = ["编制中", "待审批", "实施中", "已验收"]
    ACTION_RULES = {"提交审批": "待审批", "开始实施": "实施中", "验收完成": "已验收"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        """养护方案凭领苗授权单办理开工领用；实领仍记在授权单和流水上。"""
        if action in CLAIM_DELEGATE_ACTIONS:
            entry = self.get_entry(entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            values = dict(values or {})
            auth_no = str(
                values.get("授权单号") or values.get("领苗授权单号") or ""
            ).strip()
            if not auth_no:
                return None, "请填写领苗授权单号；开工领用必须凭已生效的授权单"
            from app.services.seedling import claim
            auth, message, _ = claim(
                auth_no,
                values=values,
                plan_no=str(entry.get("方案编号") or ""),
                actor=str(values.get("操作人") or entry.get("编制人") or "养护人员"),
            )
            return (entry, message) if auth is not None else (None, message)
        return super().run_action(entry_id, action, values)
