"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS

# 仅作为持久化凭据/答复台账存在的内部模块，不进入运营概览。
INTERNAL_MODULES = {"digitization_artifacts", "delivery_receipts", "digitization_answers"}


class _Transaction:
    """一次写事务里按需加载的模块快照；提交时统一落盘。"""

    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.loaded: dict[str, list] = {}

    def records(self, module: str) -> list:
        if module not in self.loaded:
            self.loaded[module] = Store.read(self.db, module)
        return self.loaded[module]


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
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
    def edit(self, module):
        """开启（或复用）一次写事务。

        BEGIN IMMEDIATE 会串行化所有写操作，跨模块续做/撤回因此可以做到读改写一致。
        嵌套调用复用外层事务，结束时把本次触碰过的所有模块一起提交。
        """
        current = self.active.get()
        if current is not None:
            current.records(module)
            yield
            return

        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            transaction = _Transaction(db)
            token = self.active.set(transaction)
            try:
                transaction.records(module)
                yield
                for name, records in transaction.loaded.items():
                    db.execute(
                        "INSERT INTO modules (name, records) VALUES (?,?) "
                        "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
                        (name, json.dumps(records, ensure_ascii=False)),
                    )
            finally:
                self.active.reset(token)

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
        if active is not None:
            return active.records(module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                if key in INTERNAL_MODULES:
                    continue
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
