"""灾后核销路由：核验成套引用、签发凭条、按原号回查和更正关联。

固定路径必须注册在资源路由 ``/api/{module}`` 之前，否则会被动态段吃掉。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services import writeoff

router = APIRouter(prefix="/api/writeoff", tags=["灾后核销"])


class WriteoffPayload(BaseModel):
    fund_id: int | None = None
    fund_expend_id: int | None = None
    plan_id: int | None = None
    rehab_plan_id: int | None = None
    assessment_id: int | None = None
    burn_area_id: int | None = None
    number: str | None = None
    operator: str = ""
    remark: str = ""

    def resolved_fund(self) -> int:
        value = self.fund_id if self.fund_id is not None else self.fund_expend_id
        if value is None:
            raise HTTPException(status_code=422, detail="缺少 fund_id")
        return value

    def resolved_plan(self) -> int | None:
        return self.plan_id if self.plan_id is not None else self.rehab_plan_id

    def resolved_assessment(self) -> int | None:
        return (
            self.assessment_id
            if self.assessment_id is not None
            else self.burn_area_id
        )


class CorrectionPayload(BaseModel):
    plan_id: int | None = None
    rehab_plan_id: int | None = None
    assessment_id: int | None = None
    burn_area_id: int | None = None
    operator: str = ""

    def resolved_plan(self) -> int:
        value = self.plan_id if self.plan_id is not None else self.rehab_plan_id
        if value is None:
            raise HTTPException(status_code=422, detail="缺少 plan_id")
        return value

    def resolved_assessment(self) -> int:
        value = (
            self.assessment_id
            if self.assessment_id is not None
            else self.burn_area_id
        )
        if value is None:
            raise HTTPException(status_code=422, detail="缺少 assessment_id")
        return value


class CombinedPayload(BaseModel):
    """确认核销与更正关联同时提交。"""

    fund_id: int | None = None
    fund_expend_id: int | None = None
    plan_id: int | None = None
    rehab_plan_id: int | None = None
    assessment_id: int | None = None
    burn_area_id: int | None = None
    number: str | None = None
    operator: str = ""
    remark: str = ""
    corrections: list[CorrectionPayload] = Field(default_factory=list)


class VerifyPayload(BaseModel):
    fund_id: int | None = None
    fund_expend_id: int | None = None
    plan_id: int | None = None
    rehab_plan_id: int | None = None
    assessment_id: int | None = None
    burn_area_id: int | None = None


def _receipt_or_404(number: str) -> dict[str, Any]:
    receipt = writeoff.get_receipt(number)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"核销凭条 {number} 不存在")
    return receipt


@router.get("/receipts")
def list_receipts(fund_id: int | None = None) -> dict:
    return {"items": writeoff.list_receipts(fund_id), "total": len(writeoff.list_receipts(fund_id))}


@router.get("/receipts/{number}")
def get_receipt(number: str) -> dict:
    """按原号打开原核销凭条。"""
    return _receipt_or_404(number)


@router.get("/receipts/{number}/evidence")
def receipt_evidence(number: str) -> dict:
    """按原号回查凭条当时使用过的评估和财务依据。"""
    evidence = writeoff.receipt_evidence(number)
    if evidence is None:
        raise HTTPException(status_code=404, detail=f"核销凭条 {number} 不存在")
    return evidence


@router.post("/verify")
def verify(payload: VerifyPayload) -> dict:
    """核验新核销的成套引用（只查不签）。"""
    fund_id = payload.fund_id if payload.fund_id is not None else payload.fund_expend_id
    if fund_id is None:
        raise HTTPException(status_code=422, detail="缺少 fund_id")
    return writeoff.verify_set(
        fund_id,
        plan_id=payload.plan_id if payload.plan_id is not None else payload.rehab_plan_id,
        assessment_id=(
            payload.assessment_id
            if payload.assessment_id is not None
            else payload.burn_area_id
        ),
    )


@router.post("/confirm")
def confirm(payload: WriteoffPayload) -> dict:
    """确认核销：成套引用核验通过后签发凭条。"""
    receipt, message, problems = writeoff.confirm(
        payload.resolved_fund(),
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
        "checks": problems,
    }


@router.post("/corrections")
def correct(payload: CorrectionPayload) -> dict:
    """更正恢复方案手填的过火评估关联。"""
    plan, message = writeoff.correct_association(
        payload.resolved_plan(), payload.resolved_assessment(), operator=payload.operator
    )
    return {"ok": plan is not None, "message": message, "entry": plan}


@router.post("/receipts")
def create_receipt(payload: WriteoffPayload) -> dict:
    """确认核销（面向费用页“确认核销”按钮的提交入口）。"""
    return confirm(payload)


@router.post("/receive")
def receive_receipt(payload: WriteoffPayload) -> dict:
    """兼容入口：与 /confirm 同义，签发成套核验通过的核销凭条。"""
    receipt, message, problems = writeoff.confirm(
        payload.resolved_fund(),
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
        "checks": problems,
    }


@router.post("/submit")
def submit(payload: CombinedPayload) -> dict:
    """确认核销和更正关联一起提交：两部分落在同一个事务里，全部生效或全部回滚。"""
    fund_id = payload.fund_id if payload.fund_id is not None else payload.fund_expend_id
    corrections = [
        {
            "plan_id": correction.resolved_plan(),
            "assessment_id": correction.resolved_assessment(),
            "operator": correction.operator,
        }
        for correction in payload.corrections
    ]
    if fund_id is None:
        return {
            "ok": False,
            "message": "缺少 fund_id",
            "corrections": [],
            "receipt": None,
        }
    return writeoff.submit_overall(
        fund_id,
        corrections,
        plan_id=payload.plan_id if payload.plan_id is not None else payload.rehab_plan_id,
        assessment_id=(
            payload.assessment_id
            if payload.assessment_id is not None
            else payload.burn_area_id
        ),
        number=payload.number,
        operator=payload.operator,
        remark=payload.remark,
    )


@router.get("/prepare/{fund_id}")
def prepare(fund_id: int) -> dict:
    """费用页恢复原凭条：可继续处理的工程、已签旧证据、新单要查的依据。"""
    return writeoff.prepare(fund_id)


@router.get("/funds/{fund_id}")
def fund_panel(fund_id: int) -> dict:
    """费用页恢复原凭条（与 prepare 同义）。"""
    return writeoff.prepare(fund_id)


@router.get("/funds/{fund_id}/receipts")
def fund_receipts(fund_id: int) -> dict:
    """费用页按原号恢复原凭条：返回该经费记录签发的全部凭条。"""
    receipts = writeoff.list_receipts(fund_id)
    return {
        "fund_id": fund_id,
        "items": receipts,
        "total": len(receipts),
        "receipts": receipts,
        "已签旧证据": receipts,
    }


@router.get("/plans/{plan_id}/trace")
def plan_trace(plan_id: int) -> dict:
    """灾后恢复追查：核销完成后交还的工程依据。"""
    trace = writeoff.plan_trace(plan_id)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"恢复方案 {plan_id} 不存在或已归档")
    return trace
