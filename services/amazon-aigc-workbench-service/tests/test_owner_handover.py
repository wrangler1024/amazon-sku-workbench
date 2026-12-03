from types import SimpleNamespace
from uuid import uuid4

import pytest

from amazon_aigc.sync import import_records, owner_handover_identity_provider


@pytest.fixture(autouse=True)
def clean_handover(db):
    with db.connection() as c:
        c.execute("DELETE FROM owner_handover_logs")
        c.execute("DELETE FROM source_owner_state")
    yield
    with db.connection() as c:
        c.execute("DELETE FROM owner_handover_logs")
        c.execute("DELETE FROM source_owner_state")


class Gateway:
    def __init__(self, settings, rows, personnel):
        self.s = settings
        self.rows = rows
        self.personnel = personnel
        self.logs = {}
        self.updated = {}

    def records(self, table_id, fields=None):
        if table_id == self.s.sku_table_id:
            return self.rows
        if table_id == self.s.personnel_table_id:
            return self.personnel
        if table_id == self.s.handover_log_table_id:
            return list(self.logs.values())
        raise AssertionError(table_id)

    def update(self, record_id, fields):
        self.updated[record_id] = fields
        row = next(r for r in self.rows if r["record_id"] == record_id)
        row.update(fields)

    def record(self, record_id):
        return next(r for r in self.rows if r["record_id"] == record_id)

    def create_handover_log(self, fields):
        record_id = "log-" + str(len(self.logs) + 1)
        self.logs[record_id] = {"record_id": record_id, **fields}
        return record_id

    def update_handover_log(self, record_id, fields):
        self.logs[record_id].update(fields)


def settings(tmp_path):
    return SimpleNamespace(
        tenant="test",
        environment="test",
        base_id="test-base",
        sku_table_id="tblSKU",
        personnel_table_id="tblPeople",
        handover_log_table_id="tblLogs",
        feishu_mode="openapi",
        storage_root=tmp_path,
    )


def add_identity(c, user, open_id, union_id):
    c.execute(
        "INSERT INTO external_identities(provider,tenant,subject,user_id) VALUES('feishu','test',%s,%s)",
        (open_id, user["id"]),
    )
    c.execute(
        "INSERT INTO external_identities(provider,tenant,subject,user_id) VALUES('feishu_union','test',%s,%s)",
        (union_id, user["id"]),
    )


def row(record_id, owner, submitter_id, creator=None, status="审核通过"):
    return {
        "record_id": record_id,
        "选品SKU": "OWNER-TEST-1",
        "中文品名": "合成负责人交接测试",
        "目标站点": ["US"],
        "审核状态": [status],
        "提交运营": [{"id": owner, "name": "测试运营"}],
        "提交运营ID": submitter_id,
        "创建人": [{"id": creator or owner, "name": "测试运营"}],
        "运营小组": ["一部一组"],
        "审批小组": ["一部一组"],
    }


def personnel(subject, role="一部二组运营", enabled=True):
    return [
        {
            "成员": [{"id": subject, "name": "新运营"}],
            "角色": [role],
            "启用状态": enabled,
            "生效日期": "2026-01-01T00:00:00+08:00",
        }
    ]


def prepare(db, setup):
    users, item, _ = setup
    suffix = item.hex[:12]
    record_id = "rec-" + suffix
    old_open, old_union = "ou_old_" + suffix, "on_old_" + suffix
    new_open, new_union = "ou_new_" + suffix, "on_new_" + suffix
    with db.connection() as c:
        c.execute("DELETE FROM owner_handover_logs")
        c.execute("DELETE FROM source_owner_state")
        add_identity(c, users["operator"], old_open, old_union)
        add_identity(c, users["other"], new_open, new_union)
        c.execute(
            "INSERT INTO external_bindings(provider,tenant,environment,base_id,table_id,record_id,work_item_id) "
            "VALUES('feishu','test','test','test-base','tblSKU',%s,%s)",
            (record_id, item),
        )
        c.execute(
            "UPDATE users SET groups='{\"一部二组\"}', roles='{operator}', active=true, internal=true WHERE id=%s",
            (users["other"]["id"],),
        )
    return users, item, record_id, old_open, old_union, new_open, new_union


def test_owner_change_fills_base_fields_and_logs_success(db, setup, tmp_path):
    users, item, record_id, old_open, old_union, new_open, new_union = prepare(db, setup)
    gateway = Gateway(
        settings(tmp_path),
        [
            row(record_id, old_union, old_open),
            row("rec-map-" + item.hex[:12], new_union, new_open, creator=new_union, status="草稿"),
        ],
        personnel(new_union),
    )
    first = import_records(db, gateway)
    assert first["owner_handovers"]["processed"] == 0

    gateway.rows[0].update({"提交运营": [{"id": new_union, "name": "新运营"}]})
    result = import_records(db, gateway)
    assert result["owner_handovers"] == {"processed": 1, "succeeded": 1, "failed": 0}
    assert gateway.updated[record_id] == {
        "提交运营ID": new_open,
        "运营小组": "一部二组",
        "审批小组": "一部二组",
    }
    with db.connection() as c:
        work = c.execute("SELECT owner_id,group_name FROM work_items WHERE id=%s", (item,)).fetchone()
        log = c.execute("SELECT * FROM owner_handover_logs WHERE record_id=%s", (record_id,)).fetchone()
    assert work["owner_id"] == users["other"]["id"]
    assert work["group_name"] == "一部二组"
    assert log["state"] == "succeeded"
    assert log["base_state"] == "succeeded"
    assert log["workbench_state"] == "succeeded"
    assert gateway.logs["log-1"]["交接状态"] == "成功"

    assert import_records(db, gateway)["owner_handovers"]["processed"] == 0
    with db.connection() as c:
        assert c.execute("SELECT count(*) n FROM owner_handover_logs").fetchone()["n"] == 1


def test_owner_change_failure_is_recorded_and_keeps_workbench_owner(db, setup, tmp_path):
    users, item, record_id, old_open, old_union, _new_open, new_union = prepare(db, setup)
    gateway = Gateway(
        settings(tmp_path),
        [
            row(record_id, old_union, old_open),
            row("rec-map-" + item.hex[:12], new_union, _new_open, creator=new_union, status="草稿"),
        ],
        personnel(new_union),
    )
    import_records(db, gateway)
    gateway.rows[0].update({"提交运营": [{"id": "on_missing_" + item.hex[:12], "name": "未配置运营"}]})

    result = import_records(db, gateway)
    assert result["owner_handovers"] == {"processed": 1, "succeeded": 0, "failed": 1}
    with db.connection() as c:
        work = c.execute("SELECT owner_id FROM work_items WHERE id=%s", (item,)).fetchone()
        log = c.execute("SELECT * FROM owner_handover_logs WHERE record_id=%s", (record_id,)).fetchone()
    assert work["owner_id"] == users["operator"]["id"]
    assert log["state"] == "failed"
    assert log["workbench_state"] == "failed"
    assert "未同步" in log["error"]
    assert gateway.logs["log-1"]["交接状态"] == "失败"


def test_owner_change_with_active_unconfigured_user_keeps_workbench_owner(db, setup, tmp_path):
    users, item, record_id, old_open, old_union, _new_open, new_union = prepare(db, setup)
    gateway = Gateway(
        settings(tmp_path),
        [
            row(record_id, old_union, old_open),
            row("rec-map-" + item.hex[:12], new_union, _new_open, creator=new_union, status="草稿"),
        ],
        [],
    )
    import_records(db, gateway)
    gateway.rows[0].update({"提交运营": [{"id": new_union, "name": "新运营"}]})

    result = import_records(db, gateway)
    assert result["owner_handovers"] == {"processed": 1, "succeeded": 0, "failed": 1}
    with db.connection() as c:
        work = c.execute("SELECT owner_id FROM work_items WHERE id=%s", (item,)).fetchone()
        log = c.execute("SELECT * FROM owner_handover_logs WHERE record_id=%s", (record_id,)).fetchone()
    assert work["owner_id"] == users["operator"]["id"]
    assert log["state"] == "failed"
    assert "插件人员权限配置" in log["error"]
    assert gateway.logs["log-1"]["交接状态"] == "失败"


def test_owner_change_base_write_failure_keeps_workbench_owner(db, setup, tmp_path):
    users, item, record_id, old_open, old_union, _new_open, new_union = prepare(db, setup)
    gateway = Gateway(
        settings(tmp_path),
        [
            row(record_id, old_union, old_open),
            row("rec-map-" + item.hex[:12], new_union, _new_open, creator=new_union, status="草稿"),
        ],
        personnel(new_union),
    )
    import_records(db, gateway)
    gateway.rows[0].update({"提交运营": [{"id": new_union, "name": "新运营"}]})

    def fail_update(record_id, fields):
        raise RuntimeError("synthetic Base write failure")

    gateway.update = fail_update
    result = import_records(db, gateway)
    assert result["owner_handovers"] == {"processed": 1, "succeeded": 0, "failed": 1}
    with db.connection() as c:
        work = c.execute("SELECT owner_id FROM work_items WHERE id=%s", (item,)).fetchone()
        log = c.execute("SELECT * FROM owner_handover_logs WHERE record_id=%s", (record_id,)).fetchone()
    assert work["owner_id"] == users["operator"]["id"]
    assert log["state"] == "failed"
    assert log["base_state"] == "failed"
    assert "synthetic Base write failure" in log["error"]


def test_owner_change_without_base_app_mapping_fails_closed(db, setup, tmp_path):
    users, item, record_id, old_open, old_union, _new_open, new_union = prepare(db, setup)
    gateway = Gateway(
        settings(tmp_path),
        [row(record_id, old_union, old_open)],
        personnel(new_union),
    )
    import_records(db, gateway)
    gateway.rows[0].update({"提交运营": [{"id": new_union, "name": "新运营"}]})

    result = import_records(db, gateway)
    assert result["owner_handovers"] == {"processed": 1, "succeeded": 0, "failed": 1}
    with db.connection() as c:
        work = c.execute("SELECT owner_id FROM work_items WHERE id=%s", (item,)).fetchone()
        log = c.execute("SELECT * FROM owner_handover_logs WHERE record_id=%s", (record_id,)).fetchone()
    assert work["owner_id"] == users["operator"]["id"]
    assert "Base应用身份映射" in log["error"]


def test_transferred_record_is_not_evidence_for_its_creator():
    from amazon_aigc.sync import _submitter_id_directory

    original = row("rec-original", "on_first", "ou_first")
    original["创建人"] = original["创建人"][0]
    handed_over = row("rec-handover", "on_second", "ou_second", creator="on_first")
    self_owned = row("rec-self", "on_second", "ou_second")
    assert _submitter_id_directory([original, handed_over, self_owned]) == {
        "on_first": "ou_first", "on_second": "ou_second"
    }
    ambiguous = row("rec-ambiguous", "on_third", "ou_second")
    assert _submitter_id_directory([original, self_owned, ambiguous]) == {"on_first": "ou_first"}


def test_earlier_page_commits_before_later_page_times_out(db, setup, tmp_path):
    from amazon_aigc.feishu import SkuScanError
    from amazon_aigc.workbench_query import workbench_page

    users, item, record_id, old_open, old_union, _, new_union = prepare(db, setup)
    original = row(record_id, old_union, old_open)
    gateway = Gateway(settings(tmp_path), [original], personnel(new_union))
    import_records(db, gateway)
    original["提交运营"] = [{"id": new_union, "name": "新运营"}]
    assert import_records(db, gateway)["owner_handovers"]["failed"] == 1

    new_id = "rec-new-" + item.hex[:12]
    new_record = row(new_id, old_union, old_open)
    new_record["选品SKU"] = "PAGED-IMPORT-SKU"

    def interrupted_pages():
        yield [new_record]
        with db.connection() as c:
            assert c.execute(
                "SELECT 1 FROM external_bindings b JOIN content_documents d USING(work_item_id) WHERE b.record_id=%s",
                (new_id,),
            ).fetchone()
            result = workbench_page(c, users["operator"], tab="facts", q="PAGED-IMPORT-SKU")
            assert result["total"] == 1 and result["items"][0]["code"] == "PAGED-IMPORT-SKU"
        raise SkuScanError("synthetic late page timeout")

    first = import_records(db, gateway, pages=interrupted_pages())
    second = import_records(db, gateway, pages=interrupted_pages())
    assert not first["complete"] and first["read"] == 1 and first["created"] == 1
    assert second["created"] == 0 and second["owner_handovers"]["processed"] == 0
    with db.connection() as c:
        log = c.execute("SELECT state,attempts FROM owner_handover_logs WHERE record_id=%s", (record_id,)).fetchone()
    assert log == {"state": "failed", "attempts": 1}


def test_failed_handover_keeps_owner_until_confirmed_base_readback(db, setup, tmp_path):
    users, item, record_id, old_open, old_union, new_open, new_union = prepare(db, setup)
    original = row(record_id, old_union, old_open)
    gateway = Gateway(settings(tmp_path), [original], personnel(new_union))
    import_records(db, gateway)

    original["提交运营"] = [{"id": new_union}]
    for _ in range(2):
        assert import_records(db, gateway)["owner_handovers"]["failed"] == 1
        with db.connection() as c:
            assert c.execute("SELECT owner_id FROM work_items WHERE id=%s", (item,)).fetchone()["owner_id"] == users["operator"]["id"]

    proof = row("rec-proof", new_union, new_open, status="草稿")
    proof["创建人"] = proof["创建人"][0]
    gateway.rows.append(proof)
    original.update({"提交运营ID": new_open, "运营小组": ["一部二组"], "审批小组": ["一部二组"]})
    assert import_records(db, gateway, pages=[[proof]])["owner_handovers"]["succeeded"] == 1
    assert not gateway.updated
    assert gateway.logs["log-1"]["交接状态"] == "成功"
    with db.connection() as c:
        assert c.execute("SELECT owner_id FROM work_items WHERE id=%s", (item,)).fetchone()["owner_id"] == users["other"]["id"]


def test_reviewed_identity_can_resolve_ambiguous_rows_and_preserves_current_permissions(db, setup, tmp_path):
    users, item, record_id, old_open, old_union, new_open, new_union = prepare(db, setup)
    original = row(record_id, old_union, old_open)
    gateway = Gateway(settings(tmp_path), [
        original,
        row("rec-proof-a", new_union, new_open, status="草稿"),
        row("rec-proof-b", new_union, "ou_different", status="草稿"),
    ], personnel(new_union))
    import_records(db, gateway)
    original["提交运营"] = [{"id": new_union, "name": "新运营"}]
    with db.connection() as c:
        c.execute("INSERT INTO external_identities(provider,tenant,subject,user_id) VALUES(%s,%s,%s,%s)",
                  (owner_handover_identity_provider(gateway), gateway.s.tenant, new_open, users["other"]["id"]))
    gateway.personnel = personnel(new_union, enabled=False)
    assert import_records(db, gateway)["owner_handovers"]["failed"] == 1
    with db.connection() as c:
        assert c.execute("SELECT owner_id FROM work_items WHERE id=%s", (item,)).fetchone()["owner_id"] == users["operator"]["id"]
    gateway.personnel = personnel(new_union)
    assert import_records(db, gateway)["owner_handovers"]["succeeded"] == 1
    assert gateway.updated[record_id]["提交运营ID"] == new_open


def test_new_handover_is_not_blocked_by_twenty_old_failed_records(db, setup, tmp_path):
    users, item, record_id, old_open, old_union, new_open, new_union = prepare(db, setup)
    original = row(record_id, old_union, old_open)
    missed = [row("rec-missed-" + str(i), "on_unmapped", "ou_unmapped", creator=old_union, status="草稿")
              for i in range(20)]
    gateway = Gateway(settings(tmp_path), [original, row("rec-valid", new_union, new_open, status="草稿"), *missed],
                      personnel(new_union))
    import_records(db, gateway)
    with db.connection() as c:
        for r in missed:
            c.execute("""INSERT INTO owner_handover_logs(id,batch_id,change_key,base_id,table_id,record_id,
                new_owner_subject,new_owner_name,state,attempts,created_at)
                VALUES(%s,%s,%s,%s,%s,%s,'on_unmapped','synthetic','failed',1,now()-interval '1 day')""",
                (uuid4(),uuid4(),r["record_id"],gateway.s.base_id,gateway.s.sku_table_id,r["record_id"]))
    original["提交运营"] = [{"id": new_union}]
    result = import_records(db, gateway)
    assert result["owner_handovers"] == {"processed": 20, "succeeded": 1, "failed": 19}
    with db.connection() as c:
        work = c.execute("SELECT owner_id FROM work_items WHERE id=%s", (item,)).fetchone()
    assert work["owner_id"] == users["other"]["id"]


def test_handover_updates_linked_history_without_creating_tasks_for_unlinked_history(db, setup, tmp_path):
    users, item, record_id, old_open, old_union, new_open, new_union = prepare(db, setup)
    unlinked_id = "rec-unlinked-history"
    records = [row(record_id, old_union, old_open), row(unlinked_id, old_union, old_open)]
    gateway = Gateway(settings(tmp_path), [*records, row("rec-new-proof", new_union, new_open, status="草稿")],
                      personnel(new_union))
    with db.connection() as c:
        for rid, work in ((record_id, item), (unlinked_id, None)):
            c.execute("""INSERT INTO legacy_migration_records(base_id,table_id,record_id,cohort,fingerprint,snapshot,work_item_id)
                VALUES(%s,%s,%s,'history','example','{}',%s)""", (gateway.s.base_id, gateway.s.sku_table_id, rid, work))
    assert import_records(db, gateway)["created"] == 0
    for r in records:
        r["提交运营"] = [{"id": new_union}]
    result = import_records(db, gateway)
    assert result["created"] == 0
    assert result["owner_handovers"] == {"processed": 2, "succeeded": 2, "failed": 0}
    with db.connection() as c:
        logs = {r["record_id"]: r["workbench_state"] for r in c.execute(
            "SELECT record_id,workbench_state FROM owner_handover_logs"
        ).fetchall()}
        assert logs == {record_id: "succeeded", unlinked_id: "not_applicable"}
        assert c.execute("SELECT owner_id FROM work_items WHERE id=%s", (item,)).fetchone()["owner_id"] == users["other"]["id"]
