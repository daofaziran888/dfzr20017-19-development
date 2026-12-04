"""文献档案领域服务：编目入库非遗相关文献，消费数字化交付回执形成可用副本。"""
from __future__ import annotations

from typing import Any

from app.services import digitization
from app.services.base import BaseModuleService
from app.store import store


class DocumentationService(BaseModuleService):
    MODULE = "documentation"
    ENTITY = "文献条目"
    OPERATION_TERM = "编目入库"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "文献标题", "文献类型", "索引编号", "可用副本产物",
        "可用副本版本", "可用副本回执号", "入库日期",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["文献标题", "文献类型", "索引编号"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"编目入库": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _consume_receipt(self, doc: dict[str, Any]) -> str | None:
        """只有验证通过、已批准交付且版本一致的同一回执才能替换可用副本。"""
        receipt = digitization.apply_receipt_to_document(doc)
        if receipt is None:
            return None
        return (f"已采用数字化交付回执 {receipt['回执号']} 的产物 {receipt['产物编号']}"
                f"（{receipt['版本']}）作为可用副本")

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super()._create_entry(values)
        if entry is not None:
            entry["底本状态"] = digitization.AVAILABLE
            note = self._consume_receipt(entry)
            if note:
                entry["备注说明"] = (str(entry.get("备注说明") or "") + f"[{note}]").strip()
        return entry, missing

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action != "编目入库":
            return super()._run_action(entry_id, action)

        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("底本状态") == digitization.WITHDRAWN:
            return None, "底本已撤回等候复核，暂不能编目入库"

        note = self._consume_receipt(entry)
        result, message = super()._run_action(entry_id, action)
        if result is None:
            return result, message
        if note:
            result["可用副本来源"] = "数字化交付回执"
            message = f"{message}；{note}"
        return result, message
