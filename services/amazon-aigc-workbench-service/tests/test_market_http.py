import hashlib
import io
import zipfile
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from psycopg.types.json import Jsonb
from test_market_editor import BRIEF, TEXTS
from test_workflow import FACTS, LISTING

from amazon_aigc.api import create_app
from amazon_aigc.auth import new_session
from amazon_aigc.config import Settings


@pytest.mark.parametrize('cloud', [False, True])
def test_http_five_markets_confirm_deliver_review_and_exact_download(db, setup, tmp_path, monkeypatch, cloud):
    from test_asset_storage import FakeCos

    from amazon_aigc import asset_storage
    storage = tmp_path / 'assets'
    store = asset_storage.CosStore(storage, {'bucket': 'synthetic', 'prefix': 'assets/'}, FakeCos()) if cloud else None
    monkeypatch.setattr(asset_storage, 'store_for', lambda root: store)
    users, item, _ = setup
    with db.connection() as c:
        c.execute("UPDATE work_items SET site='ES',review_snapshot=%s WHERE id=%s", (Jsonb({"记录序号": "R-SYNTHETIC"}), item))
        tokens = {r: new_session(c,u["id"]) for r,u in users.items()}
    client = TestClient(create_app(Settings(database_url="postgresql://unused/test", storage_root=storage, sync_enabled=False), db))
    prefix = f"/api/items/{item}"
    def read():
        return client.get(prefix, headers={"Authorization": "Bearer "+tokens["operator"]}).json()
    def post(path, body, role="operator", key=None):
        r = client.post(path, headers={"Authorization": "Bearer "+tokens[role], "Idempotency-Key": key or str(uuid4())}, json=body)
        assert r.status_code == 200, r.text
        return r.json()
    r = client.put(prefix+"/document", headers={"Authorization":"Bearer "+tokens["operator"],"Idempotency-Key":str(uuid4())}, json={"revision":0,"section":"facts","body":FACTS,"confirm":True})
    assert r.status_code == 200
    d = post(prefix+"/editor-mode", {"revision":read()["document"]["revision"],"data":{"mode":"pan_eu"}})
    sites = d["item"]["editor_targets"]
    d = post(prefix+"/market-confirm", {"revision":d["document"]["revision"],"data":{"kind":"listing","targets":sites,"listings":{s:LISTING for s in sites},"acknowledged":True}})
    payload={"revision":d["document"]["revision"],"data":{"kind":"brief","targets":sites,"shared_brief":BRIEF,"image_texts":TEXTS,"acknowledged":True}}
    key=str(uuid4());d=post(prefix+"/market-confirm",payload,key=key);assert post(prefix+"/market-confirm",payload,key=key)==d
    task=d["tasks"][0]["id"]
    def action(a, role="artist", **data):
        t=next(t for t in read()["tasks"] if t["id"]==task)
        if data.get("site"):
            m=next(m for m in read()["task_markets"] if m["site"]==data["site"] and m["task_id"]==task)
            data["market_revision"]=m["revision"]
        return post(f"/api/artwork/{task}/{a}",{"revision":t["revision"],"data":data},role)
    action("claim");action("start")
    ids=[];original=[]
    for color in ("white","green"):
        buf=io.BytesIO();image=Image.new("RGB",(80,80),color) if color=="white" else Image.effect_noise((300,300),80).convert("RGB");image.save(buf,"PNG");blob=buf.getvalue();original.append(blob)
        r=client.post(prefix+"/assets/upload", headers={"Authorization":"Bearer "+tokens["artist"],"Idempotency-Key":str(uuid4())},files={"file":(color+".png",blob,"image/png")})
        assert r.status_code==200,r.text
        ids.append(r.json()["id"])
    # One pending language must not prevent the same artist uploading for another language.
    action("deliver",site=sites[0],asset_ids=ids)
    extra = io.BytesIO()
    Image.new("RGB", (80, 80), "blue").save(extra, "PNG")
    extra_blob = extra.getvalue()
    upload=client.post(prefix+"/assets/upload",headers={"Authorization":"Bearer "+tokens["artist"],"Idempotency-Key":str(uuid4())},files={"file":("next-language.png",extra_blob,"image/png")})
    assert upload.status_code==200,upload.text
    extra_id = upload.json()["id"]
    for site in sites:
        includes_extra = site == sites[1]
        site_ids = [*ids, extra_id] if includes_extra else ids
        site_originals = [*original, extra_blob] if includes_extra else original
        if site==sites[0]:
            d=read()
        else:
            action("save-delivery", site=site, asset_ids=site_ids, note="合成草稿")
            d = action("deliver", site=site)
        delivery=next(m["current_delivery_id"] for m in d["task_markets"] if m["site"]==site)
        assert next(row for row in d["deliveries"] if row["id"] == delivery)["asset_ids"] == site_ids
        d=action("review","operator",site=site,delivery_id=delivery,result="accepted")
        if cloud:
            # Every market ZIP must recover the original versions after cache/catalog loss.
            for path in storage.glob('uploads/*'):
                path.unlink()
            for path in store.index_root.glob('*.json'):
                path.unlink()
        response=client.get(f"/api/deliveries/{delivery}/download",headers={"Authorization":"Bearer "+tokens["operator"]})
        assert response.status_code==200
        assert response.headers['content-type'].startswith('application/zip')
        assert not list((storage.parent/'download-cache').glob('*.zip'))
        with zipfile.ZipFile(io.BytesIO(response.content)) as z:
            assert len(z.namelist()) == len(site_originals) and all('_'+site+'_' in name for name in z.namelist())
            assert [hashlib.sha256(z.read(name)).digest() for name in z.namelist()] == [hashlib.sha256(blob).digest() for blob in site_originals]
    assert d["tasks"][0]["state"]=="accepted"
    if cloud:
        for path in storage.glob('uploads/*'):
            path.unlink()
        store.client.corrupt = True
        response = client.get(f'/api/deliveries/{delivery}/download', headers={'Authorization': 'Bearer '+tokens['operator']})
        assert response.status_code == 503
        assert not list((storage.parent/'download-cache').glob('*.zip'))
