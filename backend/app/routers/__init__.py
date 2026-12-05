"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import dashboard, resource, writeoff, writeoff_modules

# 固定路径（dashboard / writeoff）必须排在资源路由之前注册，
# 否则 /api/dashboard 会被 /api/{module} 的动态段抢先匹配。
ROUTERS = [dashboard, writeoff, writeoff_modules, resource]
