"""API路由集成测试：验证所有HTTP接口正常工作。"""
from __future__ import annotations

import pytest


@pytest.fixture
def client(reset_store):
    """创建测试客户端（在store初始化之后）。"""
    from app.main import app as fastapi_app
    from fastapi.testclient import TestClient
    return TestClient(fastapi_app)


def test_health_check(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True


def test_overview(client):
    response = client.get("/api/overview")
    assert response.status_code == 200
    data = response.json()
    assert "cards" in data
    assert "modules" in data


def test_create_and_list(client):
    response = client.post("/api/heritage_item", json={
        "values": {"项目名称": "苏绣", "所属类别": "传统美术", "申报地区": "江苏省"}
    })
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True

    response = client.get("/api/heritage_item")
    assert response.status_code == 200
    data = response.json()
    assert data["total"] > 0


def test_create_missing_fields(client):
    response = client.post("/api/heritage_item", json={
        "values": {"项目名称": "测试"}
    })
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is False


def test_run_action(client):
    response = client.post("/api/heritage_item", json={
        "values": {"项目名称": "苏绣", "所属类别": "传统美术", "申报地区": "江苏省"}
    })
    eid = response.json()["entry"]["id"]

    response = client.post(f"/api/heritage_item/{eid}/actions", json={"action": "提交确认"})
    assert response.status_code == 200
    assert response.json()["ok"] is True

    response = client.post(f"/api/heritage_item/{eid}/actions", json={"action": "录入项目"})
    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_invalid_module(client):
    response = client.get("/api/nonexistent")
    assert response.status_code == 404


def test_export_csv(client):
    response = client.get("/api/heritage_item/export")
    assert response.status_code == 200
    assert "text/csv" in response.headers.get("content-type", "")


def test_get_entry(client):
    response = client.post("/api/heritage_item", json={
        "values": {"项目名称": "苏绣", "所属类别": "传统美术", "申报地区": "江苏省"}
    })
    eid = response.json()["entry"]["id"]

    response = client.get(f"/api/heritage_item/{eid}")
    assert response.status_code == 200
    assert response.json()["项目名称"] == "苏绣"


# ---- 跨模块API测试 ----

def test_business_heritage_items(client):
    h_resp = client.post("/api/heritage_item", json={
        "values": {"项目名称": "剪纸", "所属类别": "传统美术", "申报地区": "河北省"}
    })
    eid = h_resp.json()["entry"]["id"]
    client.post(f"/api/heritage_item/{eid}/actions", json={"action": "录入项目"})

    response = client.get("/api/business/heritage-items")
    assert response.status_code == 200
    items = response.json()
    assert "剪纸" in items


def test_business_training_quota(client):
    h_resp = client.post("/api/heritage_item", json={
        "values": {"项目名称": "苏绣", "所属类别": "传统美术", "申报地区": "江苏省"}
    })
    eid = h_resp.json()["entry"]["id"]
    client.post(f"/api/heritage_item/{eid}/actions", json={"action": "录入项目"})

    i_resp = client.post("/api/inheritor", json={
        "values": {"姓名": "李秀兰", "代表技艺": "苏绣", "传承谱系": "第四代", "认定级别": "县级"}
    })
    iid = i_resp.json()["entry"]["id"]
    client.post(f"/api/inheritor/{iid}/actions", json={"action": "认定传承人"})

    response = client.get("/api/business/training-quota?master=李秀兰")
    assert response.status_code == 200
    data = response.json()
    assert data["quota"] == 2


def test_business_funding_priority(client):
    h_resp = client.post("/api/heritage_item", json={
        "values": {"项目名称": "皮影戏", "所属类别": "传统戏剧", "申报地区": "陕西省"}
    })
    eid = h_resp.json()["entry"]["id"]
    client.post(f"/api/heritage_item/{eid}/actions", json={"action": "录入项目"})

    e_resp = client.post("/api/endangerment", json={
        "values": {"评估项目": "皮影戏", "濒危等级": "严重濒危", "评估依据": "仅存2人", "评估日期": "2026-01-01"}
    })
    eid2 = e_resp.json()["entry"]["id"]
    client.post(f"/api/endangerment/{eid2}/actions", json={"action": "评定等级"})

    response = client.get("/api/business/funding-priority?project=皮影戏")
    assert response.status_code == 200
    data = response.json()
    assert data["priority"] == "高"
    assert data["recommended_funding"] == 500000


def test_business_aggregate(client):
    response = client.get("/api/business/aggregate/2026")
    assert response.status_code == 200
    data = response.json()
    assert data["report_year"] == "2026"
    assert "module_summary" in data


def test_funding_with_endangerment_flow(client):
    """完整工作流：非遗项目 -> 濒危评估 -> 专项经费"""
    h_resp = client.post("/api/heritage_item", json={
        "values": {"项目名称": "皮影戏", "所属类别": "传统戏剧", "申报地区": "陕西省"}
    })
    eid = h_resp.json()["entry"]["id"]
    client.post(f"/api/heritage_item/{eid}/actions", json={"action": "录入项目"})

    e_resp = client.post("/api/endangerment", json={
        "values": {"评估项目": "皮影戏", "濒危等级": "严重濒危", "评估依据": "仅存2人", "评估日期": "2026-01-01"}
    })
    eeid = e_resp.json()["entry"]["id"]
    client.post(f"/api/endangerment/{eeid}/actions", json={"action": "评定等级"})

    resp = client.post("/api/funding", json={
        "values": {"拨款项目": "皮影戏", "拨付金额": 200000, "用途说明": "抢救性保护", "拨付日期": "2026-02-01"}
    })
    assert resp.json()["ok"] is True
    entry = resp.json()["entry"]
    assert "低于建议" in entry.get("备注说明", "")


def test_heritage_skill_training_flow(client):
    """完整工作流：非遗项目 -> 传承人 -> 技艺实录 -> 授徒"""
    h_resp = client.post("/api/heritage_item", json={
        "values": {"项目名称": "苏绣", "所属类别": "传统美术", "申报地区": "江苏省"}
    })
    hid = h_resp.json()["entry"]["id"]
    client.post(f"/api/heritage_item/{hid}/actions", json={"action": "录入项目"})

    i_resp = client.post("/api/inheritor", json={
        "values": {"姓名": "李秀兰", "代表技艺": "苏绣", "传承谱系": "第四代", "认定级别": "省级"}
    })
    iid = i_resp.json()["entry"]["id"]
    client.post(f"/api/inheritor/{iid}/actions", json={"action": "认定传承人"})

    s_resp = client.post("/api/skill_record", json={
        "values": {"关联项目": "苏绣", "记录日期": "2026-01-15", "记录形式": "视频录像", "存储位置": "/videos/suxiu.mp4"}
    })
    assert s_resp.json()["ok"] is True

    t_resp = client.post("/api/training", json={
        "values": {"师傅姓名": "李秀兰", "徒弟姓名": "学徒A", "传授技艺": "苏绣", "学习周期": "3年"}
    })
    assert t_resp.json()["ok"] is True

# ---- 数字化交付回执 API ----

def _confirmed_doc(client, title="数字化底本", index="DOCU-D1", version="v1"):
    resp = client.post("/api/documentation", json={
        "values": {"文献标题": title, "文献类型": "专著", "索引编号": index,
                   "入库日期": "2026-01-01", "生效版本": version}
    })
    assert resp.json()["ok"] is True
    eid = resp.json()["entry"]["id"]
    client.post(f"/api/documentation/{eid}/actions", json={"action": "编目入库"})
    return eid


def _job(client, title="数字化底本", fmt="PDF/A", resolution="600dpi"):
    resp = client.post("/api/digital_archive", json={
        "values": {"源文件": title, "格式转换": fmt, "分辨率": resolution,
                   "归档日期": "2026-05-01"}
    })
    assert resp.json()["ok"] is True
    return resp.json()["entry"]


def test_digital_archive_registration_has_job_key(client):
    _confirmed_doc(client)
    entry = _job(client)
    assert entry["办理标识"]
    assert entry["交付状态"] == "未开始"
    assert entry["底本身份"].startswith("数字化底本#DOCU-D1@")


def test_digital_prepare_and_deliver(client):
    _confirmed_doc(client)
    entry = _job(client)
    key = entry["办理标识"]

    prepared = client.post(f"/api/digital/jobs/{key}/prepare", json={}).json()
    assert prepared["ok"] is True
    assert prepared["交付"] is False
    assert prepared["artifact"]["状态"] == "半成品"

    delivered = client.post(f"/api/digital/jobs/{key}/deliver", json={}).json()
    assert delivered["ok"] is True
    assert delivered["交付"] is True
    assert delivered["receipt"]["回执号"]

    view = client.get(f"/api/digital/jobs/{key}").json()
    assert view["交付状态"] == "已交付"
    assert view["交付回执号"] == delivered["receipt"]["回执号"]


def test_digital_deliver_check_failures(client):
    _confirmed_doc(client)
    entry = _job(client)
    key = entry["办理标识"]

    bad_format = client.post(f"/api/digital/jobs/{key}/deliver", json={"target_format": "DOCX"}).json()
    assert bad_format["ok"] is False
    assert bad_format["receipt"] is None
    assert bad_format["checks"]["目标格式"]["ok"] is False

    bad_resolution = client.post(f"/api/digital/jobs/{key}/deliver", json={"resolution": "高清"}).json()
    assert bad_resolution["ok"] is False
    assert bad_resolution["checks"]["分辨率"]["ok"] is False

    bad_identity = client.post(f"/api/digital/jobs/{key}/deliver",
                               json={"identity": "数字化底本#DOCU-Z@v9"}).json()
    assert bad_identity["ok"] is False
    assert bad_identity["checks"]["底本身份"]["ok"] is False


def test_digital_idempotent_and_replay(client):
    _confirmed_doc(client)
    entry = _job(client)
    key = entry["办理标识"]

    first = client.post(f"/api/digital/jobs/{key}/deliver", json={"request_id": "r-1"}).json()
    again = client.post(f"/api/digital/jobs/{key}/deliver", json={"request_id": "r-1"}).json()
    other = client.post(f"/api/digital/jobs/{key}/deliver", json={"request_id": "r-2"}).json()
    assert again["replayed"] is True
    assert other["replayed"] is True
    assert {first["receipt"]["回执号"], again["receipt"]["回执号"], other["receipt"]["回执号"]} == {
        first["receipt"]["回执号"]}

    saved = client.get(f"/api/digital/jobs/{key}/answers/r-1")
    assert saved.status_code == 200
    assert saved.json()["receipt"]["回执号"] == first["receipt"]["回执号"]

    receipts = client.get(f"/api/digital/jobs/{key}/receipts").json()
    assert receipts["total"] == 1


def test_digital_withdraw_keeps_history(client):
    _confirmed_doc(client)
    entry = _job(client)
    key = entry["办理标识"]

    client.post(f"/api/digital/jobs/{key}/prepare", json={})
    first = client.post(f"/api/digital/jobs/{key}/deliver", json={}).json()
    client.post(f"/api/digital/jobs/{key}/prepare",
                json={"target_format": "TIFF", "resolution": "400dpi"})

    withdrawn = client.post(f"/api/digital/jobs/{key}/withdraw", json={"remark": "复核"}).json()
    assert withdrawn["交付状态"] == "已停止"
    assert first["receipt"]["回执号"] in [r["回执号"] for r in withdrawn["receipts"]]
    assert withdrawn["待复核产物"]

    blocked = client.post(f"/api/digital/jobs/{key}/deliver",
                          json={"target_format": "TIFF", "resolution": "400dpi"}).json()
    assert blocked["ok"] is False
    assert blocked["receipt"] is None

    receipts = client.get(f"/api/digital/jobs/{key}/receipts").json()
    assert receipts["total"] == 1


def test_documentation_consumes_digital_receipt_via_api(client):
    _confirmed_doc(client, title="回执底本", index="DOCU-R1")
    job = _job(client, title="回执底本")
    key = job["办理标识"]

    # 处理中不得替换可用副本
    client.post(f"/api/digital/jobs/{key}/prepare", json={})
    listing = client.get("/api/documentation").json()
    doc = next(d for d in listing["items"] if d["文献标题"] == "回执底本")
    assert doc.get("可用副本产物") in (None, "")

    delivered = client.post(f"/api/digital/jobs/{key}/deliver", json={}).json()
    client.post(f"/api/documentation/{doc['id']}/actions", json={"action": "编目入库"})
    refreshed = client.get(f"/api/documentation/{doc['id']}").json()
    assert refreshed["可用副本产物"] == delivered["artifact"]["产物编号"]
    assert refreshed["可用副本回执号"] == delivered["receipt"]["回执号"]
