"""数字档案领域服务：登记底本并按办理标识续做数字化交付，签发持久化回执。"""
from __future__ import annotations

from typing import Any

from app.services import digitization
from app.services.base import BaseModuleService
from app.business import get_document_titles
from app.store import store


class DigitalArchiveService(BaseModuleService):
    MODULE = "digital_archive"
    ENTITY = "数字化"
    OPERATION_TERM = "提交归档"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "源文件", "格式转换", "分辨率", "交付状态", "办理标识",
        "已交付产物", "待复核产物", "交付回执号", "归档日期",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["源文件", "格式转换", "分辨率"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交归档": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        source = str(values.get("源文件") or "").strip()
        if source and source not in get_document_titles():
            values["备注说明"] = (values.get("备注说明", "") +
                                   f"[提醒：源文件「{source}」未在已确认文献档案中找到]").strip()
        values.setdefault("交付状态", digitization.STATE_NOT_STARTED)
        entry, missing = super()._create_entry(values)
        if entry is not None:
            entry["办理标识"] = digitization._ensure_job_key(entry)
            entry["交付状态"] = digitization.STATE_NOT_STARTED
            entry["已交付产物"] = ""
            entry["待复核产物"] = ""
            entry["交付回执号"] = ""
            doc = digitization.document_entry(source)
            entry["底本身份"] = digitization.document_identity(doc) if doc else ""
            entry["底本状态"] = digitization.AVAILABLE
        return entry, missing

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action == "续做交付":
            job_key = digitization.job_key_of(entry)
            result = digitization.prepare(job_key)
            return entry, str(result.get("message") or "")

        if action == "提交归档":
            job_key = digitization.job_key_of(entry)
            result = digitization.deliver(job_key)
            return entry, str(result.get("message") or "")

        if action == "撤回底本":
            job_key = digitization.job_key_of(entry)
            digitization.withdraw(job_key)
            return entry, "底本已撤回，停办新的数字化交付；处理中产物转为待复核"

        if action == "恢复底本":
            job_key = digitization.job_key_of(entry)
            result = digitization.restore(job_key)
            return entry, str(result.get("message") or "")

        if action in ("提交确认", "撤回记录"):
            # 仅状态流转，不签发任何交付凭据；底本撤回用独立的「撤回底本」。
            return super()._run_action(entry_id, action)

        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
