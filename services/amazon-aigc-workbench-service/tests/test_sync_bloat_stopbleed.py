from amazon_aigc.sync import _review_fingerprint, prune_expired_idempotency_keys


def test_review_fingerprint_ignores_volatile_fields_and_rotating_attachment_urls():
    base = {
        "record_id": "recSynthetic01",
        "记录序号": "SKU-0001",
        "选品SKU": "TEST-SKU-01",
        "中文品名": "折叠收纳盒",
        "目标站点": "US",
        "审核状态": "审核通过",
        "提交运营": [{"id": "ou_test1", "name": "运营甲"}],
        "运营小组": "一组",
        "1688货源": "https://detail.1688.com/offer/123456.html",
        "参考链接": "https://www.amazon.com/dp/B000000001",
        "产品图片": [
            {
                "file_token": "tok_img_1",
                "name": "main.jpg",
                "size": 12345,
                "type": "image/jpeg",
                "tmp_url": "https://open.feishu.cn/tmp?sig=old1",
                "url": "https://open.feishu.cn/url?sig=old1",
            }
        ],
        "无关动态范围字段": {"version": 1, "ts": 1000},
    }
    mutated_noise = {
        **base,
        "产品图片": [
            {
                **base["产品图片"][0],
                "tmp_url": "https://open.feishu.cn/tmp?sig=rotated2",
                "url": "https://open.feishu.cn/url?sig=rotated2",
            }
        ],
        "无关动态范围字段": {"version": 2, "ts": 2000},
        "额外只读公式": "changed",
    }
    assert _review_fingerprint(base) == _review_fingerprint(mutated_noise)


def test_review_fingerprint_changes_on_real_business_field_updates():
    base = {
        "record_id": "recSynthetic01",
        "记录序号": "SKU-0001",
        "选品SKU": "TEST-SKU-01",
        "中文品名": "折叠收纳盒",
        "目标站点": "US",
        "审核状态": "审核通过",
        "产品图片": [{"file_token": "tok_img_1", "name": "main.jpg", "size": 12345, "type": "image/jpeg"}],
    }
    assert _review_fingerprint(base) != _review_fingerprint({**base, "中文品名": "大号折叠收纳盒"})
    assert _review_fingerprint(base) != _review_fingerprint({**base, "1688链接": "https://detail.1688.com/offer/999.html"})
    assert _review_fingerprint(base) != _review_fingerprint(
        {**base, "产品图片": [{"file_token": "tok_img_2", "name": "main.jpg", "size": 12345, "type": "image/jpeg"}]}
    )


def test_prune_expired_idempotency_keys_executes_bounded_delete():
    calls = []

    class FakeResult:
        rowcount = 42

    class FakeConn:
        def execute(self, sql, params):
            calls.append((sql, params))
            return FakeResult()

    removed = prune_expired_idempotency_keys(FakeConn(), retention_days=14, batch_limit=2000)
    assert removed == 42
    assert len(calls) == 1
    assert "DELETE FROM idempotency_keys WHERE ctid IN" in calls[0][0]
    assert calls[0][1] == (14, 2000)
