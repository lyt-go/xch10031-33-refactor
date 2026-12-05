"""经费支出领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import writeoff


class FundExpendService(BaseModuleService):
    MODULE = "fund_expend"
    ENTITY = "经费台账"
    OPERATION_TERM = "立项登记"
    ACTION_HOLD = None
    LIST_FIELDS = ["支出项目", "资金来源", "预算金额", "已支出", "余额", "经办人", "登记日期", "备注说明"]
    REQUIRED_FIELDS = ["支出项目", "资金来源", "预算金额"]
    STATUS_ORDER = ["待立项", "已立项", "执行中", "已结算", "已审计"]
    ACTION_RULES = {"立项登记": "已立项", "执行支出": "执行中", "结算归档": "已结算", "审计确认": "已审计"}
    NEGATIVE_ACTIONS = []

    def writeoff_panel(self, fund_id: int) -> dict[str, Any] | None:
        """费用页：恢复原凭条并列出可继续处理的工程和已签旧证据。"""
        if self.get_entry(fund_id) is None:
            return None
        return writeoff.prepare(fund_id)
