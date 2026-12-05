"""跨模块聚合查询：提供防火指挥数据链路的全景视图。"""
from __future__ import annotations

from fastapi import APIRouter

from app.refs import cross_ref_detail, module_summary
from app.store import store

router = APIRouter(prefix="/api/dashboard", tags=["跨模块仪表板"])

MODULE_LABELS = {
    "weather_station": "气象站监测",
    "fire_risk": "火险等级",
    "fireban_issue": "禁火令发布",
    "watchtower_reg": "瞭望塔登记",
    "duty_watch": "值守记录",
    "fire_report": "火情报告",
    "dispatch_order": "扑救调度",
    "patrol_team": "巡护队伍",
    "fireline_build": "隔离带开设",
    "equipment_use": "装备使用",
    "aerial_patrol": "航空巡护",
    "burn_area": "过火评估",
    "rehab_plan": "灾后恢复",
    "fund_expend": "经费支出",
    "training_exercise": "培训演练",
    "violate_record": "违规记录",
    "volunteer_team": "志愿者队伍",
    "propaganda_camp": "宣传行动",
}

# 跨模块数据链路定义
LINK_CHAINS = {
    "监测链路": {
        "desc": "气象站采集数据 → 火险等级评估 → 禁火令发布",
        "steps": ["weather_station", "fire_risk", "fireban_issue"],
    },
    "发现链路": {
        "desc": "瞭望塔登记 → 值守记录 → 火情报告",
        "steps": ["watchtower_reg", "duty_watch", "fire_report"],
    },
    "扑救链路": {
        "desc": "火情报告 → 扑救调度 → 巡护队伍 → 隔离带开设 → 装备使用",
        "steps": ["fire_report", "dispatch_order", "patrol_team", "fireline_build", "equipment_use"],
    },
    "航空链路": {
        "desc": "航空巡护 → 火情报告 → 扑救调度",
        "steps": ["aerial_patrol", "fire_report", "dispatch_order"],
    },
    "灾后链路": {
        "desc": "火情报告 → 过火评估 → 灾后恢复 → 经费支出",
        "steps": ["fire_report", "burn_area", "rehab_plan", "fund_expend"],
    },
    "管理链路": {
        "desc": "培训演练 + 违规记录 + 志愿者队伍 + 宣传行动",
        "steps": ["training_exercise", "violate_record", "volunteer_team", "propaganda_camp"],
    },
}


def _module_view(module: str) -> tuple[dict, list[dict], list[dict]]:
    """一次读取模块记录，同时产出摘要、原始记录和引用明细（看板各视图共用）。"""
    label = MODULE_LABELS.get(module, module)
    rows = store.rows(module)
    summary = module_summary(module, label, rows)
    refs = list(cross_ref_detail(module, MODULE_LABELS.get(module, ""), rows))
    return summary, rows, refs


def _module_summary(module: str) -> dict:
    return _module_view(module)[0]


@router.get("/chains")
def list_chains() -> list[dict]:
    """列出所有跨模块数据链路定义。"""
    result = []
    for name, chain in LINK_CHAINS.items():
        result.append({
            "name": name,
            "desc": chain["desc"],
            "steps": chain["steps"],
            "step_count": len(chain["steps"]),
        })
    return result


@router.get("/chains/{chain_name}")
def get_chain(chain_name: str) -> dict | None:
    """获取指定链路的全景：每个步骤模块的摘要与详细记录。"""
    if chain_name not in LINK_CHAINS:
        return None
    chain = LINK_CHAINS[chain_name]
    steps_data = []
    for module in chain["steps"]:
        summary, rows, _ = _module_view(module)
        steps_data.append({**summary, "records": rows[:5]})
    return {
        "name": chain_name,
        "desc": chain["desc"],
        "steps": steps_data,
    }


@router.get("/cross-refs")
def all_cross_refs() -> dict:
    """返回所有模块中带跨模块引用的记录汇总。"""
    result = {}
    for module in store.module_names():
        _, _, refs = _module_view(module)
        if refs:
            result[module] = {
                "label": MODULE_LABELS.get(module, module),
                "ref_count": len(refs),
                "items": refs,
            }
    return result


@router.get("/link-overview")
def link_overview() -> dict:
    """跨模块仪表板总览：各链路的统计数据。"""
    chains_overview = []
    for name, chain in LINK_CHAINS.items():
        step_summaries = []
        total_cross_refs = 0
        for module in chain["steps"]:
            summary, _, refs = _module_view(module)
            cross_count = len(refs)
            total_cross_refs += cross_count
            step_summaries.append({
                "module": module,
                "label": MODULE_LABELS.get(module, module),
                "total": summary["total"],
                "pending": summary["pending"],
                "abnormal": summary["abnormal"],
                "cross_ref_count": cross_count,
            })
        chains_overview.append({
            "name": name,
            "desc": chain["desc"],
            "step_count": len(chain["steps"]),
            "cross_refs": total_cross_refs,
            "steps": step_summaries,
        })
    return {"chains": chains_overview}