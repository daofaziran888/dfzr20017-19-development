"""数字化办理：持久化的交付回执、半成品产物和可重放的答复台账。

设计要点：
- 办理标识（job key）是跨刷新、跨重启的稳定入口；同一个办理标识只对应一份底本。
- 转换成功前分别核对底本身份、目标格式、分辨率，任一项不通过都不签发回执。
- 半成品（status=半成品）永远不会被算作已交付产物。
- 交付回执写入独立模块，与数字档案办理状态解耦；撤回底本只停新交付，旧回执不删。
- 答复台账按（办理标识 + 请求标识）保存原样答复，响应丢失后重试拿到同一条结果。
- 相同（底本身份 + 目标格式 + 分辨率）指纹只签发一份回执，重复续做不会多发布一份。
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any

from app.store import store

JOB_MODULE = "digital_archive"
ARTIFACT_MODULE = "digitization_artifacts"
RECEIPT_MODULE = "delivery_receipts"
ANSWER_MODULE = "digitization_answers"

TARGET_FORMATS = ["PDF/A", "TIFF", "JPEG2000", "PNG", "JPEG", "WAV", "MP4", "XML"]
_FORMAT_ALIASES = {
    "pdf/a": "PDF/A",
    "pdfa": "PDF/A",
    "pdf": "PDF",
    "tif": "TIFF",
    "tiff": "TIFF",
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "jp2": "JPEG2000",
    "jpeg2000": "JPEG2000",
    "png": "PNG",
    "wav": "WAV",
    "mp4": "MP4",
    "xml": "XML",
}

_RESOLUTION = re.compile(r"(\d+(?:\.\d+)?)\s*(dpi|ppi)", re.IGNORECASE)

WITHDRAWN = "已撤回"
AVAILABLE = "可用"

# 办理状态
STATE_NOT_STARTED = "未开始"
STATE_PROCESSING = "处理中"
STATE_REVIEW = "待复核"
STATE_DELIVERED = "已交付"
STATE_STOPPED = "已停止"

ARTIFACT_HALF = "半成品"
ARTIFACT_DELIVERED = "已交付"
ARTIFACT_REVIEW = "待复核"
ARTIFACT_VOID = "已作废"

RECEIPT_DELIVERED = "已交付"
APPROVAL_APPROVED = "已批准"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def job_key_of(entry: dict[str, Any]) -> str:
    """办理标识：优先用登记的办理标识，其次用稳定的 DIGI-{id}。"""
    key = str(entry.get("办理标识") or "").strip()
    if not key:
        key = f"DIGI-{int(entry.get('id', 0)):04d}"
        entry["办理标识"] = key
    return key


def find_job(job_key: str | int | None) -> dict[str, Any] | None:
    """按办理标识（或数字档案记录 id）找回办理记录。"""
    if job_key is None:
        return None
    key = str(job_key).strip()
    if not key:
        return None
    for row in store.rows(JOB_MODULE):
        if str(row.get("办理标识") or "").strip() == key:
            return row
    if key.isdigit():
        return store.find(JOB_MODULE, int(key))
    return None


def _ensure_job_key(entry: dict[str, Any]) -> str:
    key = job_key_of(entry)
    taken = {
        str(row.get("办理标识") or "").strip()
        for row in store.rows(JOB_MODULE)
        if row is not entry
    }
    if key in taken:
        base = key
        suffix = 2
        while f"{base}-{suffix}" in taken:
            suffix += 1
        key = f"{base}-{suffix}"
        entry["办理标识"] = key
    return key


# ---- 底本身份 -------------------------------------------------------------

def is_document_available(doc: dict[str, Any]) -> bool:
    return doc.get("status") == "已确认" and doc.get("底本状态") != WITHDRAWN


def document_entry(title: str) -> dict[str, Any] | None:
    title = str(title or "").strip()
    if not title:
        return None
    for doc in store.rows("documentation"):
        if str(doc.get("文献标题") or "").strip() == title and is_document_available(doc):
            return doc
    return None


def document_identity(doc: dict[str, Any]) -> str:
    """底本身份 = 文献标题 + 索引编号 + 生效版本；版本不同即视为不同底本。"""
    title = str(doc.get("文献标题") or "").strip()
    index = str(doc.get("索引编号") or "").strip()
    version = str(doc.get("生效版本") or "未标注").strip()
    return f"{title}#{index}@{version}"


def identity_for_title(title: str) -> str | None:
    doc = document_entry(title)
    return document_identity(doc) if doc else None


# ---- 格式/分辨率核对 ------------------------------------------------------

def normalize_target_format(value: Any) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    return _FORMAT_ALIASES.get(raw.casefold())


def normalize_resolution(value: Any) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    matched = _RESOLUTION.search(raw)
    if not matched:
        return None
    number = float(matched.group(1))
    if number <= 0:
        return None
    rendered = int(number) if number.is_integer() else number
    unit = "ppi" if matched.group(2).casefold() == "ppi" else "dpi"
    return f"{rendered}{unit}"


def _identity_check(entry: dict[str, Any], declared: str | None) -> tuple[bool, str, str | None]:
    title = str(entry.get("源文件") or "").strip()
    if not title:
        return False, "缺少源文件，无法核对底本身份", None
    doc = document_entry(title)
    if doc is None:
        return False, f"底本「{title}」未在已确认文献档案中，无法核对底本身份", None
    resolved = document_identity(doc)
    if declared:
        if declared != resolved:
            return False, f"底本身份不一致：声明「{declared}」，档案为「{resolved}」", None
        return True, "底本身份与文献档案一致", resolved
    stored = str(entry.get("底本身份") or "").strip()
    if stored and stored != resolved:
        return False, f"底本身份已变化：原「{stored}」，现「{resolved}」", None
    return True, "底本身份与文献档案一致", resolved


def _format_check(value: Any) -> tuple[bool, str, str | None]:
    canonical = normalize_target_format(value)
    if canonical is None:
        return False, f"目标格式「{value or ''}」不在可交付格式中（{'、'.join(TARGET_FORMATS)}）", None
    return True, f"目标格式为 {canonical}", canonical


def _resolution_check(value: Any) -> tuple[bool, str, str | None]:
    canonical = normalize_resolution(value)
    if canonical is None:
        return False, f"分辨率「{value or ''}」无法识别（需包含 dpi/ppi 数值）", None
    return True, f"分辨率为 {canonical}", canonical


def _fingerprint(job_key: str, identity: str, target_format: str, resolution: str) -> str:
    payload = "|".join((job_key, identity, target_format.casefold(), resolution.casefold()))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ---- 产物/回执存储 --------------------------------------------------------

def _artifacts(job_key: str) -> list[dict[str, Any]]:
    return [row for row in store.rows(ARTIFACT_MODULE)
            if row.get("办理标识") == job_key]


def _receipts(job_key: str) -> list[dict[str, Any]]:
    return [row for row in store.rows(RECEIPT_MODULE)
            if row.get("办理标识") == job_key]


def _find_receipt(fingerprint: str) -> dict[str, Any] | None:
    return next((row for row in store.rows(RECEIPT_MODULE)
                 if row.get("指纹") == fingerprint and row.get("状态") == RECEIPT_DELIVERED), None)


def _find_artifact(job_key: str, fingerprint: str, statuses: tuple[str, ...]) -> dict[str, Any] | None:
    return next((row for row in _artifacts(job_key)
                 if row.get("指纹") == fingerprint and row.get("状态") in statuses), None)


def _answer_for(job_key: str, request_id: str, action: str | None = None) -> dict[str, Any] | None:
    matches = [
        row for row in store.rows(ANSWER_MODULE)
        if row.get("办理标识") == job_key and row.get("请求标识") == request_id
        and (action is None or row.get("动作") == action)
    ]
    return matches[-1] if matches else None


def _remember(job_key: str, request_id: str | None, action: str, fingerprint: str,
              answer: dict[str, Any]) -> None:
    if not request_id:
        return
    rows = store.rows(ANSWER_MODULE)
    rows.append({
        "id": _next_id(rows),
        "办理标识": job_key,
        "请求标识": request_id,
        "动作": action,
        "请求指纹": fingerprint,
        "答复": answer,
        "创建时间": _now(),
    })


def answer_lookup(job_key: str, request_id: str) -> dict[str, Any] | None:
    """按原请求标识查回已答复结果（服务重启后依然可查）。"""
    entry = find_job(job_key)
    if entry is None:
        return None
    record = _answer_for(job_key_of(entry), request_id)
    if record is None:
        return None
    answer = dict(record["答复"])
    answer["replayed"] = True
    return answer


# ---- 对外状态视图 ---------------------------------------------------------

def _job_view(entry: dict[str, Any], replayed: bool = False) -> dict[str, Any]:
    job_key = job_key_of(entry)
    artifacts = sorted(_artifacts(job_key), key=lambda row: int(row.get("id", 0)))
    receipts = sorted(_receipts(job_key), key=lambda row: int(row.get("id", 0)))
    delivered_artifacts = [a for a in artifacts if a.get("状态") == ARTIFACT_DELIVERED]
    review_artifacts = [a for a in artifacts if a.get("状态") in (ARTIFACT_HALF, ARTIFACT_REVIEW)]
    return {
        "办理标识": job_key,
        "entry_id": entry.get("id"),
        "源文件": entry.get("源文件"),
        "底本身份": entry.get("底本身份") or "",
        "底本状态": entry.get("底本状态") or AVAILABLE,
        "交付状态": entry.get("交付状态") or STATE_NOT_STARTED,
        "目标格式": entry.get("格式转换"),
        "分辨率": entry.get("分辨率"),
        "已交付产物": [a.get("产物编号") for a in delivered_artifacts],
        "待复核产物": [a.get("产物编号") for a in review_artifacts],
        "交付回执号": entry.get("交付回执号") or "",
        "artifacts": artifacts,
        "receipts": receipts,
        "replayed": replayed,
    }


def job_view(job_key: str | int) -> dict[str, Any] | None:
    entry = find_job(job_key)
    return _job_view(entry) if entry else None


def _response(entry: dict[str, Any], *, ok: bool, message: str, action: str,
              checks: dict[str, Any], artifact: dict[str, Any] | None,
              receipt: dict[str, Any] | None, replayed: bool = False) -> dict[str, Any]:
    view = _job_view(entry, replayed=replayed)
    return {
        **view,
        "ok": ok,
        "message": message,
        "动作": action,
        "交付": receipt is not None and receipt.get("状态") == RECEIPT_DELIVERED,
        "checks": checks,
        "artifact": artifact,
        "receipt": receipt,
        "replayed": replayed,
    }


def _failed_checks(checks: dict[str, Any]) -> list[str]:
    return [key for key, value in checks.items() if not value["ok"]]


# ---- 办理动作 -------------------------------------------------------------

def _checks(entry: dict[str, Any], raw_format: Any, raw_resolution: Any,
            declared_identity: str | None) -> tuple[dict[str, Any], str | None, str | None, str | None]:
    declared = str(declared_identity or entry.get("底本身份") or "").strip() or None
    identity_ok, identity_msg, identity = _identity_check(entry, declared)
    format_ok, format_msg, target = _format_check(raw_format)
    resolution_ok, resolution_msg, clean = _resolution_check(raw_resolution)
    return (
        {
            "底本身份": {"ok": identity_ok, "detail": identity_msg, "value": identity},
            "目标格式": {"ok": format_ok, "detail": format_msg, "value": target},
            "分辨率": {"ok": resolution_ok, "detail": resolution_msg, "value": clean},
        },
        identity,
        target,
        clean,
    )


def _new_artifact(key: str, identity: str | None, target: str | None, resolution: str | None,
                  checks: dict[str, Any], fingerprint: str, request_id: str | None,
                  status: str) -> dict[str, Any]:
    artifacts = store.rows(ARTIFACT_MODULE)
    version = max((int(a.get("版本号", 0)) for a in _artifacts(key)), default=0) + 1
    artifact = {
        "id": _next_id(artifacts),
        "办理标识": key,
        "产物编号": f"{key}-v{version}",
        "版本号": version,
        "版本": f"v{version}",
        "底本身份": identity or "",
        "目标格式": target or "",
        "分辨率": resolution or "",
        "状态": status,
        "校验": checks,
        "指纹": fingerprint,
        "请求标识": request_id or "",
        "回执号": "",
        "创建时间": _now(),
        "更新时间": _now(),
    }
    artifacts.append(artifact)
    return artifact


def _sync_job_state(entry: dict[str, Any], key: str) -> None:
    delivered = [a.get("产物编号") for a in _artifacts(key)
                 if a.get("状态") == ARTIFACT_DELIVERED]
    review = [a.get("产物编号") for a in _artifacts(key)
              if a.get("状态") in (ARTIFACT_HALF, ARTIFACT_REVIEW)]
    entry["已交付产物"] = "、".join(delivered)
    entry["待复核产物"] = "、".join(review)


def prepare(job_key: str | int, request_id: str | None = None,
            target_format: Any = None, resolution: Any = None,
            declared_identity: str | None = None) -> dict[str, Any]:
    """开始/继续办理：只生成半成品，绝不签发回执。"""
    with store.edit(ANSWER_MODULE):
        entry = find_job(job_key)
        if entry is None:
            return {"ok": False, "message": f"办理标识 {job_key} 不存在或已归档",
                    "交付": False, "replayed": False, "receipt": None, "artifact": None}
        key = _ensure_job_key(entry)
        if request_id:
            previous = _answer_for(key, request_id, "续做")
            if previous:
                answer = dict(previous["答复"])
                answer["replayed"] = True
                return answer

        raw_format = target_format if target_format not in (None, "") else entry.get("格式转换")
        raw_resolution = resolution if resolution not in (None, "") else entry.get("分辨率")
        checks, identity, target, clean_resolution = _checks(
            entry, raw_format, raw_resolution, declared_identity)
        fingerprint = _fingerprint(key, identity or str(entry.get("底本身份") or ""),
                                   target or str(raw_format or ""),
                                   clean_resolution or str(raw_resolution or ""))

        if entry.get("底本状态") == WITHDRAWN:
            answer = _response(
                entry, ok=False, action="续做",
                message="底本已撤回，停办新的数字化交付；原有回执仍可查",
                checks=checks, artifact=None, receipt=None,
            )
            _remember(key, request_id, "续做", fingerprint, answer)
            return answer

        existing_receipt = _find_receipt(fingerprint)
        if existing_receipt:
            artifact = _find_artifact(key, fingerprint, (ARTIFACT_DELIVERED,))
            answer = _response(
                entry, ok=True, action="续做",
                message=f"已存在相同参数的交付回执 {existing_receipt['回执号']}，不重复办理",
                checks=checks, artifact=artifact, receipt=existing_receipt, replayed=True,
            )
            _remember(key, request_id, "续做", fingerprint, answer)
            return answer

        failed = _failed_checks(checks)
        artifact = _find_artifact(key, fingerprint, (ARTIFACT_HALF, ARTIFACT_REVIEW))
        if failed:
            if artifact is None:
                artifact = _new_artifact(key, identity, target, clean_resolution,
                                         checks, fingerprint, request_id, ARTIFACT_REVIEW)
            else:
                artifact["状态"] = ARTIFACT_REVIEW
                artifact["校验"] = checks
                artifact["请求标识"] = request_id or artifact.get("请求标识", "")
                artifact["更新时间"] = _now()
            entry["交付状态"] = STATE_REVIEW
            _sync_job_state(entry, key)
            answer = _response(
                entry, ok=False, action="续做",
                message="核对未通过：" + "；".join(checks[k]["detail"] for k in failed)
                        + "。产物保留为待复核，不能作为已交付结果",
                checks=checks, artifact=artifact, receipt=None,
            )
            _remember(key, request_id, "续做", fingerprint, answer)
            return answer

        if artifact is None:
            artifact = _new_artifact(key, identity, target, clean_resolution,
                                     checks, fingerprint, request_id, ARTIFACT_HALF)
        entry["交付状态"] = STATE_PROCESSING
        _sync_job_state(entry, key)

        answer = _response(
            entry, ok=True, action="续做",
            message=f"已生成半成品 {artifact['产物编号']}，尚未交付，不能作为交付结果",
            checks=checks, artifact=artifact, receipt=None,
        )
        _remember(key, request_id, "续做", fingerprint, answer)
        return answer


def deliver(job_key: str | int, request_id: str | None = None,
            target_format: Any = None, resolution: Any = None,
            declared_identity: str | None = None,
            identity: str | None = None) -> dict[str, Any]:
    """执行转换交付：逐项核对后签发回执；核对失败只留下可复核的半成品。"""
    claimed_identity = declared_identity or identity
    with store.edit(ANSWER_MODULE):
        entry = find_job(job_key)
        if entry is None:
            return {"ok": False, "message": f"办理标识 {job_key} 不存在或已归档",
                    "交付": False, "replayed": False, "receipt": None, "artifact": None}
        key = _ensure_job_key(entry)
        if request_id:
            previous = _answer_for(key, request_id, "交付")
            if previous:
                answer = dict(previous["答复"])
                answer["replayed"] = True
                return answer

        raw_format = target_format if target_format not in (None, "") else entry.get("格式转换")
        raw_resolution = resolution if resolution not in (None, "") else entry.get("分辨率")
        checks, identity_value, target, clean_resolution = _checks(
            entry, raw_format, raw_resolution, claimed_identity)
        fingerprint = _fingerprint(key, identity_value or str(entry.get("底本身份") or ""),
                                   target or str(raw_format or ""),
                                   clean_resolution or str(raw_resolution or ""))

        # 同一底本、同一格式、同一分辨率只对应一份回执；响应丢失后重试拿到同一份。
        existing_receipt = _find_receipt(fingerprint)
        if existing_receipt:
            artifact = _find_artifact(key, fingerprint, (ARTIFACT_DELIVERED,))
            answer = _response(
                entry, ok=True, action="交付",
                message=f"相同参数已交付，回执 {existing_receipt['回执号']} 已答复，不重复发布",
                checks=checks, artifact=artifact, receipt=existing_receipt, replayed=True,
            )
            _remember(key, request_id, "交付", fingerprint, answer)
            return answer

        if entry.get("底本状态") == WITHDRAWN:
            answer = _response(
                entry, ok=False, action="交付",
                message="底本已撤回，停办新的数字化交付；原有回执仍可查",
                checks=checks, artifact=None, receipt=None,
            )
            _remember(key, request_id, "交付", fingerprint, answer)
            return answer

        failed = _failed_checks(checks)
        artifact = _find_artifact(key, fingerprint, (ARTIFACT_HALF, ARTIFACT_REVIEW))
        if failed:
            if artifact is None:
                artifact = _new_artifact(key, identity_value, target, clean_resolution,
                                         checks, fingerprint, request_id, ARTIFACT_REVIEW)
            else:
                artifact["状态"] = ARTIFACT_REVIEW
                artifact["校验"] = checks
                artifact["请求标识"] = request_id or artifact.get("请求标识", "")
                artifact["更新时间"] = _now()

            entry["交付状态"] = STATE_REVIEW
            _sync_job_state(entry, key)
            answer = _response(
                entry, ok=False, action="交付",
                message="核对未通过：" + "；".join(checks[k]["detail"] for k in failed)
                        + "。产物保留为半成品/待复核，不能作为已交付结果",
                checks=checks, artifact=artifact, receipt=None,
            )
            _remember(key, request_id, "交付", fingerprint, answer)
            return answer

        # 三项核对全部通过，才允许把半成品升级为已交付并签发回执。
        receipts = store.rows(RECEIPT_MODULE)
        if artifact is None:
            artifact = _new_artifact(key, identity_value, target, clean_resolution,
                                     checks, fingerprint, request_id, ARTIFACT_DELIVERED)
        else:
            artifact["状态"] = ARTIFACT_DELIVERED
            artifact["底本身份"] = identity_value or ""
            artifact["目标格式"] = target or ""
            artifact["分辨率"] = clean_resolution or ""
            artifact["校验"] = checks
            artifact["请求标识"] = request_id or artifact.get("请求标识", "")
            artifact["更新时间"] = _now()

        receipt_id = _next_id(receipts)
        receipt = {
            "id": receipt_id,
            "回执号": f"RCPT-{receipt_id:05d}",
            "办理标识": key,
            "源文件": entry.get("源文件"),
            "底本身份": identity_value,
            "目标格式": target,
            "分辨率": clean_resolution,
            "版本": artifact.get("版本"),
            "产物编号": artifact.get("产物编号"),
            "状态": RECEIPT_DELIVERED,
            "审批": APPROVAL_APPROVED,
            "校验": checks,
            "指纹": fingerprint,
            "请求标识": request_id or "",
            "签发时间": _now(),
        }
        receipts.append(receipt)
        artifact["回执号"] = receipt["回执号"]

        entry["底本身份"] = identity_value
        entry["格式转换"] = target
        entry["分辨率"] = clean_resolution
        entry["交付状态"] = STATE_DELIVERED
        entry["交付回执号"] = receipt["回执号"]
        entry["status"] = "已确认"
        entry["pending"] = False
        _sync_job_state(entry, key)

        answer = _response(
            entry, ok=True, action="交付",
            message=f"底本身份、目标格式、分辨率核对通过，已签发交付回执 {receipt['回执号']}",
            checks=checks, artifact=artifact, receipt=receipt,
        )
        _remember(key, request_id, "交付", fingerprint, answer)
        return answer


def withdraw(job_key: str | int, request_id: str | None = None,
             remark: str | None = None) -> dict[str, Any]:
    """撤回底本：停办新交付，把处理中的产物转为待复核，旧回执原样保留。"""
    with store.edit(JOB_MODULE):
        entry = find_job(job_key)
        if entry is None:
            return {"ok": False, "message": f"办理标识 {job_key} 不存在或已归档"}
        key = _ensure_job_key(entry)

        entry["底本状态"] = WITHDRAWN
        entry["交付状态"] = STATE_STOPPED
        if entry.get("status") != "已撤回":
            entry["status"] = "已撤回"
            entry["pending"] = False
            entry["abnormal"] = True

        artifact_rows = store.rows(ARTIFACT_MODULE)
        for artifact in _artifacts(key):
            if artifact.get("状态") in (ARTIFACT_HALF, ARTIFACT_REVIEW):
                artifact["状态"] = ARTIFACT_REVIEW
                artifact["更新时间"] = _now()
                artifact["复核结论"] = "底本撤回，等待复核"
        entry["待复核产物"] = "、".join(
            a.get("产物编号") for a in _artifacts(key)
            if a.get("状态") in (ARTIFACT_HALF, ARTIFACT_REVIEW)
        )
        entry["已交付产物"] = "、".join(
            a.get("产物编号") for a in _artifacts(key)
            if a.get("状态") == ARTIFACT_DELIVERED
        )

        # 暂时撤回底本：文献档案暂停作为可用底本，但记录本身保留。
        for doc in store.rows("documentation"):
            if str(doc.get("文献标题") or "").strip() == str(entry.get("源文件") or "").strip():
                if doc.get("status") == "已确认":
                    doc["底本状态"] = WITHDRAWN
                    note = f"[底本撤回待复核：{remark}]" if remark else "[底本撤回待复核]"
                    doc["备注说明"] = (str(doc.get("备注说明") or "") + note).strip()

        receipts = sorted(_receipts(key), key=lambda row: int(row.get("id", 0)))
        answer = {
            **dict(_job_view(entry)),
            "ok": True,
            "message": "底本已撤回，停办新的数字化交付；处理中产物转为待复核，原有回执仍可查",
            "动作": "撤回底本",
            "交付": False,
            "checks": {},
            "artifact": None,
            "receipt": receipts[-1] if receipts else None,
            "artifacts": sorted(_artifacts(key), key=lambda row: int(row.get("id", 0))),
            "receipts": receipts,
            "replayed": False,
        }
        _remember(key, request_id, "撤回底本", "", answer)
        return answer


def restore(job_key: str | int, request_id: str | None = None) -> dict[str, Any]:
    """复核后恢复底本，可重新办理；已签发回执继续保留。"""
    with store.edit(JOB_MODULE):
        entry = find_job(job_key)
        if entry is None:
            return {"ok": False, "message": f"办理标识 {job_key} 不存在或已归档"}
        key = _ensure_job_key(entry)
        entry["底本状态"] = AVAILABLE
        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False
        receipts = sorted(_receipts(key), key=lambda row: int(row.get("id", 0)))
        entry["交付状态"] = STATE_DELIVERED if receipts else STATE_REVIEW
        for doc in store.rows("documentation"):
            if str(doc.get("文献标题") or "").strip() == str(entry.get("源文件") or "").strip():
                doc["底本状态"] = AVAILABLE
        answer = {
            **dict(_job_view(entry)),
            "ok": True,
            "message": "底本已恢复，可继续办理",
            "动作": "恢复底本",
            "交付": bool(receipts),
            "checks": {},
            "artifact": None,
            "receipt": receipts[-1] if receipts else None,
            "artifacts": sorted(_artifacts(key), key=lambda row: int(row.get("id", 0))),
            "receipts": receipts,
            "replayed": False,
        }
        _remember(key, request_id, "恢复底本", "", answer)
        return answer


# ---- 文献档案消费回执 -----------------------------------------------------

def approved_receipt_for_identity(identity: str) -> dict[str, Any] | None:
    """只挑已交付且已批准、底本身份完全一致的最后一个回执。"""
    matches = [
        row for row in store.rows(RECEIPT_MODULE)
        if row.get("底本身份") == identity
        and row.get("状态") == RECEIPT_DELIVERED
        and row.get("审批") == APPROVAL_APPROVED
    ]
    return max(matches, key=lambda row: int(row.get("id", 0))) if matches else None


def apply_receipt_to_document(doc: dict[str, Any]) -> dict[str, Any] | None:
    """文献档案编目时消费回执：验证通过的同一版本才可作为可用副本。"""
    identity = document_identity(doc)
    receipt = approved_receipt_for_identity(identity)
    if receipt is None:
        return None
    doc["可用副本来源"] = "数字化交付回执"
    doc["可用副本产物"] = receipt.get("产物编号")
    doc["可用副本版本"] = receipt.get("版本")
    doc["可用副本回执号"] = receipt.get("回执号")
    return receipt
