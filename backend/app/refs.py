"""跨模块引用记录的统一扫描入口。

看板的链路汇总、引用明细，以及灾后核销的工程凭据查验都从这里读取
``_cross_refs``。把“遍历记录 / 取引用 / 计数”的写法收拢到一处，避免
同一套口径在不同接口里各写一遍。
"""
from __future__ import annotations

from typing import Any, Iterable, Iterator


def module_summary(module: str, label: str, rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """模块摘要：总数、待处理、异常和状态分布。

    计数口径：``pending`` / ``abnormal`` 都是逐条记录的真值计数，
    ``status_breakdown`` 按记录当前 ``status`` 归类，缺省记为“未知”。
    """
    rows = list(rows)
    total = len(rows)
    pending = sum(1 for row in rows if row.get("pending"))
    abnormal = sum(1 for row in rows if row.get("abnormal"))
    statuses: dict[str, int] = {}
    for row in rows:
        status = row.get("status", "未知")
        statuses[status] = statuses.get(status, 0) + 1
    return {
        "module": module,
        "label": label,
        "total": total,
        "pending": pending,
        "abnormal": abnormal,
        "status_breakdown": statuses,
    }


def refs_of(row: dict[str, Any]) -> dict[str, list[int]]:
    """取一条记录的跨模块引用；没有引用时返回空字典。"""
    return row.get("_cross_refs", {})


def has_cross_refs(row: dict[str, Any]) -> bool:
    """该记录是否存在有效的跨模块引用。"""
    return bool(refs_of(row))


def cross_ref_records(rows: Iterable[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """逐条产出带跨模块引用的记录（看板引用明细与核销查验共用）。"""
    for row in rows:
        cross = refs_of(row)
        if cross:
            yield row


def count_cross_ref_records(rows: Iterable[dict[str, Any]]) -> int:
    """引用记录数：一条记录不论引用多少个模块，都只计一次。"""
    return sum(1 for _ in cross_ref_records(rows))


def cross_ref_detail(
    module: str, label_field: str, rows: Iterable[dict[str, Any]]
) -> Iterator[dict[str, Any]]:
    """引用明细条目：id、状态、标签与引用模块。"""
    for row in cross_ref_records(rows):
        yield {
            "id": row["id"],
            "status": row.get("status"),
            "label": row.get(label_field, ""),
            "cross_refs": refs_of(row),
        }
