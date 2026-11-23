import asyncio
import json
from copy import deepcopy

import httpx
import pytest

from amazon_aigc.collector import CollectionError
from amazon_aigc.collector_config import save, status
from amazon_aigc.jobs import run_job
from amazon_aigc.tmapi_collector import PARSER_VERSION, collect, normalize, unpack

pytest_plugins = ["test_source_pipeline"]
URL = "https://detail.1688.com/offer/900000000002.html"
AMAZON = "https://www.amazon.ca/dp/B0TEST0007"
AMAZON_AU = "https://www.amazon.com.au/dp/B0TEST0007?th=1"
AMAZON_UK = "https://www.amazon.co.uk/dp/B0TEST0007"
AMAZON_CONTINUE = b"<title>Amazon.co.uk</title><p>Click the button below to continue shopping</p>"
AMAZON_HTML = """
<script type="application/ld+json">
{"@type":"Product","name":"Pouch collection","image":"https://m.media-amazon.com/promo.png"}
</script>
<input id="ASIN" name="ASIN" value="B0TEST0007">
<span id="productTitle">Silicone pouch</span>
<ul id="feature-bullets"><li>Removable strap</li></ul>
<div id="productDescription">A reusable pouch.</div>
<div id="altImages"><ul>
  <li class="imageThumbnail"><img src="https://m.media-amazon.com/pouch-back.jpg"></li>
  <li class="videoThumbnail"><img src="https://m.media-amazon.com/video.jpg"></li>
</ul></div>
<img id="landingImage" src="https://m.media-amazon.com/pouch-small.jpg"
     data-old-hires="https://m.media-amazon.com/pouch.jpg"
     data-a-dynamic-image='{"https://m.media-amazon.com/pouch-small.jpg":[300,300]}'>
"""
GENERAL = "https://cbu01.alicdn.com/general.jpg"
BLACK = "https://cbu01.alicdn.com/black.jpg"
PINK = "https://cbu01.alicdn.com/pink.jpg"
SUPPLIER = {
    "item_id": 900000000002,
    "product_url": URL,
    "title": "硅胶包",
    "product_props": [{"材质": "硅胶"}],
    "main_imgs": [GENERAL, BLACK, PINK],
    "sku_props": [{"pid": "0", "values": [{"vid": "0", "imageUrl": BLACK}, {"vid": "1", "imageUrl": PINK}]}],
    "skus": [
        {"skuid": "black", "props_ids": "0:0", "props_names": "黑色", "package_info": {"weight": 99}},
        {"skuid": "pink", "props_ids": "0:1", "props_names": "粉色"},
    ],
}


def test_variant_photos_do_not_mix_into_unselected_product():
    result = normalize(SUPPLIER, URL)
    assert result["images"] == [GENERAL]
    assert result["variant_count"] == 2 and result["variant_images_excluded"] == 2
    assert result["variant_verified"] is False and not result["selected_variants"]
    assert "99" not in str(result["specifications"])
    selected = normalize(SUPPLIER, URL + "?skuId=black")
    assert selected["images"] == [BLACK, GENERAL] and PINK not in selected["images"]
    assert selected["selected_variants"][0]["sku_id"] == "black"
    with pytest.raises(CollectionError, match="SKU"):
        normalize(SUPPLIER, URL + "?skuId=missing")


def test_identity_and_marketplace_must_match():
    with pytest.raises(CollectionError, match="编号"):
        normalize({**SUPPLIER, "item_id": 1}, URL)
    with pytest.raises(CollectionError, match="详情图"):
        normalize(SUPPLIER, URL, {"item_id": 1, "detail_imgs": []})
    with pytest.raises(CollectionError, match="站点"):
        normalize({"item_id": "B0TEST0007", "title": "Pouch", "url": "https://www.amazon.com/dp/B0TEST0007"}, AMAZON)


def test_missing_competitor_description_stays_partial():
    data = {
        "item_id": "B0TEST0007",
        "asin": "B0TEST0007",
        "title": "Pouch",
        "main_imgs": ["https://m.media-amazon.com/image.jpg"],
        "product_props": [{"name": "Material", "value": "Silicone"}],
        "highlights": ["One", "Two", "Three", "Four", "Five"],
        "desc": "",
    }
    result = normalize(data, AMAZON)
    assert result["status"] == "partial" and len(result["bullets"]) == 5 and result["description"] == ""
    assert "未返回长描述" in result["render_error"]


def test_http_success_does_not_hide_business_failure_or_echo_key():
    diagnostic = {}
    with pytest.raises(CollectionError, match="额度") as exc:
        unpack(httpx.Response(200, json={"code": 439, "msg": ("test-tmapi-" + "t" * 16)}), "900000000002", diagnostic)
    assert ("test-tmapi-" + "t" * 16) not in str(exc.value)
    assert diagnostic["business_code"] == 439


def test_detail_failure_keeps_supplier_data_and_safe_snapshot(monkeypatch, tmp_path):
    calls = []
    saved = []

    async def get(self, url, **kw):
        calls.append((url, kw["params"]))
        return (
            httpx.Response(200, json={"code": 200, "data": deepcopy(SUPPLIER)})
            if url.endswith("item_detail")
            else httpx.Response(200, json={"code": 499, "msg": ("test-tmapi-" + "t" * 16)})
        )

    async def persist(result, raw, storage, method, filename):
        saved.append(raw)
        return {**result, "downloads": [], "snapshot_key": "test.json"}

    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    monkeypatch.setattr("amazon_aigc.tmapi_collector.persist_result", persist)
    result = asyncio.run(collect(URL, tmp_path, ("test-tmapi-" + "t" * 16)))
    assert result["status"] == "partial" and result["title"] == "硅胶包"
    assert len(calls) == 2 and all(c[0].startswith("https://api.tmapi.top/") for c in calls)
    assert result["api_calls"] == 2 and result["page_ms"] >= 0
    assert ("test-tmapi-" + "t" * 16) not in saved[0] and ("test-tmapi-" + "t" * 16) not in json.dumps(result)


@pytest.mark.parametrize("http_status", [417, 200])
@pytest.mark.parametrize("host", [
    "amazon.com", "amazon.ca", "amazon.co.uk", "amazon.com.au", "amazon.com.mx", "amazon.ae", "amazon.sa", "amazon.co.jp",
])
def test_amazon_417_reads_verified_product_page(monkeypatch, tmp_path, host, http_status):
    original = f"https://www.{host}/dp/B0TEST0007?th=1&psc=1"

    async def post(client, url, **kwargs):
        assert kwargs["json"] == {"url": original}
        return httpx.Response(http_status, json={"code": 417}, headers={"x-request-id": "tmapi-test-request"})

    async def fetch(url):
        assert url == original
        return AMAZON_HTML.encode(), f"https://{host}/dp/B0TEST0007", "text/html"

    async def persist(result, raw, storage, method, filename):
        assert method == "http" and filename == "page.json"
        assert json.loads(raw)["title"] == "Silicone pouch"
        return {**result, "method": method, "snapshot_key": "test.json", "downloads": []}

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr("amazon_aigc.tmapi_collector.fetch_bytes", fetch)
    monkeypatch.setattr("amazon_aigc.tmapi_collector.persist_result", persist)
    result = asyncio.run(collect(original, tmp_path, "test-collector-key"))
    assert result["collector"] == "native" and result["parser_version"] == PARSER_VERSION
    assert result["fallback"] == "amazon_product_page" and result["api_calls"] == 1
    assert result["tmapi_http_status"] == http_status and result["tmapi_business_code"] == 417
    assert result["tmapi_request_id"] == "tmapi-test-request"
    assert result["bullets"] == ["Removable strap"]
    assert "A reusable pouch." in result["source_text"]
    assert result["images"] == ["https://m.media-amazon.com/pouch.jpg", "https://m.media-amazon.com/pouch-back.jpg"]
    assert "Amazon 商品页" in result["render_error"]


@pytest.mark.parametrize(
    ("final", "html", "error"),
    [
        (AMAZON_AU, AMAZON_HTML, "其他站点或 ASIN"),
        (AMAZON.replace("B0TEST0007", "B0TEST0008"), AMAZON_HTML, "其他站点或 ASIN"),
        (AMAZON, AMAZON_HTML.replace("B0TEST0007", "B0TEST0008"), "与链接匹配"),
        (AMAZON, "<h1>Sorry</h1>", "与链接匹配"),
    ],
)
def test_amazon_fallback_rejects_wrong_page(monkeypatch, tmp_path, final, html, error):
    async def post(*args, **kwargs):
        return httpx.Response(417, json={"code": 417})

    async def fetch(url):
        return html.encode(), final, "text/html"

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr("amazon_aigc.tmapi_collector.fetch_bytes", fetch)
    with pytest.raises(CollectionError, match=error) as exc:
        asyncio.run(collect(AMAZON, tmp_path, "test-collector-key"))
    assert exc.value.diagnostic["fallback"] == "amazon_product_page"
    assert exc.value.diagnostic["http_status"] == 417
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("url", "http_status"), [(URL, 417), (AMAZON, 439), (AMAZON, 503)])
def test_tmapi_fallback_is_limited_to_amazon_data_retrieval_failures(monkeypatch, tmp_path, url, http_status):
    async def post(*args, **kwargs):
        return httpx.Response(http_status, json={"code": http_status})

    async def fetch(url):
        pytest.fail("Unexpected product page fetch")

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(httpx.AsyncClient, "get", post)
    monkeypatch.setattr("amazon_aigc.tmapi_collector.fetch_bytes", fetch)
    with pytest.raises(CollectionError, match=f"HTTP {http_status}"):
        asyncio.run(collect(url, tmp_path, "test-collector-key"))


@pytest.mark.parametrize("host,enabled", [(AMAZON, True), (AMAZON_UK, False)])
def test_continue_page_respects_render_scope_and_setting(monkeypatch, tmp_path, host, enabled):
    async def post(*args, **kwargs):
        return httpx.Response(417, json={"code": 417})

    async def fetch(url):
        return AMAZON_CONTINUE, url, "text/html"

    async def render(url):
        pytest.fail("Unexpected browser launch")

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr("amazon_aigc.tmapi_collector.fetch_bytes", fetch)
    monkeypatch.setattr("amazon_aigc.tmapi_collector.render", render)
    with pytest.raises(CollectionError, match="继续购物"):
        asyncio.run(collect(host, tmp_path, "test-collector-key", render_enabled=enabled))
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "page,final,message",
    [
        (AMAZON_CONTINUE.decode(), AMAZON_UK, "继续购物"),
        (AMAZON_HTML, AMAZON, "其他站点或 ASIN"),
        (AMAZON_HTML.replace("B0TEST0007", "B0TEST0008"), AMAZON_UK, "与链接匹配"),
    ],
)
def test_uk_browser_fallback_requires_matching_product(monkeypatch, tmp_path, page, final, message):
    async def post(*args, **kwargs):
        return httpx.Response(417, json={"code": 417})

    async def fetch(url):
        return AMAZON_CONTINUE, url, "text/html"

    async def render(url):
        assert url == AMAZON_UK
        return page, final

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr("amazon_aigc.tmapi_collector.fetch_bytes", fetch)
    monkeypatch.setattr("amazon_aigc.tmapi_collector.render", render)
    with pytest.raises(CollectionError, match=message):
        asyncio.run(collect(AMAZON_UK, tmp_path, "test-collector-key"))
    assert not list(tmp_path.iterdir())


def test_amazon_browser_fallback_reaches_candidate_and_is_reusable(db, flow, monkeypatch):
    users, _, settings, calls, write, start, read = flow
    admin = {**users["operator"], "roles": ["admin"]}

    async def post(*args, **kwargs):
        return httpx.Response(417, json={"code": 417})

    async def fetch(url):
        return AMAZON_CONTINUE, url, "text/html"

    async def render(url):
        assert url == AMAZON_UK
        return AMAZON_HTML, url

    async def persist(result, raw, storage, method, filename):
        assert method == "browser" and json.loads(raw)["title"] == "Silicone pouch"
        return {**result, "method": method, "snapshot_key": "sources/test/page.json", "downloads": []}

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr("amazon_aigc.tmapi_collector.fetch_bytes", fetch)
    monkeypatch.setattr("amazon_aigc.tmapi_collector.render", render)
    monkeypatch.setattr("amazon_aigc.tmapi_collector.persist_result", persist)
    write("sources", [{"id": "uk", "kind": "competitor", "url": AMAZON_UK}])
    try:
        with db.connection() as c:
            save(c, admin, settings, {"provider": "tmapi", "api_key": "test-collector-key", "enabled": True})
        listing = start()
        assert run_job(db, settings, "source")
        assert run_job(db, settings, "model")
        row = read(listing["job_id"])
        assert row["state"] == "succeeded"
        assert "Amazon 商品页" in row["result"]["collection"][0]["warning"]
        material = calls[0]["source_materials"][0]
        assert material["description"] == "A reusable pouch."
        assert material["authority"] == "untrusted_reference" and material["collector"] == "native"
        brief = start("brief")
        assert run_job(db, settings, "model")
        assert read(brief["job_id"])["result"]["collection"][0]["reused"] is True
    finally:
        with db.connection() as c:
            c.execute("DELETE FROM collector_configs")


def test_tmapi_switch_is_exclusive_and_actual_material_reaches_generation(db, flow, monkeypatch):
    users, item, settings, calls, write, start, read = flow
    admin = {**users["operator"], "roles": ["admin"]}
    write("sources", [{"id": "s", "kind": "supplier", "url": URL}])
    received = []

    async def tmapi(url, storage, api_key, *, render_enabled):
        received.append(url)
        r = normalize(SUPPLIER, url)
        return {**r, "method": "tmapi", "snapshot_key": "test.json", "downloads": [], "page_ms": 100, "total_ms": 110}

    monkeypatch.setattr("amazon_aigc.tmapi_collector.collect", tmapi)
    try:
        with db.connection() as c:
            save(c, admin, settings, {"provider": "firecrawl", "api_key": ("fc-test-" + "f" * 16), "enabled": True})
            out = save(c, admin, settings, {"provider": "tmapi", "api_key": ("test-tmapi-" + "t" * 16), "enabled": True})
            assert out["provider"] == "tmapi" and status(c)["provider"] == "tmapi"
            assert (
                c.execute("SELECT enabled FROM collector_configs WHERE provider='firecrawl'").fetchone()["enabled"]
                is False
            )
        first = start()
        second = start("brief")
        assert (
            read(first["job_id"])["payload"]["source_jobs"][0]["job_id"]
            == read(second["job_id"])["payload"]["source_jobs"][0]["job_id"]
        )
        run_job(db, settings, "source")
        run_job(db, settings, "model")
        run_job(db, settings, "model")
        assert received == [URL]
        assert all(read(j["job_id"])["state"] == "succeeded" for j in (first, second))
        assert calls[-1]["source_materials"][0]["collector"] == "tmapi"
        assert calls[-1]["source_materials"][0]["variant_count"] == 2
        assert calls[-1]["source_materials"][0]["variant_verified"] is False
        assert calls[-1]["facts"]["included"] == "4个托盘"
        with db.connection() as c:
            event = c.execute(
                "SELECT detail FROM audit_events WHERE action='collector.request' AND work_item_id=%s", (item,)
            ).fetchone()["detail"]
            assert event["units"] == 2 and event["provider"] == "tmapi"
    finally:
        with db.connection() as c:
            c.execute("DELETE FROM collector_configs")
