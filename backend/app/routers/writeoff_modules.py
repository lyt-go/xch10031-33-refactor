"""灾后核销的模块侧入口：经费页和恢复页上直接发起核验、签收与更正。

这些路径段数多于资源路由的动态段，注册在资源路由之前也更稳妥。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.routers.writeoff import CorrectionPayload, WriteoffPayload
from app.services import writeoff

router = APIRouter(prefix="/api", tags=["灾后核销"])


@router.get("/fund_expend/{fund_id}/writeoff")
def fund_writeoff_panel(fund_id: int) -> dict:
    """费用页：可继续处理的工程、已签旧证据、新单要查的依据。"""
    return writeoff.prepare(fund_id)


@router.post("/fund_expend/{fund_id}/writeoff")
def fund_writeoff_confirm(fund_id: int, payload: WriteoffPayload) -> dict:
    """费用页确认核销：只从这笔经费记录领取成套凭件。"""
    receipt, message, problems = writeoff.confirm(
        fund_id,
        plan_id=payload.resolved_plan(),
        assessment_id=payload.resolved_assessment(),
        number=payload.number,
        operator=payload.operator,
        remark=payload.remark,
    )
    return {
        "ok": receipt is not None,
        "message": message,
        "entry": receipt,
        "receipt": receipt,
        "problems": problems,
    }


@router.get("/fund_expend/{fund_id}/writeoff/receipts")
def fund_writeoff_receipts(fund_id: int) -> dict:
    receipts = writeoff.list_receipts(fund_id)
    return {
        "fund_id": fund_id,
        "items": receipts,
        "total": len(receipts),
        "receipts": receipts,
        "已签旧证据": receipts,
    }


@router.get("/rehab_plan/{plan_id}/writeoff")
def plan_writeoff_trace(plan_id: int) -> dict:
    """灾后恢复追查：核销完成后交还的工程依据。"""
    trace = writeoff.plan_trace(plan_id)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"恢复方案 {plan_id} 不存在或已归档")
    return trace


@router.post("/rehab_plan/{plan_id}/writeoff/corrections")
def plan_writeoff_correction(plan_id: int, payload: CorrectionPayload) -> dict:
    """更正恢复方案手填的过火评估关联。"""
    plan, message = writeoff.correct_association(
        plan_id, payload.resolved_assessment(), operator=payload.operator
    )
    return {"ok": plan is not None, "message": message, "entry": plan}
