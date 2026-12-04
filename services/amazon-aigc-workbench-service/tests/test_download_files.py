import asyncio
import gc
import hashlib
import io
import zipfile
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from amazon_aigc.api import _DownloadResponse, create_app
from amazon_aigc.auth import new_session
from amazon_aigc.config import Settings
from amazon_aigc.feishu import FeishuGateway
from amazon_aigc.legacy import _read_attachment


def test_client_disconnect_releases_temporary_archive(tmp_path):
    path = tmp_path / 'download.zip'
    path.write_bytes(b'synthetic archive')
    cleaned = []

    def cleanup():
        path.unlink()
        cleaned.append(True)

    async def receive():
        return {'type': 'http.disconnect'}

    async def send(message):
        if message['type'] == 'http.response.body':
            raise OSError('client disconnected')

    response = _DownloadResponse(path, cleanup=cleanup)
    asyncio.run(response({'type': 'http', 'method': 'GET', 'headers': [], 'extensions': {}}, receive, send))
    assert cleaned == [True]
    assert not path.exists()


def test_download_reports_upstream_record_failure_then_returns_complete_zip(db, setup, tmp_path, monkeypatch, caplog):
    users, item, doc = setup
    owner, artist = users["operator"]["id"], users["artist"]["id"]
    brief, task, delivery, cached, legacy = [uuid4() for _ in range(5)]
    storage = tmp_path / "assets"
    settings = Settings(database_url="postgresql://unused/test", storage_root=storage, web_root=tmp_path / "web")
    client = TestClient(create_app(settings, db))
    first = b"synthetic cached original"
    second = b"synthetic historic original"
    (storage / "uploads").mkdir(parents=True)
    (storage / "uploads" / str(cached)).write_bytes(first)
    record_id = "recSyntheticArtwork"
    attachment = {"file_token": "SyntheticFileToken", "size": len(second)}
    with db.connection() as c:
        headers = {"Authorization": "Bearer " + new_session(c, owner), "Origin": settings.base_parent_origin}
        c.execute("INSERT INTO content_versions(id,document_id,kind,body,created_by) VALUES(%s,%s,'brief','{}',%s)",
                  (brief, doc, owner))
        c.execute("""INSERT INTO artwork_tasks(id,document_id,brief_version,batch,state,assignee_id,legacy_takeover)
            VALUES(%s,%s,%s,1,'accepted',%s,true)""", (task, doc, brief, artist))
        c.execute("""INSERT INTO artwork_deliveries(id,task_id,version,asset_ids,delivered_by,result)
            VALUES(%s,%s,1,%s,%s,'accepted')""", (delivery, task, [cached, legacy], artist))
        for id_, key, name, digest, original, source in (
            (cached, f"uploads/{cached}", "cached.png", hashlib.sha256(first).hexdigest(), first, None),
            (legacy, f"legacy/{legacy}", "historical.png", "pending", second, "feishu-legacy:SyntheticFileToken"),
        ):
            c.execute("""INSERT INTO assets(id,work_item_id,uploaded_by,object_key,name,sha256,size_bytes,mime,source_url)
                VALUES(%s,%s,%s,%s,%s,%s,%s,'image/png',%s)""",
                      (id_, item, artist, key, name, digest, len(original), source))
        c.execute("""INSERT INTO legacy_attachment_links(asset_id,attachment,record_id,field_name)
            VALUES(%s,%s,%s,'成品图')""", (legacy, Jsonb(attachment), record_id))

    def read_record(self, rid, **_options):
        assert rid == record_id
        request = httpx.Request("GET", "https://example.test/records/sensitive-url")
        httpx.Response(400, request=request, json={
            "code": 1254001, "msg": "sensitive-origin-message", "error": {"log_id": "synthetic-request-id"},
        }).raise_for_status()

    monkeypatch.setattr(FeishuGateway, "record", read_record)
    def expired_reference(self, attachment, **_options):
        request = httpx.Request("GET", "https://example.test/attachment")
        httpx.Response(403, request=request).raise_for_status()

    monkeypatch.setattr(FeishuGateway, "product_image", expired_reference)
    route = f"/api/deliveries/{delivery}/download"
    error = client.get(route, headers=headers)
    assert error.status_code == 503
    assert error.headers["Access-Control-Allow-Origin"] == settings.base_parent_origin
    assert error.json() == {"detail": "历史成品图暂时无法读取，请稍后重试"}
    assert not (tmp_path / "download-cache").exists()
    assert f"stage=record record_id={record_id} asset_id={legacy}" in caplog.text
    assert "upstream_status=400 feishu_code=1254001 feishu_request_id=synthetic-request-id" in caplog.text
    assert "sensitive-" not in caplog.text and "sensitive-" not in error.text

    monkeypatch.setattr(FeishuGateway, "record", lambda self, rid, **kw: {"成品图": [attachment]})
    monkeypatch.setattr(FeishuGateway, "product_image", lambda self, a, **kwargs: second)
    response = client.get(route, headers=headers)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
        assert [name.rsplit("/", 1)[-1] for name in names] == ["01_cached.png", "02_historical.png"]
        assert [archive.read(name) for name in names] == [first, second]
    assert not list((tmp_path / "download-cache").iterdir())


def test_expired_attachment_context_uses_current_record_and_retries_transient_error(monkeypatch):
    token = "SyntheticFileToken"
    archived = {"file_token": token, "url": "https://example.test/stale"}
    refreshed = {"file_token": token, "url": "https://example.test/current"}
    calls = []

    class Feishu:
        def record(self, record_id, *, timeout):
            calls.append(record_id)
            if calls.count(record_id) == 1:
                request = httpx.Request("GET", "https://example.test/record")
                httpx.Response(400, request=request, json={"code": 1254607}).raise_for_status()
            return {"成品图": [{"file_token": "DifferentFileToken"}, refreshed]}

        def product_image(self, attachment, **_options):
            calls.append(attachment)
            if attachment == archived:
                request = httpx.Request("GET", "https://example.test/attachment")
                httpx.Response(403, request=request).raise_for_status()
            return b"same file"

    monkeypatch.setattr("amazon_aigc.legacy.time.sleep", lambda _: None)
    link = {"record_id": "recSyntheticArtwork", "attachment": archived, "field_name": "成品图"}
    assert _read_attachment(Feishu(), link, uuid4()) == b"same file"
    assert calls == [archived, link["record_id"], link["record_id"], refreshed]


def test_cold_archive_reuses_concurrent_original_read_and_bounds_parallelism(db, setup, tmp_path, monkeypatch):
    users, item, doc = setup
    owner, artist = users["operator"]["id"], users["artist"]["id"]
    brief, task, delivery = [uuid4() for _ in range(3)]
    ids = [uuid4() for _ in range(7)]
    tokens = [f"SyntheticArtwork{i}" for i in range(7)]
    originals = {token: token.encode() for token in tokens}
    settings = Settings(database_url="postgresql://unused/test", storage_root=tmp_path / "assets", web_root=tmp_path / "web")
    client = TestClient(create_app(settings, db))
    with db.connection() as c:
        headers = {"Authorization": "Bearer " + new_session(c, owner)}
        c.execute("INSERT INTO content_versions(id,document_id,kind,body,created_by) VALUES(%s,%s,'brief','{}',%s)",
                  (brief, doc, owner))
        c.execute("""INSERT INTO artwork_tasks(id,document_id,brief_version,batch,state,assignee_id,legacy_takeover)
            VALUES(%s,%s,%s,1,'accepted',%s,true)""", (task, doc, brief, artist))
        c.execute("""INSERT INTO artwork_deliveries(id,task_id,version,asset_ids,delivered_by,result)
            VALUES(%s,%s,1,%s,%s,'accepted')""", (delivery, task, ids, artist))
        for image_id, token in zip(ids, tokens, strict=True):
            size = len(originals[token])
            c.execute("""INSERT INTO assets(id,work_item_id,uploaded_by,object_key,name,sha256,size_bytes,mime,source_url)
                VALUES(%s,%s,%s,%s,%s,'pending',%s,'image/png',%s)""",
                      (image_id, item, artist, f"legacy/{image_id}", f"{token}.png", size, "feishu-legacy:" + token))
            c.execute("""INSERT INTO legacy_attachment_links(asset_id,attachment,record_id,field_name)
                VALUES(%s,%s,'recSyntheticArtwork','成品图')""",
                      (image_id, Jsonb({"file_token": token, "size": size})))

    first_started, parallel, finish = Event(), Event(), Event()
    lock = Lock()
    active = peak = 0
    reads = []

    def read_original(self, attachment, **_options):
        nonlocal active, peak
        token = attachment["file_token"]
        with lock:
            active += 1
            peak = max(peak, active)
            reads.append(token)
            if token == tokens[0]:
                first_started.set()
            if active == 3:
                parallel.set()
        try:
            assert finish.wait(10)
            return originals[token]
        finally:
            with lock:
                active -= 1

    def unnecessary_record_lookup(*_args, **_options):
        raise AssertionError("Stored attachment references should be used directly")

    monkeypatch.setattr(FeishuGateway, "product_image", read_original)
    monkeypatch.setattr(FeishuGateway, "record", unnecessary_record_lookup)
    with ThreadPoolExecutor(max_workers=2) as clients:
        single = clients.submit(client.get, f"/api/assets/{ids[0]}?download=true", headers=headers)
        try:
            assert first_started.wait(5)
            archive = clients.submit(client.get, f"/api/deliveries/{delivery}/download", headers=headers)
            assert parallel.wait(5)
        finally:
            finish.set()
        assert single.result().content == originals[tokens[0]]
        result = archive.result()
        assert result.status_code == 200
    assert peak == 3
    assert sorted(reads) == tokens
    with zipfile.ZipFile(io.BytesIO(result.content)) as zip_file:
        assert [zip_file.read(entry) for entry in zip_file.namelist()] == list(originals.values())


def test_discarded_response_releases_archive_before_asgi_send(tmp_path):
    path = tmp_path/'download.zip'
    path.write_bytes(b'synthetic archive')
    cleaned = []

    def cleanup():
        path.unlink()
        cleaned.append(True)

    response = _DownloadResponse(path, cleanup=cleanup)
    del response
    gc.collect()
    assert cleaned == [True]
    assert not path.exists()


def test_legacy_prepare_skips_db_lock_when_verified_in_cos(tmp_path, monkeypatch):
    from amazon_aigc.legacy import LegacyAssets

    class ForbiddenDb:
        def connection(self):
            raise AssertionError("COS-indexed legacy asset must not open DB transaction or SELECT FOR UPDATE")

    class FakeStore:
        def __init__(self, indexed_keys):
            self.indexed_keys = indexed_keys
            self.calls = []

        def _index(self, key, remote=False):
            self.calls.append((key, remote))
            return {"key": key, "sha256": "a" * 64, "version_id": "v1"} if key in self.indexed_keys else None

    settings = Settings(database_url="postgresql://unused/test", storage_root=tmp_path / "assets", web_root=tmp_path / "web")
    in_cos = {
        "id": uuid4(),
        "object_key": "legacy/in-cos",
        "sha256": "a" * 64,
        "size_bytes": 123,
        "source_url": "feishu-legacy:tok-in-cos",
    }
    store = FakeStore({"legacy/in-cos"})
    monkeypatch.setattr("amazon_aigc.legacy.store_for", lambda _root: store)

    helper = LegacyAssets(ForbiddenDb(), settings)
    try:
        ready = helper.prepare([in_cos])
        assert ready == {in_cos["id"]: in_cos}
        assert store.calls == [("legacy/in-cos", True)]
    finally:
        helper.close()


def test_legacy_prepare_still_materializes_pending_or_cos_missing_assets(tmp_path, monkeypatch):
    from amazon_aigc.legacy import LegacyAssets

    class FakeStore:
        def _index(self, key, remote=False):
            return {"key": key, "sha256": "b" * 64, "version_id": "v1"} if key == "legacy/pending-key" else None

    settings = Settings(database_url="postgresql://unused/test", storage_root=tmp_path / "assets", web_root=tmp_path / "web")
    pending_asset = {
        "id": uuid4(),
        "object_key": "legacy/pending-key",
        "sha256": "pending",
        "size_bytes": 10,
        "source_url": "feishu-legacy:tok-pending",
    }
    missing_from_cos = {
        "id": uuid4(),
        "object_key": "legacy/not-in-cos",
        "sha256": "c" * 64,
        "size_bytes": 20,
        "source_url": "feishu-legacy:tok-missing",
    }
    monkeypatch.setattr("amazon_aigc.legacy.store_for", lambda _root: FakeStore())

    materialized = []
    helper = LegacyAssets(object(), settings)
    monkeypatch.setattr(helper, "_materialize", lambda aid: (materialized.append(aid), {"id": aid, "ok": True})[1])
    try:
        ready = helper.prepare([pending_asset, missing_from_cos])
        assert sorted(materialized) == sorted([pending_asset["id"], missing_from_cos["id"]])
        assert set(ready.keys()) == {pending_asset["id"], missing_from_cos["id"]}
    finally:
        helper.close()
