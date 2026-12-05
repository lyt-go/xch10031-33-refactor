"""灾后核销领域服务：从恢复方案的引用规则领取凭件，核验后签发可回查的凭条。

核验与确认在 ``store.transaction`` 的多模块写事务里完成，只读面板用
``store.snapshot`` 的多模块快照；一次核销只能使用同一工程的“恢复方案 +
过火评估 + 经费支出”成套引用，不会在更正进行中把不同工程的记录拼在一起。
"""
from __future__ import annotations

import copy
import re
from datetime import datetime
from typing import Any

from app.refs import refs_of
from app.store import store

FIRE_CODE = re.compile(r"FR[-－—]?\d+", re.IGNORECASE)
WRITEOFF_PREFIX = "核销"
PROJECT_FIELDS = ("关联火情", "支出项目", "备注说明", "恢复区域")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def project_key(record: dict[str, Any] | None) -> str:
    """取记录所属的工程编号；优先“关联火情”，经费记录从项目/备注里提取。"""
    if not record:
        return ""
    for field in PROJECT_FIELDS:
        found = FIRE_CODE.search(str(record.get(field) or ""))
        if found:
            return found.group(0).upper().replace("－", "-").replace("—", "-")
    return str(record.get("关联火情") or "").strip()


def _ref_ids(record: dict[str, Any] | None, module: str) -> list[int]:
    return list(refs_of(record or {}).get(module, []))


def _plan_for_fund(plan_id: int | None, fund_id: int) -> dict[str, Any] | None:
    """定位经费记录对应的恢复方案。

    指定方案时以它为准（是否引用该经费由 ``check_set`` 连带核对）；
    否则优先找引用了这笔经费的方案，再退回经费记录自己引用的方案。
    """
    if plan_id is not None:
        return store.find("rehab_plan", plan_id)
    for plan in store.rows("rehab_plan"):
        if fund_id in _ref_ids(plan, "fund_expend"):
            return plan
    fund = store.find("fund_expend", fund_id)
    for referenced in _ref_ids(fund, "rehab_plan"):
        plan = store.find("rehab_plan", referenced)
        if plan:
            return plan
    return None


def _assessment_for_plan(
    plan: dict[str, Any] | None, assessment_id: int | None = None
) -> dict[str, Any] | None:
    """定位恢复方案关联的过火评估；显式指定的评估优先，但成套与否交给 check_set。"""
    if assessment_id is not None:
        return store.find("burn_area", assessment_id)
    ids = _ref_ids(plan, "burn_area")
    return store.find("burn_area", ids[0]) if ids else None


def check_set(
    plan: dict[str, Any] | None,
    assessment: dict[str, Any] | None,
    fund: dict[str, Any] | None,
) -> list[str]:
    """检查“方案 + 评估 + 经费”是否同一工程且互相引用成套。"""
    if plan is None:
        return ["找不到关联的恢复方案"]
    if assessment is None:
        return ["找不到关联的过火评估"]
    if fund is None:
        return ["找不到关联的经费支出"]
    problems: list[str] = []
    plan_key = project_key(plan)
    assessment_key = project_key(assessment)
    fund_key = project_key(fund)
    # 工程一致性：双方都能识别工程编号时才比对，避免手填记录缺少编号被误判。
    if plan_key and assessment_key and plan_key != assessment_key:
        problems.append(
            f"恢复方案与过火评估不属于同一工程：{plan_key} / {assessment_key}"
        )
    if plan_key and fund_key and fund_key != plan_key:
        problems.append(
            f"经费支出与恢复方案不属于同一工程：{fund_key} / {plan_key}"
        )
    if assessment["id"] not in _ref_ids(plan, "burn_area"):
        problems.append("恢复方案未引用该过火评估")
    if fund["id"] not in _ref_ids(plan, "fund_expend"):
        problems.append("恢复方案未引用该经费支出")
    plan_refs = _ref_ids(assessment, "rehab_plan")
    if plan_refs and plan["id"] not in plan_refs:
        problems.append("过火评估引用了其他恢复方案")
    fund_plans = _ref_ids(fund, "rehab_plan")
    if fund_plans and plan["id"] not in fund_plans:
        problems.append("经费支出引用了其他恢复方案")
    return problems


def _set_fund_references(
    plan: dict[str, Any], assessment: dict[str, Any], fund: dict[str, Any]
) -> None:
    """经费支出按恢复方案的同一套引用规则领取核销引用凭件。

    只在这个事务里、核验成套通过之后才写入，所以不会出现只改了一半的组合。
    """
    refs = dict(refs_of(fund))
    refs["rehab_plan"] = [plan["id"]]
    refs["burn_area"] = [assessment["id"]]
    fund["_cross_refs"] = refs
    fund["_writeoff_links"] = {
        "rehab_plan": plan["id"],
        "burn_area": assessment["id"],
    }


def _set_fund_receipt(fund: dict[str, Any], receipt: dict[str, Any]) -> None:
    """把已签凭条挂回经费记录，费用页可按原号恢复原凭条。

    只写内部下划线字段，避免改动经费台账对外可见的既有字段。
    """
    numbers = list(fund.get("_writeoff_receipts", []))
    if receipt["number"] not in numbers:
        numbers.append(receipt["number"])
    fund["_writeoff_receipts"] = numbers
    fund["_writeoff_number"] = receipt["number"]
    fund["_writeoff_trace"] = list(fund.get("_writeoff_trace", [])) + [{
        "核销单号": receipt["number"],
        "number": receipt["number"],
        "恢复方案": receipt["plan_id"],
        "过火评估": receipt["assessment_id"],
        "经费支出": receipt["fund_id"],
        "核销日期": receipt["signed_at"],
    }]


def _append_trace(plan: dict[str, Any], receipt: dict[str, Any]) -> None:
    """核销完成后把已经采用的工程依据交还灾后恢复追查。"""
    trace = {
        "核销单号": receipt["number"],
        "number": receipt["number"],
        "恢复方案": plan["id"],
        "过火评估": receipt["assessment_id"],
        "经费支出": receipt["fund_id"],
        "核销日期": receipt["signed_at"],
    }
    plan.setdefault("_writeoff_trace", []).append(trace)
    numbers = list(plan.get("_writeoff_receipts", []))
    if receipt["number"] not in numbers:
        numbers.append(receipt["number"])
    plan["_writeoff_receipts"] = numbers


def _next_number() -> str:
    existing = store.writeoffs()
    sequence = len(existing) + 1
    while True:
        number = f"{WRITEOFF_PREFIX}-{datetime.now():%Y}-{sequence:04d}"
        if number not in existing:
            return number
        sequence += 1


def build_receipt(
    number: str,
    plan: dict[str, Any],
    assessment: dict[str, Any],
    fund: dict[str, Any],
    *,
    operator: str = "",
    remark: str = "",
) -> dict[str, Any]:
    """签发凭条的完整快照：之后关联再更正，凭条仍按原号回查当时的依据。"""
    references = {
        "rehab_plan": [plan["id"]],
        "burn_area": [assessment["id"]],
        "fund_expend": [fund["id"]],
    }
    plan_copy = copy.deepcopy(plan)
    assessment_copy = copy.deepcopy(assessment)
    fund_copy = copy.deepcopy(fund)
    signed_at = _now()
    return {
        "id": number,
        "number": number,
        "receipt_no": number,
        "核销单号": number,
        "status": "已签核销",
        "status_label": "已签核销",
        "project": project_key(plan),
        "plan_id": plan["id"],
        "rehab_plan_id": plan["id"],
        "恢复方案": plan["id"],
        "assessment_id": assessment["id"],
        "burn_area_id": assessment["id"],
        "过火评估": assessment["id"],
        "fund_id": fund["id"],
        "fund_expend_id": fund["id"],
        "经费支出": fund["id"],
        "references": references,
        "cross_refs": references,
        "refs": references,
        "评估依据": assessment_copy,
        "财务依据": fund_copy,
        "恢复依据": plan_copy,
        "assessment": assessment_copy,
        "burn_area": assessment_copy,
        "fund": fund_copy,
        "fund_expend": fund_copy,
        "plan": plan_copy,
        "rehab_plan": plan_copy,
        "signed_at": signed_at,
        "核销日期": signed_at,
        "operator": operator,
        "核销人": operator,
        "remark": remark,
        "备注说明": remark,
    }


def _lookup_candidates(number: str) -> list[str]:
    """按原号读取；不做跨单号的模糊匹配，避免把别的凭条当成原单。"""
    return [str(number).strip()]


def get_receipt(number: str) -> dict[str, Any] | None:
    """按原号读取已签凭条（返回快照副本，调用方改动不影响存证）。"""
    for candidate in _lookup_candidates(str(number)):
        found = store.find_writeoff(candidate)
        if found is not None:
            return copy.deepcopy(found)
    return None


def list_receipts(fund_id: int | None = None) -> list[dict[str, Any]]:
    receipts = sorted(
        store.writeoffs().values(),
        key=lambda doc: (doc.get("signed_at", ""), doc.get("number", "")),
    )
    if fund_id is not None:
        receipts = [doc for doc in receipts if doc.get("fund_id") == fund_id]
    return copy.deepcopy(receipts)


def receipt_evidence(number: str) -> dict[str, Any] | None:
    """按原号回查凭条使用过的评估依据和财务依据。"""
    receipt = get_receipt(number)
    if receipt is None:
        return None
    return {
        "number": receipt["number"],
        "核销单号": receipt["number"],
        "status": receipt.get("status"),
        "references": receipt.get("references"),
        "cross_refs": receipt.get("cross_refs"),
        "评估依据": receipt.get("评估依据"),
        "财务依据": receipt.get("财务依据"),
        "恢复依据": receipt.get("恢复依据"),
        "assessment": receipt.get("assessment"),
        "fund": receipt.get("fund"),
        "plan": receipt.get("plan"),
    }


def verify_set(
    fund_id: int,
    plan_id: int | None = None,
    assessment_id: int | None = None,
) -> dict[str, Any]:
    """只核验不签发：在同一快照里核对方案、评估、经费是否成套。"""
    with store.snapshot(["rehab_plan", "burn_area", "fund_expend"]):
        fund = store.find("fund_expend", fund_id)
        plan = _plan_for_fund(plan_id, fund_id)
        assessment = _assessment_for_plan(plan, assessment_id)
        problems = check_set(plan, assessment, fund)
        references = {
            "rehab_plan": [plan["id"]] if plan else [],
            "burn_area": [assessment["id"]] if assessment else [],
            "fund_expend": [fund_id],
        }
        return {
            "ok": not problems,
            "fund_id": fund_id,
            "plan_id": plan["id"] if plan else None,
            "assessment_id": assessment["id"] if assessment else None,
            "problems": problems,
            "checks": problems,
            "references": references,
            "plan": copy.deepcopy(plan),
            "assessment": copy.deepcopy(assessment),
            "fund": copy.deepcopy(fund),
            "rehab_plan": copy.deepcopy(plan),
            "burn_area": copy.deepcopy(assessment),
            "fund_expend": copy.deepcopy(fund),
        }


def prepare(fund_id: int) -> dict[str, Any]:
    """费用页的核销面板：可继续处理的工程、已签旧证据、新单要查的依据。"""
    with store.snapshot(["rehab_plan", "burn_area", "fund_expend"]):
        fund = store.find("fund_expend", fund_id)
        candidates = []
        if fund is not None:
            for plan in store.rows("rehab_plan"):
                if fund_id not in _ref_ids(plan, "fund_expend"):
                    continue
                assessment = _assessment_for_plan(plan)
                problems = check_set(plan, assessment, fund)
                basis = {
                    "project": project_key(plan),
                    "plan_id": plan["id"],
                    "assessment_id": assessment["id"] if assessment else None,
                    "fund_id": fund_id,
                    "references": {
                        "rehab_plan": [plan["id"]],
                        "burn_area": [assessment["id"]] if assessment else [],
                        "fund_expend": [fund_id],
                    },
                }
                candidates.append({
                    "ok": not problems,
                    "can_continue": not problems,
                    "plan_id": plan["id"],
                    "assessment_id": assessment["id"] if assessment else None,
                    "fund_id": fund_id,
                    "project": project_key(plan),
                    "problems": problems,
                    "checks": problems,
                    "basis": basis,
                    "plan": copy.deepcopy(plan),
                    "assessment": copy.deepcopy(assessment),
                    "fund": copy.deepcopy(fund),
                })
        receipts = list_receipts(fund_id)
        can_continue = [item for item in candidates if item["can_continue"]]
        return {
            "fund_id": fund_id,
            "fund": copy.deepcopy(fund),
            "fund_expend": copy.deepcopy(fund),
            "candidates": candidates,
            "can_continue": can_continue,
            "可以继续处理的工程": can_continue,
            "receipts": receipts,
            "old_receipts": receipts,
            "signed_receipts": receipts,
            "已签旧证据": receipts,
            "basis": can_continue[0]["basis"] if can_continue else None,
            "新单要查的依据": can_continue[0]["basis"] if can_continue else None,
        }


def confirm(
    fund_id: int,
    *,
    plan_id: int | None = None,
    assessment_id: int | None = None,
    number: str | None = None,
    operator: str = "",
    remark: str = "",
) -> tuple[dict[str, Any] | None, str, list[str]]:
    """确认核销：在同一事务里领取成套引用、签发凭条并交还工程依据。

    若原号已经签发，直接返回原凭条快照，不重复签发也不改动它。
    """
    with store.transaction(["rehab_plan", "burn_area", "fund_expend"]):
        return _confirm(
            fund_id, plan_id=plan_id, assessment_id=assessment_id,
            number=number, operator=operator, remark=remark,
        )


def _confirm(
    fund_id: int,
    *,
    plan_id: int | None = None,
    assessment_id: int | None = None,
    number: str | None = None,
    operator: str = "",
    remark: str = "",
) -> tuple[dict[str, Any] | None, str, list[str]]:
    """确认核销的主体逻辑；调用方必须已持有多模块写事务。"""
    if number:
        existing = store.find_writeoff(number)
        if existing is not None:
            return copy.deepcopy(existing), f"核销凭条 {existing['number']} 已签发，按原号回查原凭条", []
    fund = store.find("fund_expend", fund_id)
    plan = _plan_for_fund(plan_id, fund_id)
    assessment = _assessment_for_plan(plan, assessment_id)
    problems = check_set(plan, assessment, fund)
    if problems:
        return None, "核销核验未通过： " + "；".join(problems), problems
    assert plan is not None and assessment is not None and fund is not None
    _set_fund_references(plan, assessment, fund)
    receipt = build_receipt(
        number or _next_number(), plan, assessment, fund,
        operator=operator, remark=remark,
    )
    _append_trace(plan, receipt)
    _set_fund_receipt(fund, receipt)
    store.save_writeoff(receipt["number"], receipt)
    return copy.deepcopy(receipt), f"核销凭条 {receipt['number']} 已签发", []


def correct_association(
    plan_id: int,
    assessment_id: int,
    *,
    operator: str = "",
) -> tuple[dict[str, Any] | None, str]:
    """更正恢复方案手填的过火评估关联，并补齐评估侧的反向引用。"""
    with store.transaction(["rehab_plan", "burn_area"]):
        return _correct_association(plan_id, assessment_id, operator=operator)


def _correct_association(
    plan_id: int,
    assessment_id: int,
    *,
    operator: str = "",
) -> tuple[dict[str, Any] | None, str]:
    """更正关联的主体逻辑；调用方必须已持有恢复方案与评估的写事务。"""
    plan = store.find("rehab_plan", plan_id)
    if plan is None:
        return None, f"恢复方案 {plan_id} 不存在或已归档"
    assessment = store.find("burn_area", assessment_id)
    if assessment is None:
        return None, f"过火评估 {assessment_id} 不存在或已归档"
    refs = dict(refs_of(plan))
    previous = list(refs.get("burn_area", []))
    refs["burn_area"] = [assessment_id]
    plan["_cross_refs"] = refs
    plan.setdefault("_association_corrections", []).append({
        "from": previous,
        "to": [assessment_id],
        "at": _now(),
        "operator": operator,
    })
    assessment_refs = dict(refs_of(assessment))
    linked = list(assessment_refs.get("rehab_plan", []))
    if plan_id not in linked:
        linked.append(plan_id)
    assessment_refs["rehab_plan"] = linked
    assessment["_cross_refs"] = assessment_refs
    return copy.deepcopy(plan), f"恢复方案 {plan_id} 的过火评估关联已更正为 {assessment_id}"


def submit_combined(
    fund_id: int,
    corrections: list[dict[str, Any]],
    *,
    plan_id: int | None = None,
    assessment_id: int | None = None,
    number: str | None = None,
    operator: str = "",
    remark: str = "",
) -> tuple[dict[str, Any] | None, str, list[str], list[dict[str, Any]]]:
    """确认核销与更正关联同时提交：两者落在同一个多模块事务里。

    更正先把恢复方案引用改到新评估，核销随后按改后的引用成套核验；
    如果核销依据与更正结果不成套，整个提交一起回滚，不会留下半套引用。
    """
    correction_results: list[dict[str, Any]] = []
    with store.transaction(["rehab_plan", "burn_area", "fund_expend"]):
        for correction in corrections:
            plan, message = _correct_association(
                correction["plan_id"], correction["assessment_id"],
                operator=correction.get("operator") or operator,
            )
            correction_results.append({"ok": plan is not None, "message": message, "entry": plan})
        receipt, message, problems = _confirm(
            fund_id,
            plan_id=plan_id,
            assessment_id=assessment_id,
            number=number,
            operator=operator,
            remark=remark,
        )
        if receipt is None:
            raise _Rollback(correction_results, message, problems)
        return receipt, message, problems, correction_results


class _Rollback(Exception):
    """事务内业务校验失败：携带待返回的结果回滚后重投。"""

    def __init__(self, corrections, message, problems):
        super().__init__(message)
        self.corrections = corrections
        self.message = message
        self.problems = problems


def submit_overall(
    fund_id: int,
    corrections: list[dict[str, Any]],
    **kwargs: Any,
) -> dict[str, Any]:
    """确认核销和更正关联同时提交的完整回执。

    事务内任一步校验失败时整单回滚，返回 ok=False 和问题清单，调用方
    看到的是“要么全部生效，要么全部不生效”。
    """
    try:
        receipt, message, problems, correction_results = submit_combined(
            fund_id, corrections, **kwargs
        )
    except _Rollback as rollback:
        corrections = [
            {**item, "ok": False, "applied": False, "rolled_back": True}
            for item in rollback.corrections
        ]
        return {
            "ok": False,
            "message": rollback.message,
            "entry": None,
            "receipt": None,
            "corrections": corrections,
            "problems": rollback.problems,
            "checks": rollback.problems,
            "rolled_back": True,
        }
    return {
        "ok": True,
        "message": message,
        "entry": receipt,
        "receipt": receipt,
        "corrections": correction_results,
        "problems": problems,
        "checks": problems,
    }


def plan_trace(plan_id: int) -> dict[str, Any] | None:
    """灾后恢复追查：核销完成后交还的工程依据记录。"""
    plan = store.find("rehab_plan", plan_id)
    if plan is None:
        return None
    return {
        "plan_id": plan_id,
        "恢复方案": plan_id,
        "核销凭条": list(plan.get("_writeoff_receipts", [])),
        "writeoff_trace": copy.deepcopy(plan.get("_writeoff_trace", [])),
        "验收记录": copy.deepcopy(plan.get("_writeoff_trace", [])),
        "references": copy.deepcopy(refs_of(plan)),
    }
