"""数字化交付回执测试：持久化续做、核对、幂等和文献档案消费。"""
from __future__ import annotations

import os
import tempfile

import pytest


@pytest.fixture(autouse=True)
def reset_store():
    from app.store import store

    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
    tmp.close()
    os.environ["WORKBENCH_DB"] = tmp.name
    store.path = type(store.path)(tmp.name)
    store.__init__()
    yield
    if os.path.exists(tmp.name):
        os.unlink(tmp.name)


def _confirmed_document(title="苏绣技法大全", index="DOCU-0001", version="v1"):
    from app.services.documentation import DocumentationService

    svc = DocumentationService()
    entry, _ = svc.create_entry({
        "文献标题": title, "文献类型": "专著",
        "索引编号": index, "入库日期": "2026-01-01", "生效版本": version,
    })
    svc.run_action(entry["id"], "编目入库")
    return entry


def _job(title="苏绣技法大全", fmt="PDF/A", resolution="600dpi"):
    from app.services.digital_archive import DigitalArchiveService

    svc = DigitalArchiveService()
    entry, missing = svc.create_entry({
        "源文件": title, "格式转换": fmt, "分辨率": resolution,
        "归档日期": "2026-05-01",
    })
    assert entry is not None, missing
    return entry


def _prepare(key, request_id=None, **kwargs):
    from app.services import digitization
    return digitization.prepare(key, request_id, **kwargs)


def _deliver(key, request_id=None, **kwargs):
    from app.services import digitization
    return digitization.deliver(key, request_id, **kwargs)


def test_job_key_and_identity_created():
    _confirmed_document()
    job = _job()
    assert job["办理标识"] == f"DIGI-{job['id']:04d}"
    assert job["底本身份"].startswith("苏绣技法大全#DOCU-0001@")
    assert job["交付状态"] == "未开始"


def test_prepare_only_half_finished_not_delivered():
    _confirmed_document()
    job = _job()
    key = job["办理标识"]

    result = _prepare(key)
    assert result["ok"] is True
    assert result["交付"] is False
    assert result["receipt"] is None
    assert result["artifact"]["状态"] == "半成品"
    assert result["交付状态"] == "处理中"
    assert result["待复核产物"] == [result["artifact"]["产物编号"]]
    assert result["已交付产物"] == []


def test_deliver_requires_all_three_checks():
    _confirmed_document()
    job = _job()
    key = job["办理标识"]

    # 格式无法识别 → 不签发回执
    result = _deliver(key, target_format="DOCX")
    assert result["ok"] is False
    assert result["receipt"] is None
    assert result["checks"]["目标格式"]["ok"] is False
    assert result["checks"]["底本身份"]["ok"] is True
    assert result["artifact"]["状态"] == "待复核"
    assert result["交付"] is False

    # 分辨率非法 → 不签发回执
    result = _deliver(key, resolution="高清")
    assert result["ok"] is False
    assert result["receipt"] is None
    assert result["checks"]["分辨率"]["ok"] is False

    # 底本身份声明错误 → 不签发回执
    result = _deliver(key, identity="苏绣技法大全#DOCU-9999@v9")
    assert result["ok"] is False
    assert result["receipt"] is None
    assert result["checks"]["底本身份"]["ok"] is False


def test_deliver_success_issues_receipt_and_persists():
    _confirmed_document()
    job = _job()
    key = job["办理标识"]

    result = _deliver(key)
    assert result["ok"] is True
    assert result["交付"] is True
    assert result["receipt"]["回执号"].startswith("RCPT-")
    assert result["交付状态"] == "已交付"
    assert result["交付回执号"] == result["receipt"]["回执号"]
    assert result["已交付产物"] == [result["artifact"]["产物编号"]]
    assert result["待复核产物"] == []
    assert all(check["ok"] for check in result["checks"].values())

    # 落库后不依赖内存对象
    from app.services import digitization
    view = digitization.job_view(key)
    assert view["交付状态"] == "已交付"
    assert view["交付回执号"] == result["receipt"]["回执号"]
    receipts = digitization._receipts(key)
    assert len(receipts) == 1


def test_repeat_deliver_does_not_publish_duplicate_receipt():
    _confirmed_document()
    job = _job()
    key = job["办理标识"]

    first = _deliver(key)
    second = _deliver(key)
    third = _deliver(key, request_id="req-3")

    assert second["ok"] is True
    assert second["replayed"] is True
    assert second["receipt"]["回执号"] == first["receipt"]["回执号"]
    assert third["receipt"]["回执号"] == first["receipt"]["回执号"]

    from app.services import digitization
    assert len(digitization._receipts(key)) == 1
    assert len(digitization._artifacts(key)) == 1


def test_answer_replay_by_request_id_after_reload():
    from app.services import digitization

    _confirmed_document()
    job = _job()
    key = job["办理标识"]

    first = _deliver(key, request_id="req-100")
    # 模拟响应丢失后重试：同一请求标识直接拿回原答复
    replay = _deliver(key, request_id="req-100")
    assert replay["replayed"] is True
    assert replay["receipt"]["回执号"] == first["receipt"]["回执号"]
    assert replay["message"] == first["message"]

    stored = digitization.answer_lookup(key, "req-100")
    assert stored is not None
    assert stored["replayed"] is True
    assert stored["receipt"]["回执号"] == first["receipt"]["回执号"]

    # 不同请求标识但相同参数，不重复发布
    other = _deliver(key, request_id="req-101")
    assert other["replayed"] is True
    assert other["receipt"]["回执号"] == first["receipt"]["回执号"]


def test_survives_process_restart(tmp_path):
    """重建 Store 指向同一个数据库，模拟服务重启后按办理标识查回。"""
    import app.store as store_module
    from app.services import digitization

    db = tmp_path / "restart.sqlite3"
    os.environ["WORKBENCH_DB"] = str(db)
    store_module.store.path = type(store_module.store.path)(str(db))
    store_module.store.__init__()

    _confirmed_document()
    job = _job()
    key = job["办理标识"]
    result = _deliver(key, request_id="restart-req")
    receipt_no = result["receipt"]["回执号"]

    # 重新打开数据库（uvicorn 重启后的等价情形）
    store_module.store.path = type(store_module.store.path)(str(db))
    store_module.store.__init__()

    view = digitization.job_view(key)
    assert view["交付状态"] == "已交付"
    assert view["交付回执号"] == receipt_no
    replay = digitization.answer_lookup(key, "restart-req")
    assert replay["receipt"]["回执号"] == receipt_no


def test_withdraw_stops_new_delivery_but_keeps_history():
    from app.services import digitization

    _confirmed_document()
    job = _job()
    key = job["办理标识"]

    first = _deliver(key)
    assert first["交付"] is True
    old_receipt = first["receipt"]["回执号"]

    # 先做一次半成品
    pending = _prepare(key, target_format="TIFF", resolution="400dpi")
    pending_id = pending["artifact"]["产物编号"]

    withdrawn = digitization.withdraw(key, remark="等候复核")
    assert withdrawn["ok"] is True
    assert withdrawn["交付状态"] == "已停止"
    assert old_receipt in [r["回执号"] for r in withdrawn["receipts"]]
    assert pending_id in withdrawn["待复核产物"]
    artifact = next(a for a in withdrawn["artifacts"] if a["产物编号"] == pending_id)
    assert artifact["状态"] == "待复核"

    # 撤回后停止新交付
    blocked = _deliver(key, target_format="TIFF", resolution="400dpi")
    assert blocked["ok"] is False
    assert blocked["receipt"] is None
    assert "已撤回" in blocked["message"]

    # 文献档案底本暂停可用
    doc = digitization.document_entry("苏绣技法大全")
    assert doc is None

    # 原有回执仍可查
    assert digitization.job_view(key)["receipts"][0]["回执号"] == old_receipt


def test_documentation_consumes_only_approved_matching_receipt():
    from app.services import digitization
    from app.services.documentation import DocumentationService

    _confirmed_document(title="古绣品图谱", index="DOCU-0002", version="v1")
    job = _job(title="古绣品图谱")
    key = job["办理标识"]

    dsvc = DocumentationService()
    doc = next(d for d in dsvc.list_entries()[0] if d["文献标题"] == "古绣品图谱")
    doc_id = doc["id"]

    # 处理中的半成品不能替换原副本
    digitization.prepare(key)
    dsvc.run_action(doc_id, "编目入库")
    refreshed = dsvc.get_entry(doc_id)
    assert refreshed.get("可用副本产物") in (None, "")

    # 未批准交付的回执也不采用（构造一个非批准回执测试挑选逻辑）
    assert digitization.approved_receipt_for_identity(digitization.document_identity(refreshed)) is None

    # 正式交付后，编目消费同一版本回执
    delivered = digitization.deliver(key)
    assert delivered["交付"] is True
    result, message = dsvc.run_action(doc_id, "编目入库")
    assert result is not None
    assert result["可用副本产物"] == delivered["artifact"]["产物编号"]
    assert result["可用副本版本"] == delivered["artifact"]["版本"]
    assert result["可用副本回执号"] == delivered["receipt"]["回执号"]
    assert "交付回执" in message


def test_documentation_rejects_receipt_for_other_version():
    from app.services import digitization
    from app.services.documentation import DocumentationService

    _confirmed_document(title="古绣品图谱", index="DOCU-0003", version="v1")
    job = _job(title="古绣品图谱")
    key = job["办理标识"]
    digitization.deliver(key)

    # 新版本文献条目：身份不同，不应复用旧回执
    dsvc = DocumentationService()
    entry, _ = dsvc.create_entry({
        "文献标题": "古绣品图谱", "文献类型": "专著",
        "索引编号": "DOCU-0003", "入库日期": "2026-02-01", "生效版本": "v2",
    })
    result, _ = dsvc.run_action(entry["id"], "编目入库")
    assert result is not None
    assert result.get("可用副本产物") in (None, "")


def test_job_key_cannot_be_reused_for_another_source():
    from app.services.digital_archive import DigitalArchiveService

    _confirmed_document(title="甲文献", index="DOCU-0010")
    _confirmed_document(title="乙文献", index="DOCU-0011")
    svc = DigitalArchiveService()
    first, _ = svc.create_entry({
        "源文件": "甲文献", "格式转换": "PDF/A", "分辨率": "300dpi",
        "办理标识": "SHARED-KEY",
    })
    second, _ = svc.create_entry({
        "源文件": "乙文献", "格式转换": "PDF/A", "分辨率": "300dpi",
        "办理标识": "SHARED-KEY",
    })
    assert first["办理标识"] == "SHARED-KEY"
    assert second["办理标识"] != "SHARED-KEY"


def test_two_workbenches_one_withdraw_while_first_lost_response():
    """两处工作台同时续做：底本被撤回时，已答复的成功结果仍可按原标识查回。"""
    from app.services import digitization

    _confirmed_document()
    job = _job()
    key = job["办理标识"]

    # 第一处工作台交付成功但响应丢失（请求标识 req-lost 已提交）
    first = _deliver(key, request_id="req-lost")
    assert first["交付"] is True
    lost_receipt = first["receipt"]["回执号"]

    # 另一处工作台/档案员在同一办理上撤回底本等候复核
    digitization.withdraw(key, request_id="req-withdraw")

    # 第一处窗口按原请求标识重试：拿到原答复，而不是被撤回吞掉
    replay = digitization.deliver(key, request_id="req-lost")
    assert replay["replayed"] is True
    assert replay["receipt"]["回执号"] == lost_receipt
    assert replay["交付"] is True

    # 撤回后同参数的查询仍能取回旧回执，但新的交付参数被停办
    same_params = digitization.deliver(key, request_id="req-same")
    assert same_params["replayed"] is True
    assert same_params["receipt"]["回执号"] == lost_receipt

    blocked = digitization.deliver(key, request_id="req-new",
                                   target_format="TIFF", resolution="400dpi")
    assert blocked["ok"] is False
    assert blocked["receipt"] is None
    assert "已撤回" in blocked["message"]


def test_two_workbenches_concurrent_deliver_one_receipt():
    """两个工作台并发执行同一交付，只能发布一份回执。"""
    from concurrent.futures import ThreadPoolExecutor

    from app.services import digitization

    _confirmed_document()
    job = _job()
    key = job["办理标识"]

    def attempt(request_id):
        return digitization.deliver(key, request_id=request_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, ["req-a", "req-b"]))

    receipts = digitization._receipts(key)
    assert len(receipts) == 1
    numbers = {r["receipt"]["回执号"] for r in results if r["receipt"]}
    assert numbers == {receipts[0]["回执号"]}
    assert any(r["replayed"] for r in results)


def test_withdraw_then_restore_resumes_without_new_duplicate():
    from app.services import digitization

    _confirmed_document()
    job = _job()
    key = job["办理标识"]

    first = _deliver(key, request_id="before")
    digitization.withdraw(key, request_id="w")
    restored = digitization.restore(key, request_id="r")
    assert restored["ok"] is True

    again = digitization.deliver(key, request_id="after")
    assert again["replayed"] is True
    assert again["receipt"]["回执号"] == first["receipt"]["回执号"]
    assert len(digitization._receipts(key)) == 1
