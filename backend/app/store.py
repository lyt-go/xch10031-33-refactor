"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS writeoffs "
                "(number TEXT PRIMARY KEY, document TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def transaction(self, modules):
        """跨模块写事务：一次性锁定并加载多个模块，提交时写回全部模块。

        核销确认要同时核对恢复方案、过火评估和经费支出，更正关联要同时改
        恢复方案与评估档案；这些动作必须落在同一个 BEGIN IMMEDIATE 里，
        否则并发请求可能读到只改了一半的引用组合。
        """
        modules = list(dict.fromkeys(modules))
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = {module: self.read(db, module) for module in modules}
            token = self.active.set(
                {"db": db, "module": modules[0], "records": records}
            )
            try:
                yield records
                for module in modules:
                    db.execute(
                        "UPDATE modules SET records=? WHERE name=?",
                        (json.dumps(records[module], ensure_ascii=False), module),
                    )
            finally:
                self.active.reset(token)

    @contextmanager
    def snapshot(self, modules):
        """跨模块只读快照：同一连接同一事务里读取多个模块。

        多个 SELECT 要么都看到更正前、要么都看到更正后，不会在更正过程中
        读到“一半旧、一半新”的引用组合。
        """
        modules = list(dict.fromkeys(modules))
        with closing(self.connect()) as db, db:
            db.execute("BEGIN")
            token = self.active.set(
                {"db": db, "module": modules[0],
                 "records": {module: self.read(db, module) for module in modules}}
            )
            try:
                yield self.active.get()["records"]
            finally:
                self.active.reset(token)

    @contextmanager
    def edit(self, module):
        with self.transaction([module]) as records:
            yield records[module]

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        active = self.active.get()
        if active:
            records = active["records"]
            if module in records:
                return records[module]
            return self.read(active["db"], module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def writeoffs(self):
        """已签核销凭条：按原号读取，落库保存以便事后回查。"""
        with closing(self.connect()) as db:
            return {
                number: json.loads(document)
                for number, document in db.execute(
                    "SELECT number, document FROM writeoffs ORDER BY number"
                )
            }

    def find_writeoff(self, number):
        active = self.active.get()
        if active:
            db = active["db"]
            row = db.execute(
                "SELECT document FROM writeoffs WHERE number=?", (number,)
            ).fetchone()
            return json.loads(row[0]) if row else None
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT document FROM writeoffs WHERE number=?", (number,)
            ).fetchone()
            return json.loads(row[0]) if row else None

    def save_writeoff(self, number, document):
        """保存核销凭条；必须在事务中调用，随其他模块一起提交。"""
        active = self.active.get()
        if active is None:
            raise RuntimeError("核销凭条必须在写事务中保存")
        active["db"].execute(
            "INSERT OR REPLACE INTO writeoffs VALUES (?,?)",
            (number, json.dumps(document, ensure_ascii=False)),
        )

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
