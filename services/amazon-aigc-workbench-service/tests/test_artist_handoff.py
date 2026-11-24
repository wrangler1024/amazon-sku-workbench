"""Synthetic acceptance through the same HTTP commands and SQL migrations as the editor."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from conftest import disposable_database
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from amazon_aigc.api import create_app
from amazon_aigc.auth import new_session
from amazon_aigc.config import Settings
from amazon_aigc.sync import sync_outbox


@pytest.fixture
def db():
    # The projector drains the whole queue. Isolate it from every other test.
    with disposable_database() as database:
        yield database


class Case:
    def __init__(self, db, users, storage):
        self.db = db
        self.users = users
        self.settings = Settings(
            environment="test", database_url="postgresql://unused/test", storage_root=storage, sync_enabled=True
        )
        self.client = TestClient(create_app(self.settings, db))
        with db.connection() as c:
            for role, roles in [("successor", ["artist"]), ("admin", ["admin"])]:
                uid = uuid4()
                self.users[role] = c.execute(
                    """INSERT INTO users(id,name,roles,active,internal,verified_at)
                    VALUES(%s,%s,%s,true,true,now()) RETURNING *""",
                    (uid, role, roles),
                ).fetchone()
            self.sessions = {role: new_session(c, u["id"]) for role, u in self.users.items()}
            c.execute("UPDATE users SET active=false,roles='{}',groups='{}' WHERE id=%s", (self.source,))

    @property
    def source(self):
        return self.users["artist"]["id"]

    def headers(self, role="art_lead", key=None):
        return {"Authorization": "Bearer " + self.sessions[role], "Idempotency-Key": key or str(uuid4())}

    def task(self, c, state, code, sites=(), group="一部一组", environment="test"):
        item, doc, brief, task = (uuid4() for _ in range(4))
        owner = self.users["operator"]["id"]
        c.execute(
            """INSERT INTO work_items(id,environment,site,code,name,owner_id,group_name,review_status)
            VALUES(%s,%s,%s,%s,'合成商品',%s,%s,'审核通过')""",
            (item, environment, sites[0] if sites else "US", code, owner, group),
        )
        c.execute("INSERT INTO content_documents(id,work_item_id) VALUES(%s,%s)", (doc, item))
        c.execute(
            """INSERT INTO content_versions(id,document_id,kind,body,created_by)
            VALUES(%s,%s,'brief',%s,%s)""",
            (brief, doc, Jsonb({"image_count": 1}), owner),
        )
        c.execute(
            """INSERT INTO artwork_tasks(id,document_id,brief_version,batch,state,assignee_id,assigned_by,
            assigned_at,started_at,due_date,market_sites) VALUES(%s,%s,%s,1,%s,%s,%s,now(),now(),current_date+2,%s)""",
            (task, doc, brief, state, self.source, owner, list(sites)),
        )
        c.execute(
            "INSERT INTO external_bindings VALUES('feishu',%s,%s,%s,%s,%s,%s)",
            (
                self.settings.tenant,
                environment,
                self.settings.base_id,
                self.settings.sku_table_id,
                "rec" + item.hex,
                item,
            ),
        )
        for site in sites:
            c.execute("INSERT INTO artwork_task_markets(task_id,site,state) VALUES(%s,%s,'working')", (task, site))
        if state in ("pending", "accepted", "revision") and not sites:
            asset = self.asset(c, item)
            result = {"accepted": "accepted", "revision": "rejected"}.get(state)
            delivery = c.execute(
                """INSERT INTO artwork_deliveries(id,task_id,version,asset_ids,delivered_by,
                result,review_note) VALUES(%s,%s,1,%s,%s,%s,'原交付意见') RETURNING id""",
                (uuid4(), task, [asset], self.source, result),
            ).fetchone()["id"]
            c.execute(
                "UPDATE artwork_tasks SET current_delivery_id=%s,first_review_result=%s WHERE id=%s",
                (delivery, result, task),
            )
        return task, item

    def asset(self, c, item, actor=None):
        aid = uuid4()
        c.execute(
            """INSERT INTO assets(id,work_item_id,uploaded_by,object_key,name,sha256,size_bytes,mime)
            VALUES(%s,%s,%s,%s,'sample.png',%s,12,'image/png')""",
            (aid, item, actor or self.source, aid.hex, aid.hex * 2),
        )
        return aid

    def preview(self):
        r = self.client.get(f"/api/artist-handoffs/preview/{self.source}", headers=self.headers())
        assert r.status_code == 200, r.text
        return r.json()["tasks"]

    def choice(self, row, action=None, successor=None):
        action = action or row["disposition"]
        return {
            "task_id": row["id"],
            "snapshot": row["snapshot"],
            "action": action,
            "checked_no_local_work": action == "pool",
            "successor_id": str(successor) if successor else None,
        }

    def submit(self, choices, role="art_lead", key=None):
        return self.client.post(
            "/api/artist-handoffs",
            headers=self.headers(role, key),
            json={"source_id": str(self.source), "reason": "离职任务交接", "tasks": choices},
        )

    def receipt(self, reply):
        assert reply.status_code == 200, reply.text
        r = self.client.get("/api/artist-handoffs/" + reply.json()["id"], headers=self.headers())
        assert r.status_code == 200, r.text
        return r.json()


@pytest.fixture
def case(db, setup, tmp_path):
    return Case(db, setup[0], tmp_path)


def seed_departure(case):
    with case.db.connection() as c:
        for idx, state in enumerate(["working"] * 16 + ["pending"] * 13 + ["accepted"] * 29):
            case.task(c, state, f"DEMO-{idx + 1:03}")


class ProjectionGateway:
    def __init__(self, settings):
        self.s, self.rows = settings, {}

    def update(self, record_id, fields):
        self.rows[record_id] = dict(fields)

    def record(self, record_id):
        return self.rows[record_id]


def test_departure_16_13_29_and_verified_projection(case):
    seed_departure(case)
    directory = case.client.get("/api/artist-handoffs", headers=case.headers()).json()
    assert {"id": str(case.source), "name": "artist", "active": False} in directory["artists"]
    rows = case.preview()
    assert Counter(t["disposition"] for t in rows) == {"pool": 16, "follow": 13, "history": 29}
    choices = [case.choice(t) for t in rows if t["disposition"] != "history"]
    key = str(uuid4())
    response = case.submit(choices, key=key)
    receipt = case.receipt(response)
    assert case.submit(choices, key=key).json() == response.json()
    assert receipt["historical_count"] == 29 and receipt["changed_tasks"] == []
    assert Counter(t["action"] for t in receipt["tasks"]) == {"pool": 16, "follow": 13}
    assert Counter(t["sync_state"] for t in receipt["tasks"]) == {"queued": 16, "none": 13}
    gateway = ProjectionGateway(case.settings)
    assert sync_outbox(case.db, gateway) == 16
    assert all(
        f["制图状态"] == ["待分配"] and f["美工"] is None and f["首次开工时间"] is None for f in gateway.rows.values()
    )
    assert Counter(t["sync_state"] for t in case.receipt(response)["tasks"]) == {"succeeded": 16, "none": 13}
    assert Counter(t["disposition"] for t in case.preview()) == {"following": 13, "history": 29}
    with case.db.connection() as c:
        assert (
            c.execute("""SELECT count(*) n FROM artwork_tasks WHERE state='pool' AND assignee_id IS NULL
            AND assigned_at IS NULL AND started_at IS NULL AND due_date IS NOT NULL""").fetchone()["n"]
            == 16
        )
        assert (
            c.execute(
                """SELECT count(*) n FROM artwork_deliveries WHERE delivered_by=%s
            AND review_note='原交付意见'""",
                (case.source,),
            ).fetchone()["n"]
            == 42
        )
        assert c.execute("SELECT count(*) n FROM audit_events WHERE action='artwork.handoff'").fetchone()["n"] == 29


def test_permissions_stale_upload_and_retry(case):
    with case.db.connection() as c:
        task, item = case.task(c, "working", "NEW-UPLOAD")
        case.task(c, "working", "CLEAN")
        case.task(c, "working", "OUTSIDE", group="一部二组")
        case.task(c, "working", "OTHER-ENV", environment="other")
        c.execute("UPDATE users SET groups=ARRAY['一部一组'] WHERE id=%s", (case.users["art_lead"]["id"],))
    rows = case.preview()
    assert {r["code"] for r in rows} == {"CLEAN", "NEW-UPLOAD"}
    choices = [case.choice(r) for r in rows]
    for role in ("successor", "operator", "admin"):
        assert case.submit(choices, role).status_code == 403
        assert case.client.get("/api/artist-handoffs", headers=case.headers(role)).status_code == 403
    assert case.submit(choices, "artist").status_code == 401
    assert case.submit([{**choices[0], "checked_no_local_work": False}]).status_code == 422
    with case.db.connection() as c:
        case.asset(c, item)
    with ThreadPoolExecutor(max_workers=2) as worker:
        key = str(uuid4())
        results = list(worker.map(lambda _: case.submit(choices, key=key), range(2)))
    assert results[0].json() == results[1].json()
    receipt = case.receipt(results[0])
    assert [t["code"] for t in receipt["tasks"]] == ["CLEAN"]
    assert receipt["changed_tasks"] == [str(task)] and receipt["changed_items"][0]["code"] == "NEW-UPLOAD"
    pending = case.preview()[0]
    assert pending["disposition"] == "transfer"
    assert case.submit([case.choice(pending, "pool")]).status_code == 422
    assert case.submit([case.choice(pending, "transfer", case.source)]).status_code == 422


def test_named_admin_read_access_is_scoped_and_cannot_write(case):
    base = "/api/artist-handoffs"
    admin = case.headers("admin")
    with case.db.connection() as c:
        case.task(c, "working", "VIEWER-TEST")
        other = c.execute(
            "INSERT INTO users(id,name,roles,active,internal) VALUES(%s,'admin',ARRAY['admin'],true,true) RETURNING id",
            (uuid4(),),
        ).fetchone()["id"]
        other_headers = {"Authorization": "Bearer " + new_session(c, other)}
        c.execute(
            "INSERT INTO artist_handoff_viewers(environment,user_id) VALUES('other',%s)", (case.users["admin"]["id"],)
        )
    row = case.preview()[0]
    choices = [case.choice(row)]
    receipt_id = case.submit(choices).json()["id"]
    assert case.client.get(base, headers=admin).status_code == 403
    with case.db.connection() as c:
        c.execute(
            "INSERT INTO artist_handoff_viewers(environment,user_id) VALUES('test',%s)", (case.users["admin"]["id"],)
        )
        foreign_id = uuid4()
        c.execute(
            """INSERT INTO artist_handoffs(id,environment,source_id,lead_id,reason,historical_count)
            VALUES(%s,'other',%s,%s,'scope',0)""",
            (foreign_id, case.source, case.users["art_lead"]["id"]),
        )
    assert case.client.get("/api/me", headers=admin).json()["user"]["artist_handoff_access"] == "view"
    assert case.client.get("/api/me", headers=case.headers()).json()["user"]["artist_handoff_access"] == "manage"
    listing = case.client.get(base, headers=admin).json()
    assert any(a["id"] == str(case.source) for a in listing["artists"])
    assert [r["id"] for r in listing["recent"]] == [receipt_id]
    assert case.client.get(base, params={"receipt_source": str(other)}, headers=admin).json()["recent"] == []
    assert case.client.get(base + "/preview/" + str(case.source), headers=admin).status_code == 200
    receipt = case.client.get(base + "/" + receipt_id, headers=admin).json()
    assert receipt["lead_name"] == "art_lead" and receipt["tasks"][0]["code"] == "VIEWER-TEST"
    assert case.client.get(base + "/" + str(foreign_id), headers=admin).status_code == 404
    assert case.client.get(base, headers={**admin, "X-Workbench-Preview": "all"}).status_code == 403
    assert case.client.get(base, headers=other_headers).status_code == 403
    assert case.client.get(base + "/" + receipt_id, headers=other_headers).status_code == 403
    assert case.submit(choices, role="admin").status_code == 403
    with case.db.connection() as c:
        c.execute("UPDATE users SET roles=ARRAY['admin','art_lead'] WHERE id=%s", (case.users["admin"]["id"],))
    assert case.submit(choices, role="admin").status_code == 403
    with case.db.connection() as c:
        assert c.execute("SELECT count(*) n FROM artist_handoffs WHERE environment='test'").fetchone()["n"] == 1
        c.execute("UPDATE users SET roles=ARRAY['admin'] WHERE id=%s", (case.users["admin"]["id"],))
        c.execute(
            "DELETE FROM artist_handoff_viewers WHERE environment='test' AND user_id=%s", (case.users["admin"]["id"],)
        )
    assert case.client.get(base + "/" + receipt_id, headers=admin).status_code == 403


def test_handoff_preserves_originals_and_scope_of_reuse(case):
    successor = case.users["successor"]["id"]
    with case.db.connection() as c:
        task, item = case.task(c, "revision", "REVISION")
        row = c.execute("SELECT current_delivery_id FROM artwork_tasks WHERE id=%s", (task,)).fetchone()
        original = c.execute("SELECT * FROM artwork_deliveries WHERE id=%s", (row["current_delivery_id"],)).fetchone()
        loose = case.asset(c, item)
        unrelated = case.asset(c, item, case.users["operator"]["id"])
    row = case.preview()[0]
    response = case.submit([case.choice(row, "transfer", successor)])
    assert case.receipt(response)["tasks"][0]["state"] == "revision"
    detail = case.client.get(f"/api/items/{item}", headers=case.headers("successor")).json()
    assert set(detail["handoff_asset_ids"]) == {str(loose), str(original["asset_ids"][0])}

    def deliver(asset):
        return case.client.post(
            f"/api/artwork/{task}/deliver",
            headers=case.headers("successor"),
            json={"revision": 1, "data": {"asset_ids": [str(asset)]}},
        )

    assert deliver(unrelated).status_code >= 400
    delivered = deliver(loose)
    assert delivered.status_code == 200, delivered.text
    with case.db.connection() as c:
        versions = c.execute("SELECT * FROM artwork_deliveries WHERE task_id=%s ORDER BY version", (task,)).fetchall()
        assert versions[0] == original and versions[1]["delivered_by"] == successor
        t = c.execute("SELECT * FROM artwork_tasks WHERE id=%s", (task,)).fetchone()
        assert t["first_review_artist_id"] == case.source and t["first_review_result"] == "rejected"


def test_waiting_successor_cannot_drop_inherited_files_through_normal_return(case):
    with case.db.connection() as c:
        task, item = case.task(c, "waiting", "WAITING-WITH-FILE")
        case.asset(c, item)
    row = case.preview()[0]
    case.receipt(case.submit([case.choice(row, "transfer", case.users["successor"]["id"])]))
    result = case.client.post(
        f"/api/artwork/{task}/return",
        headers=case.headers("successor"),
        json={"revision": 1, "data": {"reason": "退回"}},
    )
    assert result.status_code == 409
    with case.db.connection() as c:
        assert (
            c.execute("SELECT assignee_id FROM artwork_tasks WHERE id=%s", (task,)).fetchone()["assignee_id"]
            == case.users["successor"]["id"]
        )


def test_mixed_market_handoff_and_later_revision(case):
    successor = case.users["successor"]["id"]
    with case.db.connection() as c:
        task, item = case.task(c, "pending", "MIXED", sites=["DE", "FR", "ES"])
        kept = case.asset(c, item)
        c.execute("UPDATE artwork_task_markets SET state='accepted' WHERE task_id=%s AND site='DE'", (task,))
        c.execute("UPDATE artwork_task_markets SET state='pending' WHERE task_id=%s AND site='ES'", (task,))
        c.execute(
            "UPDATE artwork_task_markets SET draft_asset_ids=%s,draft_note='保留源稿' WHERE task_id=%s AND site='FR'",
            ([kept], task),
        )
        review, _ = case.task(c, "pending", "REVIEW")
    rows = {r["code"]: r for r in case.preview()}
    assert rows["MIXED"]["disposition"] == "transfer"
    assert len(rows["MIXED"]["markets"]) == 3
    case.receipt(case.submit([case.choice(rows["MIXED"], "transfer", successor), case.choice(rows["REVIEW"])]))
    with case.db.connection() as c:
        markets = c.execute("SELECT * FROM artwork_task_markets WHERE task_id=%s ORDER BY site", (task,)).fetchall()
        assert [m["state"] for m in markets] == ["accepted", "pending", "working"]
        assert markets[-1]["draft_asset_ids"] == [kept] and markets[-1]["draft_note"] == "保留源稿"
    submit = case.client.post(
        f"/api/artwork/{task}/deliver",
        headers=case.headers("successor"),
        json={"revision": 1, "data": {"site": "FR", "market_revision": 0, "asset_ids": [str(kept)]}},
    )
    assert submit.status_code == 200, submit.text
    reply = case.client.post(
        f"/api/artwork/{review}/review",
        headers=case.headers("operator"),
        json={"revision": 0, "data": {"result": "rejected", "note": "调整构图"}},
    )
    assert reply.status_code == 200, reply.text
    assert case.preview()[0]["disposition"] == "transfer"


def test_existing_legacy_art_and_history_are_protected(case):
    with case.db.connection() as c:
        task, item = case.task(c, "working", "IMPORTED")
        c.execute("UPDATE artwork_tasks SET legacy_takeover=true WHERE id=%s", (task,))
        snapshot = {
            "运营小组": ["一部一组"],
            "选品SKU": "OLD",
            "中文品名": "归档图",
            "目标站点": ["US"],
            "成品图": [{"name": "original.zip"}],
        }
        for cohort, work_item in [("active", item), ("history", None)]:
            c.execute(
                """INSERT INTO legacy_migration_records(base_id,table_id,record_id,cohort,fingerprint,snapshot,
                work_item_id,artist_id) VALUES(%s,%s,%s,%s,'test',%s,%s,%s)""",
                (
                    case.settings.base_id,
                    case.settings.sku_table_id,
                    uuid4().hex,
                    cohort,
                    Jsonb(snapshot),
                    work_item,
                    case.source,
                ),
            )
    preview = case.client.get(f"/api/artist-handoffs/preview/{case.source}", headers=case.headers()).json()
    assert preview["legacy_history"] == [{"code": "OLD", "name": "归档图", "site": "US"}]
    row = preview["tasks"][0]
    assert row["disposition"] == "transfer" and row["legacy_files"]
    assert case.submit([case.choice(row, "pool")]).status_code == 422
    receipt = case.receipt(case.submit([case.choice(row, "transfer", case.users["successor"]["id"])]))
    assert receipt["historical_count"] == 1


def test_review_after_preview_and_unmapped_projection(case):
    with case.db.connection() as c:
        review, _ = case.task(c, "pending", "REVIEWED")
        case.task(c, "revision", "TRANSFER")
        case.task(c, "waiting", "DEFERRED")
    rows = {r["code"]: r for r in case.preview()}
    result = case.client.post(
        f"/api/artwork/{review}/review",
        headers=case.headers("operator"),
        json={"revision": 0, "data": {"result": "accepted"}},
    )
    assert result.status_code == 200
    response = case.submit(
        [case.choice(rows["REVIEWED"]), case.choice(rows["TRANSFER"], "transfer", case.users["successor"]["id"])]
    )
    receipt = case.receipt(response)
    assert receipt["changed_tasks"] == [str(review)] and receipt["deferred_tasks"] == [rows["DEFERRED"]["id"]]
    gateway = ProjectionGateway(case.settings)
    sync_outbox(case.db, gateway)
    assert case.receipt(response)["tasks"][0]["sync_state"] == "retrying"
    with case.db.connection() as c:
        c.execute(
            "INSERT INTO external_identities VALUES('feishu',%s,%s,%s)",
            (case.settings.tenant, "synthetic-" + uuid4().hex, case.users["successor"]["id"]),
        )
    sync_outbox(case.db, gateway)
    synced = case.receipt(response)["tasks"][0]
    assert synced["sync_state"] == "succeeded" and synced["feishu_state"] == "待返修"


def test_built_editor_handoff_flow(case):
    import os
    import socket
    from pathlib import Path
    from threading import Thread
    from urllib.parse import urlsplit

    import uvicorn
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse
    from playwright.sync_api import expect, sync_playwright

    if os.environ.get("AIGC_EDITOR_BROWSER_TEST") != "1":
        pytest.skip("Build apps/editor and set AIGC_EDITOR_BROWSER_TEST=1 to run Chromium acceptance")
    seed_departure(case)
    directory = Path(__file__).resolve().parents[3] / "apps/editor/dist"
    assert (directory / "index.html").is_file(), "Build the editor before running browser acceptance"
    case.settings.web_root = directory
    host = FastAPI()

    @host.get("/fixture")
    def plugin_container():
        return HTMLResponse('<iframe title="编辑工作台" src="/" style="width:100%;height:95vh;border:0"></iframe>')

    host.mount("/", create_app(case.settings, case.db))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        origin = "http://127.0.0.1:" + str(listener.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(host, log_level="error", lifespan="off"))
        runner = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        runner.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel=os.environ.get("AIGC_TEST_BROWSER_CHANNEL"))
                page = browser.new_page(viewport={"width": 1360, "height": 900})
                role = "art_lead"

                def local_only(route):
                    url = urlsplit(route.request.url)
                    if url.netloc != urlsplit(origin).netloc:
                        return route.abort()
                    if url.path.startswith("/api/"):
                        return route.continue_(
                            headers={**route.request.headers, "Authorization": "Bearer " + case.sessions[role]}
                        )
                    return route.continue_()

                page.route("**/*", local_only)
                page.goto(origin + "/fixture")
                editor = page.frame_locator("iframe")
                header = editor.locator("header.workbench-hero")
                more = header.get_by_role("button", name="更多操作")
                handoff = header.get_by_role("button", name="美工离职交接", exact=True)
                removed = header.get_by_role("button", name="已移除商品", exact=True)
                expect(editor.get_by_role("heading", name="制图任务", exact=True)).to_be_visible()
                expect(editor.get_by_role("button", name="美工离职交接", exact=True)).to_have_count(0)
                expect(header.locator(".workbench-global-actions > button").first).to_have_text("刷新数据")
                more.click()
                expect(removed).to_have_count(0)
                handoff.click()
                dialog = editor.get_by_role("dialog", name="美工离职交接", exact=True)
                dialog.get_by_label("离职美工").select_option(str(case.source))
                expect(dialog.get_by_text("待核实后退池", exact=False).first).to_contain_text("16 套")
                expect(dialog.get_by_text("待验收 13 套")).to_be_visible()
                expect(dialog.get_by_text("已验收历史 29 套")).to_be_visible()
                confirm = dialog.get_by_role("button", name="确认交接 29 套")
                expect(confirm).to_be_disabled()
                dialog.get_by_role("checkbox").check()
                confirm.click()
                result = editor.get_by_role("dialog", name="美工离职交接回执")
                expect(result.get_by_text("退池 16 套", exact=False)).to_contain_text("跟进验收 13 套")
                assert sync_outbox(case.db, ProjectionGateway(case.settings)) == 16
                result.get_by_role("button", name="刷新回执").click()
                expect(result.get_by_text("飞书已回读 · 待分配", exact=True)).to_have_count(16)
                result.get_by_role("button", name="完成").click()
                more.click()
                handoff.click()
                editor.get_by_role("dialog").get_by_role("button", name="artist ·", exact=False).click()
                expect(editor.get_by_role("dialog", name="美工离职交接回执")).to_be_visible()
                with case.db.connection() as c:
                    c.execute(
                        "INSERT INTO artist_handoff_viewers(environment,user_id) VALUES('test',%s)",
                        (case.users["admin"]["id"],),
                    )
                role = "admin"
                page.reload()
                editor.get_by_role("searchbox", name="搜索商品").fill("合成测试商品")
                editor.get_by_role("button", name="合成测试商品", exact=False).click()
                product = editor.locator("section.editor-shell:not([inert])")
                expect(product.get_by_role("heading", name="合成测试商品", exact=True)).to_be_visible()
                draft_name = product.get_by_role("textbox", name="销售商品名称", exact=True)
                draft_name.fill("尚未保存的草稿")
                expect(product.get_by_text("有未保存的修改", exact=True)).to_be_visible()
                more.click()
                expect(removed).to_be_visible()
                handoff.click()
                viewer = editor.get_by_role("dialog", name="美工离职交接（只读）")
                viewer.get_by_label("离职美工").select_option(str(case.source))
                expect(viewer.get_by_text("已安排验收跟进 13 套")).to_be_visible()
                expect(viewer.get_by_role("button", name="确认交接", exact=False)).to_have_count(0)
                expect(viewer.get_by_role("checkbox")).to_have_count(0)
                expect(viewer.locator("textarea")).to_have_count(0)
                expect(viewer.get_by_role("combobox")).to_have_count(1)
                viewer.get_by_role("button", name="办理人 art_lead", exact=False).click()
                observer_receipt = editor.get_by_role("dialog", name="美工离职交接回执")
                expect(observer_receipt.get_by_text("飞书已回读 · 待分配", exact=True)).to_have_count(16)
                observer_receipt.get_by_role("button", name="返回清单").click()
                expect(editor.get_by_role("dialog", name="美工离职交接（只读）")).to_be_visible()
                viewer.get_by_role("button", name="关闭", exact=True).click()
                expect(draft_name).to_have_value("尚未保存的草稿")
                more.click()
                removed.click()
                archive = editor.get_by_role("dialog", name="已移除商品", exact=True)
                expect(archive).to_be_visible()
                archive.get_by_role("button", name="关闭弹窗").click()
                editor.get_by_role("button", name="我的制图", exact=False).first.click()
                expect(editor.get_by_text("管理员只读预览", exact=True)).to_be_visible()
                expect(more).to_have_count(0)

                # The administrator still has the archive after the separate handoff grant is revoked.
                with case.db.connection() as c:
                    c.execute("DELETE FROM artist_handoff_viewers WHERE user_id=%s", (case.users["admin"]["id"],))
                page.reload()
                more.click()
                expect(removed).to_be_visible()
                expect(handoff).to_have_count(0)

                role = "successor"
                page.reload()
                editor.get_by_role("button", name="制图任务", exact=False).first.click()
                expect(editor.get_by_role("heading", name="制图任务", exact=True)).to_be_visible()
                expect(editor.get_by_role("button", name="美工离职交接", exact=True)).to_have_count(0)
                expect(more).to_have_count(0)
                browser.close()
        finally:
            server.should_exit = True
            runner.join(timeout=8)
