import asyncio
import gc
import hashlib
import io
import zipfile
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from amazon_aigc.api import _DownloadResponse, create_app
from amazon_aigc.auth import new_session
from amazon_aigc.config import Settings
from amazon_aigc.feishu import FeishuGateway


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

    def read_record(self, rid):
        assert rid == record_id
        request = httpx.Request("GET", "https://example.test/records/sensitive-url")
        httpx.Response(400, request=request, json={
            "code": 1254001, "msg": "sensitive-origin-message", "error": {"log_id": "synthetic-request-id"},
        }).raise_for_status()

    monkeypatch.setattr(FeishuGateway, "record", read_record)
    route = f"/api/deliveries/{delivery}/download"
    error = client.get(route, headers=headers)
    assert error.status_code == 503
    assert error.headers["Access-Control-Allow-Origin"] == settings.base_parent_origin
    assert error.json() == {"detail": "历史成品图暂时无法读取，请稍后重试"}
    assert not list((tmp_path / "download-cache").iterdir())
    assert f"stage=record record_id={record_id} asset_id={legacy}" in caplog.text
    assert "upstream_status=400 feishu_code=1254001 feishu_request_id=synthetic-request-id" in caplog.text
    assert "sensitive-" not in caplog.text and "sensitive-" not in error.text

    monkeypatch.setattr(FeishuGateway, "record", lambda self, rid: {"成品图": [attachment]})
    monkeypatch.setattr(FeishuGateway, "product_image", lambda self, a, **kwargs: second)
    response = client.get(route, headers=headers)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
        assert [name.rsplit("/", 1)[-1] for name in names] == ["01_cached.png", "02_historical.png"]
        assert [archive.read(name) for name in names] == [first, second]
    assert not list((tmp_path / "download-cache").iterdir())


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
