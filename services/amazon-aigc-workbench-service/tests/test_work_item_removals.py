from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from test_workflow import BRIEF, FACTS

from amazon_aigc.api import create_app
from amazon_aigc.auth import new_session
from amazon_aigc.config import Settings
from amazon_aigc.feishu import FeishuGateway
from amazon_aigc.sync import import_records


@pytest.fixture
def removal_case(db, setup, tmp_path, monkeypatch):
    users, item, _ = setup
    settings = Settings(database_url="postgresql://unused/test", environment="test", storage_root=tmp_path)
    record = "rec" + uuid4().hex[:12]
    source = {
        "record_id": record, "审核状态": "审核通过", "目标站点": "US", "选品SKU": str(item),
        "中文品名": "合成测试商品", "提交运营ID": "test_removal_operator", "运营小组": "一部一组",
    }
    reads = {"absent": False, "unverified": False}

    def read_source(_gateway, ids):
        assert ids == {record}
        if reads["unverified"]:
            raise httpx.ReadTimeout("test source timeout")
        return ({}, {record}) if reads["absent"] else ({record: source}, set())

    monkeypatch.setattr(FeishuGateway, "sku_records_by_id", read_source)
    with db.connection() as c:
        for role, groups in [("supervisor", ["一部一组"]), ("outside", ["一部二组"]), ("admin", [])]:
            uid = uuid4()
            c.execute("INSERT INTO users(id,name,roles,groups,active,internal) VALUES(%s,%s,%s,%s,true,true)",
                      (uid, role, ["admin" if role == "admin" else "supervisor"], groups))
            users[role] = {"id": uid}
        c.execute(
            "INSERT INTO external_bindings VALUES('feishu',%s,'test',%s,%s,%s,%s)",
            (settings.tenant, settings.base_id, settings.sku_table_id, record, item),
        )
        c.execute("INSERT INTO external_identities VALUES('feishu',%s,%s,%s) ON CONFLICT DO NOTHING",
                  (settings.tenant, source["提交运营ID"], users["operator"]["id"]))
        sessions = {role: new_session(c, actor["id"]) for role, actor in users.items()}
    client = TestClient(create_app(settings, db))
    return client, item, settings, source, reads, sessions


def headers(sessions, role, key=None):
    return {"Authorization": "Bearer " + sessions[role], "Idempotency-Key": key or str(uuid4())}


def test_remove_find_restore_with_live_source_and_role_checks(db, removal_case):
    client, item, settings, source, reads, sessions = removal_case
    path = f"/api/items/{item}"
    archive = "/api/workbench/removed-items"

    def post(action, revision, role="supervisor", key=None, **data):
        return client.post(path + "/" + action, json={"revision": revision, "data": data},
                           headers=headers(sessions, role, key))

    def lookup(role="supervisor"):
        return client.get(archive, params={"q": str(item).upper()}, headers=headers(sessions, role))

    def queue(role):
        return client.get("/api/workbench/items", params={"q": str(item)}, headers=headers(sessions, role)).json()["items"]

    def summary():
        return client.get("/api/workbench/summary", headers=headers(sessions, "supervisor")).json()

    write = {"revision": 0, "section": "facts", "body": FACTS, "confirm": True}
    d = client.put(path + "/document", json=write, headers=headers(sessions, "operator")).json()["document"]
    active_count = summary()["editor_total"]
    assert queue("operator")[0]["id"] == str(item)
    assert post("remove", d["revision"], "operator", reason="下架").status_code == 403
    assert post("remove", d["revision"], "outside", reason="下架").status_code == 403
    assert post("remove", d["revision"], reason="  ").status_code == 422
    key = str(uuid4())
    removed = post("remove", d["revision"], key=key, reason="  合规认证未通过  ")
    assert removed.status_code == 200, removed.text
    assert post("remove", d["revision"], key=key, reason="  合规认证未通过  ").json() == removed.json()
    assert queue("operator") == []
    assert summary()["editor_total"] == active_count - 1
    assert str(item) not in [r["id"] for r in client.get("/api/items", headers=headers(sessions, "supervisor")).json()]
    assert client.put(path + "/document", json=write, headers=headers(sessions, "operator")).status_code == 409
    assert client.post(path + "/assets/upload", files={"file": ("test.png", b"demo")}, headers=headers(sessions, "operator")).status_code == 409
    assert lookup("operator").status_code == 403
    assert lookup("outside").json()["items"] == []
    row = lookup().json()["items"][0]
    assert row["removal_reason"] == "合规认证未通过" and row["removed_by_name"] == "supervisor"
    assert row["restore_block"] is None and row["facts_confirmed"]

    import_records(db, FeishuGateway(settings), pages=[[source]])
    assert not queue("operator")
    assert post("restore", row["revision"], "outside").status_code == 403
    reads["absent"] = True
    assert lookup().json()["items"][0]["restore_block"] == "来源记录已不存在"
    assert post("restore", row["revision"]).status_code == 409
    reads["absent"] = False
    reads["unverified"] = True
    assert "无法核验" in lookup().json()["items"][0]["restore_block"]
    assert post("restore", row["revision"]).status_code == 503
    reads["unverified"] = False
    source["审核状态"] = "待审核"
    assert post("restore", row["revision"]).status_code == 409
    source["审核状态"] = "审核通过"
    restored = post("restore", row["revision"], "admin")
    assert restored.status_code == 200, restored.text
    assert restored.json()["facts_confirmed"]
    assert not lookup().json()["items"]
    assert summary()["editor_total"] == active_count
    new = client.get(path, headers=headers(sessions, "operator")).json()
    assert new["document"]["revision"] == d["revision"] + 2
    assert new["document"]["facts_version"] == d["facts_version"] and new["document"]["body"] == d["body"]
    assert [e["action"] for e in new["history"]][:2] == ["item.restore", "item.remove"]


@pytest.mark.parametrize("state", ["pool", "waiting", "working", "pending", "revision"])
def test_remove_uses_artwork_withdrawal_boundary(db, setup, removal_case, state):
    client, item, _, _, _, sessions = removal_case
    users, _, doc = setup
    task, version = uuid4(), uuid4()
    with db.connection() as c:
        c.execute("INSERT INTO content_versions(id,document_id,kind,body,created_by) VALUES(%s,%s,'brief',%s,%s)",
                  (version, doc, Jsonb(BRIEF), users["operator"]["id"]))
        c.execute("INSERT INTO artwork_tasks(id,document_id,brief_version,batch,state,assignee_id) VALUES(%s,%s,%s,1,%s,%s)",
                  (task, doc, version, state, None if state == "pool" else users["artist"]["id"]))
    result = client.post(f"/api/items/{item}/remove", json={"revision": 0, "data": {"reason": "验证撤回"}},
                         headers=headers(sessions, "supervisor"))
    permitted = state in ("pool", "waiting")
    assert result.status_code == (200 if permitted else 409), result.text
    with db.connection() as c:
        row = c.execute("SELECT state,revision FROM artwork_tasks WHERE id=%s", (task,)).fetchone()
        assert row == ({"state": "withdrawn", "revision": 1} if permitted else {"state": state, "revision": 0})


def test_remove_racing_with_artwork_start_has_one_winner(db, setup, removal_case):
    client, item, _, _, _, sessions = removal_case
    users, _, doc = setup
    task, version = uuid4(), uuid4()
    with db.connection() as c:
        c.execute("INSERT INTO content_versions(id,document_id,kind,body,created_by) VALUES(%s,%s,'brief',%s,%s)",
                  (version, doc, Jsonb(BRIEF), users["operator"]["id"]))
        c.execute("INSERT INTO artwork_tasks(id,document_id,brief_version,batch,state,assignee_id) VALUES(%s,%s,%s,1,'waiting',%s)",
                  (task, doc, version, users["artist"]["id"]))
    with ThreadPoolExecutor(max_workers=2) as pool:
        removing = pool.submit(client.post, f"/api/items/{item}/remove",
                               json={"revision": 0, "data": {"reason": "验证并发"}}, headers=headers(sessions, "supervisor"))
        starting = pool.submit(client.post, f"/api/artwork/{task}/start",
                               json={"revision": 0}, headers=headers(sessions, "artist"))
        statuses = removing.result(timeout=10).status_code, starting.result(timeout=10).status_code
    assert sorted(statuses) == [200, 409]


def test_batch_get_distinguishes_absent_and_forbidden_sources():
    settings = Settings(database_url="postgresql://unused/test", feishu_mode="openapi")

    def reply(request):
        assert request.url.path.endswith("/records/batch_get")
        return httpx.Response(200, json={"code": 0, "data": {
            "records": [{"record_id": "recOK", "fields": {"审核状态": "审核通过"}}],
            "absent_record_ids": ["recMissing"], "forbidden_record_ids": ["recForbidden"],
        }})

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        gateway = FeishuGateway(settings, client)
        gateway.token, gateway.expires = "test", float("inf")
        records, absent = gateway.sku_records_by_id({"recMissing", "recOK", "recForbidden"})
    assert records == {"recOK": {"审核状态": "审核通过", "record_id": "recOK"}}
    assert absent == {"recMissing"}
