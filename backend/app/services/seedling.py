"""领苗授权领域服务：按苗批、接收片区和有效数量授权，办理开工领用、收回和回执核对。

台账（苗批余量）只是汇总视图，实际是否还能领苗一律从领苗授权单和领苗流水重新
计算，避免繁殖台账汇入失败或回执迟到时，现场把同一批苗二次发出。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

BATCH = "nursery_batch"
AUTH = "seedling_authorization"
PICKUP = "pickup_record"

AUTH_STATUSES = ["待生效", "已生效", "待回报", "已领用", "已收回"]
PICKUP_STATUSES = ["待回报", "已回报", "已撤回", "已作废"]

# 同一份授权单只用同一套动作名称；别名只做兼容，不改变语义。
CLAIM_ACTIONS = {
    "开工领用", "领苗", "办理领用", "开始领用", "凭授权单领苗", "办理领苗",
    "领用", "出圃领苗", "凭单领苗",
}
REVOKE_ACTIONS = {"收回授权", "收回", "撤回授权", "撤销授权", "收回领苗授权"}
RECEIPT_ACTIONS = {
    "回报装车", "装车回报", "确认回报", "回报回执", "回执确认", "登记回执",
    "装车回执", "回执", "补回执",
}
RECONCILE_ACTIONS = {"核对余量", "核对", "对账", "汇入台账", "重试汇入", "核对实领"}


def _as_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _area(value: Any) -> str:
    """片区名归一化：东坡方案/东坡片区都按东坡认，但不能跨片区。"""
    text = str(value or "").strip()
    for suffix in ("方案", "片区", "领苗区"):
        if text.endswith(suffix) and len(text) > len(suffix):
            text = text[: -len(suffix)]
    return text.casefold()


def _plan(value: Any) -> str:
    return str(value or "").strip().casefold()


def _batch_by_no(batch_rows: list[dict[str, Any]], batch_no: str) -> dict[str, Any] | None:
    return next((row for row in batch_rows if str(row.get("苗批编号")) == batch_no), None)


def _auth_by_no(auth_rows: list[dict[str, Any]], auth_no: str) -> dict[str, Any] | None:
    return next((row for row in auth_rows if str(row.get("授权单号")) == auth_no), None)


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((_as_int(row.get("id")) for row in rows), default=0) + 1


def _pickups_for(pickup_rows: list[dict[str, Any]], *, auth_no: str = "", batch_no: str = "") -> list[dict[str, Any]]:
    """按授权单/苗批取实领流水；已撤回仍占已出圃数量，只有已作废不再计数。"""
    return [
        row for row in pickup_rows
        if (not auth_no or str(row.get("授权单号")) == auth_no)
        and (not batch_no or str(row.get("苗批编号")) == batch_no)
        and row.get("status") != "已作废"
    ]


def _pickup_totals(pickup_rows: list[dict[str, Any]]) -> tuple[int, int]:
    """返回（已出圃数量，待回报数量），流水是实领的唯一事实来源。"""
    picked = sum(_as_int(row.get("领取数量")) for row in pickup_rows)
    pending = sum(
        _as_int(row.get("领取数量"))
        for row in pickup_rows
        if row.get("status") == "待回报"
    )
    return picked, pending


def _sync_authorization(auth: dict[str, Any], pickup_rows: list[dict[str, Any]]) -> list[str]:
    """按流水重算授权单的实领/剩余数量，保留已收回状态和实领唯一计一次。"""
    conflicts: list[str] = []
    auth_no = str(auth.get("授权单号"))
    picks = _pickups_for(pickup_rows, auth_no=auth_no)
    picked, pending = _pickup_totals(picks)
    authorized = _as_int(auth.get("授权数量"))
    revoked = _as_int(auth.get("收回数量"))
    effective = authorized - revoked
    if effective < 0:
        conflicts.append(f"授权单 {auth_no} 收回数量超过授权数量")
        effective = 0
    if picked > authorized:
        conflicts.append(f"授权单 {auth_no} 实领 {picked} 株超过授权数量 {authorized} 株")
    remaining = max(effective - picked, 0)

    auth["有效数量"] = effective
    auth["实领数量"] = picked
    auth["待回报数量"] = pending
    auth["剩余可领数量"] = remaining

    # 已收回是撤销痕迹，不因补回执而消失；否则按流水推进状态。
    if auth.get("status") == "已收回":
        status = "已收回"
    elif pending:
        status = "待回报"
    elif effective > 0 and picked >= effective:
        status = "已领用"
    elif effective > 0:
        status = "已生效"
    else:
        status = "已收回"
    auth["status"] = status
    auth["pending"] = pending > 0
    return conflicts


def _derive_batch(
    batch: dict[str, Any],
    auth_rows: list[dict[str, Any]],
    pickup_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """从授权单和流水推导苗批的真实余量，不依赖台账里的旧数字。

    一份授权单已占用的数量 = max(有效数量, 实领数量)：未领用的份额算预留，
    已出圃但授权随后被收回的份额仍然算消耗，绝不会重新变成可授权余量。
    """
    batch_no = str(batch.get("苗批编号"))
    total = _as_int(batch.get("苗批数量"))
    auths = [row for row in auth_rows if str(row.get("苗批编号")) == batch_no]
    authorized = sum(_as_int(row.get("有效数量")) for row in auths)
    revoked = sum(_as_int(row.get("收回数量")) for row in auths)
    granted = sum(_as_int(row.get("授权数量")) for row in auths)
    picks = _pickups_for(pickup_rows, batch_no=batch_no)
    picked, pending = _pickup_totals(picks)
    consumed = 0
    for auth in auths:
        own = sum(
            _as_int(row.get("领取数量"))
            for row in _pickups_for(pickup_rows, auth_no=str(auth.get("授权单号")))
        )
        consumed += max(_as_int(auth.get("有效数量")), own)
    available = total - consumed
    conflicts: list[str] = []
    if available < 0:
        conflicts.append(
            f"苗批 {batch_no} 已占用 {consumed} 株超过苗批数量 {total} 株"
        )
    if picked > granted:
        conflicts.append(
            f"苗批 {batch_no} 已出圃 {picked} 株超过累计授权数量 {granted} 株"
        )
    return {
        "苗批编号": batch_no,
        "苗批数量": total,
        "已授权数量": authorized,
        "已收回数量": revoked,
        "已出圃数量": picked,
        "待回报数量": pending,
        "可授权数量": max(available, 0),
        "已占用数量": consumed,
        "授权超量": available < 0,
        "实领超量": picked > granted,
        "冲突": conflicts,
        "领苗流水": picks,
        "授权单": auths,
    }


def _apply_batch_ledger(batch: dict[str, Any], derived: dict[str, Any]) -> None:
    batch["已授权数量"] = derived["已授权数量"]
    batch["已收回数量"] = derived["已收回数量"]
    batch["已出圃数量"] = derived["已出圃数量"]
    batch["待回报数量"] = derived["待回报数量"]
    batch["可授权数量"] = derived["可授权数量"]
    batch["汇入状态"] = "已汇入"
    if batch.get("status") != "已关闭":
        if derived["可授权数量"] <= 0:
            batch["status"] = "已领完"
        elif derived["已出圃数量"] > 0:
            batch["status"] = "部分出圃"
        else:
            batch["status"] = "可授权"


def batch_availability(batch_no: str) -> dict[str, Any] | None:
    """供现场岗即时查询：苗批是否已被领用、谁领走了多少、还能授权多少。"""
    batch = _batch_by_no(store.rows(BATCH), batch_no)
    if batch is None:
        return None
    auth_rows = store.rows(AUTH)
    pickup_rows = store.rows(PICKUP)
    derived = _derive_batch(batch, auth_rows, pickup_rows)
    ledger_matches = all(
        _as_int(batch.get(field)) == derived[field]
        for field in ("已授权数量", "已收回数量", "已出圃数量", "待回报数量", "可授权数量")
    )
    recipients = []
    for auth in derived["授权单"]:
        picks = _pickups_for(pickup_rows, auth_no=str(auth.get("授权单号")))
        recipients.append({
            "授权单号": auth.get("授权单号"),
            "方案编号": auth.get("方案编号"),
            "接收片区": auth.get("接收片区"),
            "status": auth.get("status"),
            "状态": auth.get("status"),
            "授权数量": _as_int(auth.get("授权数量")),
            "有效数量": _as_int(auth.get("有效数量")),
            "实领数量": _as_int(auth.get("实领数量")),
            "剩余可领数量": _as_int(auth.get("剩余可领数量")),
            "待回报数量": _as_int(auth.get("待回报数量")),
            "收回数量": _as_int(auth.get("收回数量")),
            "领苗流水": picks,
        })
    claimed_areas = {str(auth.get("接收片区")) for auth in derived["授权单"] if _as_int(auth.get("实领数量")) > 0}
    return {
        "苗批编号": batch_no,
        "苗批数量": derived["苗批数量"],
        "已授权数量": derived["已授权数量"],
        "已收回数量": derived["已收回数量"],
        "已出圃数量": derived["已出圃数量"],
        "待回报数量": derived["待回报数量"],
        "可授权数量": derived["可授权数量"],
        "台账一致": ledger_matches,
        "汇入状态": batch.get("汇入状态", "已汇入"),
        "已被领用": derived["已出圃数量"] > 0,
        "已领用片区": sorted(claimed_areas),
        "接收方": recipients,
        "领苗流水": derived["领苗流水"],
        "冲突": derived["冲突"],
        "status": batch.get("status"),
    }


def reconcile_batch(batch_no: str) -> tuple[dict[str, Any] | None, str]:
    """核对两边实领和剩余数：重算授权单、重算苗批台账，并报告冲突。"""
    with store.edit_many([AUTH, PICKUP, BATCH]) as records:
        auth_rows = records[AUTH]
        pickup_rows = records[PICKUP]
        batch_rows = records[BATCH]
        batch = _batch_by_no(batch_rows, batch_no)
        if batch is None:
            return None, f"苗批 {batch_no} 不存在"
        conflicts: list[str] = []
        for auth in auth_rows:
            if str(auth.get("苗批编号")) == batch_no:
                conflicts.extend(_sync_authorization(auth, pickup_rows))
        derived = _derive_batch(batch, auth_rows, pickup_rows)
        conflicts.extend(derived["冲突"])
        _apply_batch_ledger(batch, derived)
        summary = batch_availability(batch_no)
        if summary is not None:
            summary["核对冲突"] = conflicts
        message = "苗批余量已核对"
        if conflicts:
            message = "苗批余量已核对，仍有冲突：" + "；".join(conflicts)
        return summary, message


def _resolve_key(values: dict[str, Any]) -> str:
    """只有调用方显式给出幂等键/回执号时才算重试；普通再次领用不能命中旧流水。"""
    for field in ("幂等键", "运输回执号", "领苗请求号", "请求号", "回执号"):
        if str(values.get(field) or "").strip():
            return str(values[field]).strip()
    return ""


def _validate_scope(auth: dict[str, Any], values: dict[str, Any]) -> str | None:
    area = values.get("接收片区", values.get("片区"))
    plan = values.get("方案编号")
    if area and _area(area) != _area(auth.get("接收片区")):
        return (
            f"领苗授权限{ auth.get('接收片区') }领用，"
            f"不能用于{area}；同一授权单不能跨片区领苗"
        )
    if plan and _plan(plan) != _plan(auth.get("方案编号")):
        return (
            f"领苗授权单 {auth.get('授权单号')} 只对应方案 {auth.get('方案编号')}，"
            f"不能用于方案 {plan}"
        )
    return None


def claim(
    auth_no: str,
    *,
    values: dict[str, Any] | None = None,
    plan_no: str | None = None,
    actor: str = "养护人员",
) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
    """凭领苗授权单办理开工领用。

    返回（授权单，消息，领苗流水）。重复办理同一原单时命中最初流水并原样返回，
    不会再记一次实领，也不会把已收回的份额恢复。
    """
    values = dict(values or {})
    with store.edit_many([AUTH, PICKUP, BATCH]) as records:
        auth_rows = records[AUTH]
        pickup_rows = records[PICKUP]
        batch_rows = records[BATCH]
        auth = _auth_by_no(auth_rows, auth_no)
        if auth is None:
            return None, f"领苗授权单 {auth_no} 不存在", None

        if plan_no and _plan(plan_no) != _plan(auth.get("方案编号")):
            return None, (
                f"领苗授权单 {auth_no} 属于方案 {auth.get('方案编号')}，"
                f"不能用于方案 {plan_no}"
            ), None

        scope_error = _validate_scope(auth, values)
        if scope_error:
            return None, scope_error, None

        batch_no = str(auth.get("苗批编号"))
        batch = _batch_by_no(batch_rows, batch_no)
        if batch is None:
            return None, f"领苗授权单 {auth_no} 引用的苗批 {batch_no} 不存在", None

        # 现场/运输班重试原单：显式幂等键必须命中最初流水，重试不新增数量。
        key = _resolve_key(values)
        for record in _pickups_for(pickup_rows):
            if not key or str(record.get("幂等键")) != key:
                continue
            if str(record.get("授权单号")) != auth_no:
                return None, (
                    f"幂等键 {key} 已被授权单 {record.get('授权单号')} 的领苗记录占用，"
                    "不能跨授权单重复领苗"
                ), record
            _sync_authorization(auth, pickup_rows)
            note = (
                "；该授权已收回，重试只返回原始流水，不恢复已收回份额"
                if auth.get("status") == "已收回" else ""
            )
            return auth, (
                f"重复办理命中原始领苗记录 {record.get('领苗流水号')}，"
                f"实领 {record.get('领取数量')} 株只计一次{note}"
            ), record

        status = auth.get("status")
        if status == "待回报":
            return None, "该授权单已有待回报的装车记录，请先回报回执后再领用", None
        if status == "已收回":
            return None, "该领苗授权已收回，剩余份额不能再领，也不能凭重试恢复", None
        if status == "已领用":
            return None, "该领苗授权已全部领用", None
        if status != "已生效":
            return None, "该领苗授权尚未生效", None

        _sync_authorization(auth, pickup_rows)
        remaining = _as_int(auth.get("剩余可领数量"))
        raw_qty = values.get("领取数量", values.get("数量", values.get("实领数量")))
        qty = remaining if raw_qty in (None, "") else _as_int(raw_qty, -1)
        if qty <= 0:
            return None, "领取数量必须为正整数", None
        if qty > remaining:
            return None, (
                f"领取数量 {qty} 株超过授权单有效余量 {remaining} 株；"
                "同一授权单不能超领"
            ), None

        # 苗批总量核对：即使台账尚未汇入，也从授权单和流水核算是否超量。
        derived = _derive_batch(batch, auth_rows, pickup_rows)
        if derived["冲突"]:
            return None, (
                f"苗批 {batch_no} 台账与实领存在冲突，请先核对余量："
                + "；".join(derived["冲突"])
            ), None

        area = str(values.get("接收片区") or values.get("片区") or auth.get("接收片区"))
        pickup_id = _next_id(pickup_rows)
        record = {
            "id": pickup_id,
            "status": "待回报",
            "pending": True,
            "abnormal": False,
            "领苗流水号": f"PICK-{pickup_id:04d}",
            "授权单号": auth_no,
            "苗批编号": batch_no,
            "方案编号": auth.get("方案编号"),
            "接收片区": area,
            "领取数量": qty,
            "幂等键": key or f"{auth_no}-{pickup_id}",
            "运输回执号": str(values.get("运输回执号") or values.get("回执号") or ""),
            "出圃岗": str(values.get("出圃岗") or "出圃岗"),
            "现场岗": str(values.get("现场岗") or "现场岗"),
            "现场受理": str(values.get("现场受理") or "已受理"),
            "回执状态": "待回报",
            "操作人": str(values.get("操作人") or actor),
            "领用日期": str(values.get("领用日期") or ""),
        }
        pickup_rows.append(record)

        auth["实领数量"] = _as_int(auth.get("实领数量")) + qty
        auth["待回报数量"] = _as_int(auth.get("待回报数量")) + qty
        auth["剩余可领数量"] = remaining - qty
        auth["status"] = "待回报"
        auth["pending"] = True
        auth["最近领苗流水号"] = record["领苗流水号"]
        if record["运输回执号"]:
            auth["运输回执号"] = record["运输回执号"]

        # 默认同步台账；显式跳过时只记待汇入，余量仍可从流水核算。
        if not values.get("跳过台账汇入"):
            derived = _derive_batch(batch, auth_rows, pickup_rows)
            _apply_batch_ledger(batch, derived)
        else:
            batch["汇入状态"] = "待汇入"

        return auth, (
            f"已凭授权单 {auth_no} 办理开工领用 {qty} 株，"
            f"出圃岗已签装车，实领回报前该批对现场显示为已领用"
        ), record


def revoke(auth_no: str, *, values: dict[str, Any] | None = None, actor: str = "苗圃管理员") -> tuple[dict[str, Any] | None, str]:
    """收回授权：只收回未领用的有效份额，已出圃株数的接收方不变。"""
    values = dict(values or {})
    with store.edit_many([AUTH, PICKUP, BATCH]) as records:
        auth_rows = records[AUTH]
        pickup_rows = records[PICKUP]
        batch_rows = records[BATCH]
        auth = _auth_by_no(auth_rows, auth_no)
        if auth is None:
            return None, f"领苗授权单 {auth_no} 不存在"
        if auth.get("status") == "已收回":
            return None, "该领苗授权已收回，不能重复收回"

        _sync_authorization(auth, pickup_rows)
        unused = _as_int(auth.get("剩余可领数量"))
        picked = _as_int(auth.get("实领数量"))
        auth["收回数量"] = _as_int(auth.get("收回数量")) + unused
        auth["有效数量"] = _as_int(auth.get("授权数量")) - _as_int(auth.get("收回数量"))
        auth["剩余可领数量"] = 0
        auth["status"] = "已收回"
        auth["pending"] = _as_int(auth.get("待回报数量")) > 0
        auth["收回操作人"] = actor
        auth["收回原因"] = str(values.get("备注") or values.get("remark") or "")

        batch = _batch_by_no(batch_rows, str(auth.get("苗批编号")))
        if batch is not None:
            derived = _derive_batch(batch, auth_rows, pickup_rows)
            _apply_batch_ledger(batch, derived)

        if picked:
            message = (
                f"领苗授权单 {auth_no} 已收回，未领用 {unused} 株释放回苗批；"
                f"已出圃 {picked} 株的接收方保持为{ auth.get('接收片区') }，不退回"
            )
        else:
            message = f"领苗授权单 {auth_no} 已收回，释放 {unused} 株可再授权"
        return auth, message


def confirm_receipt(
    auth_no: str,
    *,
    values: dict[str, Any] | None = None,
    actor: str = "现场岗",
) -> tuple[dict[str, Any] | None, str, list[dict[str, Any]]]:
    """给原领苗回执：只把待回报流水改为已回报，实领数量不再重复累计。"""
    values = dict(values or {})
    with store.edit_many([AUTH, PICKUP, BATCH]) as records:
        auth_rows = records[AUTH]
        pickup_rows = records[PICKUP]
        batch_rows = records[BATCH]
        auth = _auth_by_no(auth_rows, auth_no)
        if auth is None:
            return None, f"领苗授权单 {auth_no} 不存在", []

        pending = [
            row for row in _pickups_for(pickup_rows, auth_no=auth_no)
            if row.get("status") in ("待回报", "已撤回")
        ]
        if not pending:
            _sync_authorization(auth, pickup_rows)
            return auth, "该授权单没有待回报的装车记录，实领数量不变", []

        receipt_no = str(
            values.get("运输回执号") or values.get("回执号")
            or auth.get("运输回执号") or f"RCPT-{auth_no}"
        )
        withdrawn_receipt = False
        for record in pending:
            if record.get("status") == "已撤回":
                withdrawn_receipt = True
            record["status"] = "已回报"
            record["pending"] = False
            record["回执状态"] = "已回报"
            record["运输回执号"] = record.get("运输回执号") or receipt_no
            record["回报操作人"] = actor
            record["现场岗"] = str(values.get("现场岗") or record.get("现场岗") or "现场岗")
            record["回报日期"] = str(values.get("回报日期") or "")

        auth["待回报数量"] = 0
        auth["运输回执号"] = receipt_no
        _sync_authorization(auth, pickup_rows)
        if auth.get("status") == "待回报":
            auth["status"] = "已生效" if _as_int(auth.get("剩余可领数量")) > 0 else "已领用"
        elif auth.get("status") != "已收回" and _as_int(auth.get("实领数量")) >= _as_int(auth.get("有效数量")):
            auth["status"] = "已领用"
        auth["pending"] = False

        batch = _batch_by_no(batch_rows, str(auth.get("苗批编号")))
        if batch is not None:
            derived = _derive_batch(batch, auth_rows, pickup_rows)
            _apply_batch_ledger(batch, derived)

        picked = _as_int(auth.get("实领数量"))
        note = "；迟到的撤回记录已补记回执，已出圃数量仍归原接收方" if withdrawn_receipt else ""
        return auth, (
            f"已登记授权单 {auth_no} 的装车回执，实领 {picked} 株只计一次；"
            f"已收回状态不变，已出圃数量不会回流给其他片区{note}"
        ), pending


def confirm_pickup_record(record_id: int, *, values: dict[str, Any] | None = None, actor: str = "现场岗") -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
    """按领苗流水号确认回执（运输班重连后凭原流水办理）。"""
    record = next((row for row in store.rows(PICKUP) if _as_int(row.get("id")) == record_id), None)
    if record is None:
        return None, f"领苗流水 {record_id} 不存在", None
    if record.get("status") == "已回报":
        return record, "该领苗流水已回报，实领只计一次", record
    if record.get("status") == "已作废":
        return None, "该领苗流水已作废，不能再回报", record
    _, message, _ = confirm_receipt(
        str(record.get("授权单号")), values=values, actor=actor
    )
    refreshed = next(
        (row for row in store.rows(PICKUP) if _as_int(row.get("id")) == record_id), None
    )
    return refreshed, message, refreshed


def revoke_pickup(record_id: int, *, values: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
    """登记撤回：已签装车的出圃数量不能靠撤回洗掉，仍算在原接收方名下。"""
    values = dict(values or {})
    with store.edit_many([AUTH, PICKUP, BATCH]) as records:
        auth_rows = records[AUTH]
        pickup_rows = records[PICKUP]
        batch_rows = records[BATCH]
        record = next(
            (row for row in pickup_rows if _as_int(row.get("id")) == record_id), None
        )
        if record is None:
            return None, f"领苗流水 {record_id} 不存在"
        if record.get("status") in ("已作废", "已撤回"):
            return record, f"领苗流水 {record.get('领苗流水号')} 已是{ record.get('status') }状态"
        auth = _auth_by_no(auth_rows, str(record.get("授权单号")))

        record["status"] = "已撤回"
        record["pending"] = False
        record["abnormal"] = True
        record["撤回原因"] = str(values.get("备注") or values.get("remark") or "")
        record["撤回操作人"] = str(values.get("操作人") or "现场岗")

        if auth is not None:
            _sync_authorization(auth, pickup_rows)
        batch = _batch_by_no(batch_rows, str(record.get("苗批编号")))
        if batch is not None:
            derived = _derive_batch(batch, auth_rows, pickup_rows)
            _apply_batch_ledger(batch, derived)
        return record, (
            f"领苗流水 {record.get('领苗流水号')} 已登记撤回，"
            "已出圃数量仍属于原接收方，不会释放给其他片区重复领取"
        )


class NurseryBatchService(BaseModuleService):
    MODULE = BATCH
    ENTITY = "苗批台账"
    LIST_FIELDS = [
        "苗批编号", "繁殖编号", "母树编号", "供苗圃", "苗批数量",
        "已授权数量", "已收回数量", "已出圃数量", "待回报数量", "可授权数量",
        "汇入状态", "操作人", "建档日期",
    ]
    REQUIRED_FIELDS = ["苗批编号", "繁殖编号"]
    STATUS_ORDER = ["可授权", "部分出圃", "已领完", "已关闭"]
    ACTION_RULES = {"关闭苗批": "已关闭"}
    NEGATIVE_ACTIONS = []

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        if any(str(row.get("苗批编号")) == str(values.get("苗批编号")) for row in rows):
            return None, ["苗批编号已存在"]
        total = _as_int(values.get("苗批数量"), -1)
        if total <= 0:
            return None, ["苗批数量必须为正整数"]
        entry = {"id": _next_id(rows)}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry.update({
            "苗批数量": total,
            "已授权数量": _as_int(values.get("已授权数量")),
            "已收回数量": _as_int(values.get("已收回数量")),
            "已出圃数量": _as_int(values.get("已出圃数量")),
            "待回报数量": _as_int(values.get("待回报数量")),
            "可授权数量": total,
            "汇入状态": str(values.get("汇入状态") or "已汇入"),
            "status": "可授权",
            "pending": False,
            "abnormal": False,
        })
        rows.append(entry)
        return entry, []

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action in RECONCILE_ACTIONS:
            batch = self.get_entry(entry_id)
            if batch is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            summary, message = reconcile_batch(str(batch.get("苗批编号")))
            if summary is None:
                return None, message
            return self.get_entry(entry_id), message
        if action == "关闭苗批":
            return super().run_action(entry_id, action, values)
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"


class SeedlingAuthorizationService(BaseModuleService):
    MODULE = AUTH
    ENTITY = "领苗授权单"
    LIST_FIELDS = [
        "授权单号", "苗批编号", "方案编号", "接收片区", "授权数量", "有效数量",
        "实领数量", "收回数量", "剩余可领数量", "待回报数量", "运输回执号",
        "操作人", "授权日期",
    ]
    REQUIRED_FIELDS = ["苗批编号", "方案编号", "接收片区", "授权数量"]
    STATUS_ORDER = AUTH_STATUSES
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        batch_rows = store.rows(BATCH)
        auth_rows = store.rows(AUTH)
        pickup_rows = store.rows(PICKUP)
        batch_no = str(values.get("苗批编号")).strip()
        batch = _batch_by_no(batch_rows, batch_no)
        if batch is None:
            return None, [f"苗批 {batch_no} 不存在"]
        qty = _as_int(values.get("授权数量"), -1)
        if qty <= 0:
            return None, ["授权数量必须为正整数"]

        auth_no = str(values.get("授权单号") or "").strip()
        if not auth_no:
            auth_no = f"AUTH-{_next_id(auth_rows):04d}"
        if _auth_by_no(auth_rows, auth_no) is not None:
            return None, ["授权单号已存在，同一授权号不能重复领苗"]

        # 可授权数量按授权单和流水实时核算，台账汇入失败时也不会把已出圃的苗再授权。
        derived = _derive_batch(batch, auth_rows, pickup_rows)
        if derived["冲突"]:
            return None, ["苗批余量存在冲突，请先核对余量：" + "；".join(derived["冲突"])]
        available = derived["可授权数量"]
        if qty > available:
            return None, [
                f"苗批 {batch_no} 实际可授权 {available} 株，"
                f"申请的 {qty} 株超出余量；不能把已出圃的苗重复授权"
            ]

        entry = {
            "id": _next_id(auth_rows),
            "status": "已生效",
            "pending": False,
            "abnormal": False,
        }
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry.update({
            "授权单号": auth_no,
            "苗批编号": batch_no,
            "接收片区": str(values.get("接收片区")).strip(),
            "授权数量": qty,
            "有效数量": qty,
            "实领数量": 0,
            "收回数量": 0,
            "剩余可领数量": qty,
            "待回报数量": 0,
            "运输回执号": str(values.get("运输回执号") or ""),
            "操作人": str(values.get("操作人") or "苗圃管理员"),
            "授权日期": str(values.get("授权日期") or ""),
        })
        auth_rows.append(entry)
        derived = _derive_batch(batch, auth_rows, pickup_rows)
        _apply_batch_ledger(batch, derived)
        return entry, []

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        auth_no = str(entry.get("授权单号"))
        values = dict(values or {})

        if action in CLAIM_ACTIONS:
            values.setdefault("操作人", entry.get("操作人") or "养护人员")
            handled, message, _ = claim(auth_no, values=values)
            if handled is None:
                return None, message
            return self.get_entry(entry_id), message
        if action in REVOKE_ACTIONS:
            values.setdefault("操作人", "苗圃管理员")
            handled, message = revoke(auth_no, values=values)
            if handled is None:
                return None, message
            return self.get_entry(entry_id), message
        if action in RECEIPT_ACTIONS:
            handled, message, _ = confirm_receipt(auth_no, values=values)
            if handled is None:
                return None, message
            return self.get_entry(entry_id), message
        if action in RECONCILE_ACTIONS:
            batch_no = str(entry.get("苗批编号"))
            summary, message = reconcile_batch(batch_no)
            if summary is None:
                return None, message
            refreshed = self.get_entry(entry_id)
            return refreshed, message
        if action in ("生效", "确认生效"):
            if entry.get("status") not in ("待生效", "已生效"):
                return None, "只有待生效的授权单可以生效"
            entry["status"] = "已生效"
            entry["pending"] = False
            return entry, f"领苗授权单 {auth_no} 已生效"
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"


class PickupRecordService(BaseModuleService):
    MODULE = PICKUP
    ENTITY = "领苗流水"
    LIST_FIELDS = [
        "领苗流水号", "授权单号", "苗批编号", "方案编号", "接收片区", "领取数量",
        "幂等键", "运输回执号", "出圃岗", "现场岗", "回执状态", "操作人", "领用日期",
    ]
    REQUIRED_FIELDS = ["授权单号", "领取数量"]
    STATUS_ORDER = PICKUP_STATUSES
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action in RECEIPT_ACTIONS:
            record = self.get_entry(entry_id)
            if record is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            record, message, _ = confirm_pickup_record(entry_id, values=values)
            return record, message
        if action in ("撤回领苗", "登记撤回", "撤回"):
            record = self.get_entry(entry_id)
            if record is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            return revoke_pickup(entry_id, values=values)
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
