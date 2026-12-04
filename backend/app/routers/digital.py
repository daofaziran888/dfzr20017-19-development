"""数字化交付接口：按办理标识续做、核对签发回执、撤回底本与答复重放。

所有写操作都以办理标识为入口，进程重启后从同一标识继续；响应丢失时用同样的
request_id 重试即可拿回原答复（replayed=true），不会多发布一份回执。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services import digitization

router = APIRouter(prefix="/api/digital", tags=["数字化交付"])


class DeliveryPayload(BaseModel):
    request_id: str | None = None
    target_format: str | None = None
    resolution: str | None = None
    identity: str | None = None
    remark: str | None = None


def _require_job(job_key: str) -> dict:
    entry = digitization.find_job(job_key)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"办理标识 {job_key} 不存在或已归档")
    return entry


@router.get("/jobs")
def list_jobs() -> dict:
    """所有数字化办理的当前交付状态，供工作台刷新后恢复。"""
    jobs = []
    for entry in digitization.store.rows(digitization.JOB_MODULE):
        view = digitization.job_view(digitization.job_key_of(entry))
        if view:
            jobs.append(view)
    return {"items": jobs, "total": len(jobs)}


@router.get("/jobs/{job_key}")
def get_job(job_key: str) -> dict:
    """按原办理标识查回交付状态；刷新前后读到的是同一份持久记录。"""
    entry = _require_job(job_key)
    return digitization._job_view(entry)


@router.get("/jobs/{job_key}/receipts")
def list_job_receipts(job_key: str) -> dict:
    entry = _require_job(job_key)
    receipts = sorted(
        digitization._receipts(digitization.job_key_of(entry)),
        key=lambda row: int(row.get("id", 0)),
    )
    return {"items": receipts, "total": len(receipts)}


@router.get("/jobs/{job_key}/answers/{request_id}")
def get_answer(job_key: str, request_id: str) -> dict:
    """服务重启或页面刷新后，按原请求标识查回已答复结果。"""
    _require_job(job_key)
    answer = digitization.answer_lookup(job_key, request_id)
    if answer is None:
        raise HTTPException(status_code=404, detail="该请求标识暂无已答复结果")
    return answer


@router.post("/jobs/{job_key}/prepare")
def prepare_job(job_key: str, payload: DeliveryPayload) -> dict:
    """续做：生成半成品并返回核对结果，不签发回执。"""
    _require_job(job_key)
    return digitization.prepare(
        job_key, payload.request_id, payload.target_format,
        payload.resolution, payload.identity,
    )


@router.post("/jobs/{job_key}/deliver")
def deliver_job(job_key: str, payload: DeliveryPayload) -> dict:
    """执行转换交付：底本身份、目标格式、分辨率核对通过才签发回执。"""
    _require_job(job_key)
    return digitization.deliver(
        job_key, payload.request_id, payload.target_format,
        payload.resolution, payload.identity,
    )


@router.post("/jobs/{job_key}/withdraw")
def withdraw_job(job_key: str, payload: DeliveryPayload) -> dict:
    """暂时撤回底本：停办新交付，处理中产物转待复核，旧回执保留。"""
    _require_job(job_key)
    return digitization.withdraw(job_key, payload.request_id, payload.remark)


@router.post("/jobs/{job_key}/restore")
def restore_job(job_key: str, payload: DeliveryPayload) -> dict:
    """复核结束后恢复底本，可继续办理。"""
    _require_job(job_key)
    return digitization.restore(job_key, payload.request_id)


@router.get("/receipts")
def list_receipts() -> dict:
    """全部已签发的数字化交付回执（含撤回底本前签发的）。"""
    rows = sorted(
        digitization.store.rows(digitization.RECEIPT_MODULE),
        key=lambda row: int(row.get("id", 0)),
    )
    return {"items": rows, "total": len(rows)}
