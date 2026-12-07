"""领苗授权专用接口：现场岗签发前的即时查询、授权单办理与苗批核对。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.services import service_for
from app.services.seedling import (
    claim,
    confirm_receipt,
    batch_availability,
    reconcile_batch,
    revoke,
)
from app.schemas import ActionResult

router = APIRouter(prefix="/api", tags=["领苗授权"])


def _service_response(module: str, entry: dict | None, message: str) -> ActionResult:
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.get("/seedling-availability/{batch_no}")
def seedling_availability(batch_no: str) -> dict:
    """现场岗领苗前即时核对：该苗批是否已被领用、谁领走、还能授权多少。"""
    summary = batch_availability(batch_no)
    if summary is None:
        raise HTTPException(status_code=404, detail=f"苗批 {batch_no} 不存在")
    return summary


@router.get("/seedling-authorizations")
def list_authorizations(
    batch_no: str | None = Query(default=None),
    area: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> list[dict]:
    """按苗批/接收片区查领苗授权单，方便现场判断这份授权能不能用。"""
    service = service_for("seedling_authorization")
    rows, _ = service.list_entries(filters={}, page=1, size=1_000_000)
    if batch_no:
        rows = [row for row in rows if str(row.get("苗批编号")) == batch_no]
    if area:
        rows = [row for row in rows if area in str(row.get("接收片区"))]
    if status:
        rows = [row for row in rows if row.get("status") == status]
    return rows


@router.get("/pickups")
def list_pickups(
    authorization_no: str | None = Query(default=None),
    batch_no: str | None = Query(default=None),
) -> list[dict]:
    """运输班重连后凭授权单/苗批查最初有效的领苗流水。"""
    service = service_for("pickup_record")
    rows, _ = service.list_entries(filters={}, page=1, size=1_000_000)
    if authorization_no:
        rows = [row for row in rows if str(row.get("授权单号")) == authorization_no]
    if batch_no:
        rows = [row for row in rows if str(row.get("苗批编号")) == batch_no]
    return rows


@router.post("/seedling-authorizations/{auth_no}/claim", response_model=ActionResult)
def claim_entry(auth_no: str, payload: dict | None = None) -> ActionResult:
    """养护方案凭授权单办理开工领用。"""
    entry, message, _ = claim(auth_no, values=payload or {})
    return _service_response("seedling_authorization", entry, message)


@router.post("/seedling-authorizations/{auth_no}/revoke", response_model=ActionResult)
def revoke_entry(auth_no: str, payload: dict | None = None) -> ActionResult:
    """苗圃收回授权；已领用株数的接收方保持不变。"""
    entry, message = revoke(auth_no, values=payload or {})
    return _service_response("seedling_authorization", entry, message)


@router.post("/seedling-authorizations/{auth_no}/receipt", response_model=ActionResult)
def receipt_entry(auth_no: str, payload: dict | None = None) -> ActionResult:
    """现场岗给原领苗回执，实领数量只计一次。"""
    entry, message, _ = confirm_receipt(auth_no, values=payload or {})
    return _service_response("seedling_authorization", entry, message)


@router.post("/nursery-batches/{batch_no}/reconcile", response_model=ActionResult)
def reconcile_entry(batch_no: str, payload: dict | None = None) -> ActionResult:
    """核对两边实领和剩余数，再把结果汇入苗批台账。"""
    summary, message = reconcile_batch(batch_no)
    return ActionResult(ok=summary is not None, message=message, entry=summary)
