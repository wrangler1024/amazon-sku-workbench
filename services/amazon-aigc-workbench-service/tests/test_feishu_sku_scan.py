import json

import httpx
import pytest

from amazon_aigc.config import Settings
from amazon_aigc.feishu import FeishuGateway, SkuScanError


@pytest.mark.parametrize("recovers", [True, False])
def test_sku_scan_retries_the_failed_page(monkeypatch, recovers):
    cursors = []
    monkeypatch.setattr("amazon_aigc.feishu.time.sleep", lambda _: None)

    def request(req):
        assert req.method == "POST" and req.url.path.endswith("/records/search")
        assert req.url.params["user_id_type"] == "union_id"
        body = json.loads(req.content)
        assert body["sort"][0] == {"field_name": "首次审核通过时间", "desc": True}
        assert body["automatic_fields"] is True
        cursor = req.url.params.get("page_token")
        cursors.append(cursor)
        if cursor and (not recovers or cursors.count(cursor) == 1):
            raise httpx.ReadTimeout("synthetic timeout", request=req)
        record = {
            "record_id": "recSecond" if cursor else "recFirst",
            "fields": {"审核状态": "审核通过"},
            "created_by": {"id": "on_example"},
        }
        return httpx.Response(
            200, json={"code": 0, "data": {"items": [record], "has_more": not cursor, "page_token": "page-2"}}
        )

    with httpx.Client(transport=httpx.MockTransport(request)) as client:
        gateway = FeishuGateway(Settings(database_url="postgresql://localhost/test", feishu_mode="openapi"), client)
        gateway.token, gateway.expires = "synthetic", float("inf")
        pages = gateway.sku_record_pages()
        assert next(pages)[0] == {"record_id": "recFirst", "审核状态": "审核通过", "创建人": {"id": "on_example"}}
        if recovers:
            assert [page[0]["record_id"] for page in pages] == ["recSecond"]
            assert cursors == [None, "page-2", "page-2"]
        else:
            with pytest.raises(SkuScanError, match="ReadTimeout"):
                next(pages)
            assert cursors == [None, "page-2", "page-2", "page-2"]


@pytest.mark.parametrize("total", [2, 3])
def test_sku_scan_commits_distinct_rows_when_pagination_shifts(total):
    def request(req):
        records = ["recRepeated", "recNext"] if req.url.params.get("page_token") else ["recRepeated"]
        return httpx.Response(200, json={"code": 0, "data": {
            "items": [{"record_id": record, "fields": {}} for record in records],
            "has_more": len(records) == 1, "page_token": "next", "total": total,
        }})

    with httpx.Client(transport=httpx.MockTransport(request)) as client:
        gateway = FeishuGateway(Settings(database_url="postgresql://localhost/test", feishu_mode="openapi"), client)
        gateway.token, gateway.expires = "synthetic", float("inf")
        pages = gateway.sku_record_pages()
        assert next(pages) == [{"record_id": "recRepeated"}]
        assert next(pages) == [{"record_id": "recNext"}]
        if total == 2:
            assert not list(pages)
        else:
            with pytest.raises(SkuScanError, match="changed while paging"):
                next(pages)
