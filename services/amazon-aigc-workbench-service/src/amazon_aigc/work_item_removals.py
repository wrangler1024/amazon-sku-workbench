"""Remove workbench items reversibly without changing the source binding."""

import logging

import httpx

from .domain import event, fail, get_doc, is_admin, project, serial, withdraw_unstarted_artwork
from .feishu import value
from .roster_sync import fresh

logger = logging.getLogger(__name__)

SOURCE_MISSING = "来源记录已不存在"
SOURCE_UNAPPROVED = "来源记录须审核通过"
SOURCE_CHANGED = "来源商品信息已变化，请先同步核对"
SOURCE_UNVERIFIED = "暂时无法核验来源，请刷新重试"
MANAGE_PERMISSION = "仅管理员或同组主管可管理移出商品"

SOURCE_BINDING = """LEFT JOIN external_bindings b ON b.work_item_id=w.id AND b.provider='feishu'
    AND b.tenant=%(tenant)s AND b.environment=w.environment AND b.base_id=%(base)s AND b.table_id=%(table)s"""


def _scope(user, settings):
    if user.get("read_only_preview") or not fresh(user) or not (is_admin(user) or "supervisor" in user["roles"]):
        fail(MANAGE_PERMISSION, 403)
    args = {
        "admin": is_admin(user),
        "groups": user["groups"],
        "environment": settings.environment,
        "tenant": settings.tenant,
        "base": settings.base_id,
        "table": settings.sku_table_id,
    }
    return "w.environment=%(environment)s AND (%(admin)s OR w.group_name=ANY(%(groups)s))", args


def _source_block(item, records, absent):
    record_id = item["record_id"]
    if not record_id or record_id in absent:
        return SOURCE_MISSING
    source = records.get(record_id)
    if source is None:
        return SOURCE_UNVERIFIED
    if value(source.get("审核状态")) != "审核通过":
        return SOURCE_UNAPPROVED
    if (
        item["review_status"] != "审核通过"
        or value(source.get("目标站点")) != item["site"]
        or value(source.get("选品SKU")) != item["code"]
        or not value(source.get("中文品名")).strip()
    ):
        return SOURCE_CHANGED
    return None


def _read_sources(gateway, items):
    ids = {row["record_id"] for row in items if row["record_id"]}
    if not ids:
        return {}, set()
    try:
        return gateway.sku_records_by_id(ids)
    except (httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        logger.warning("Removed-item source check failed (%s)", type(exc).__name__)
        return {}, set()


def removed_page(c, user, settings, *, q, page):
    scope, args = _scope(user, settings)
    args["q"] = q.strip().lower()
    where = f"{scope} AND w.removed_at IS NOT NULL AND strpos(lower(concat_ws(' ',w.code,w.name)),%(q)s)>0"
    size = 20
    total = c.execute(f"SELECT count(*) AS total FROM work_items w WHERE {where}", args).fetchone()["total"]
    pages = max(1, (total + size - 1) // size)
    page = min(page, pages)
    rows = c.execute(
        f"""SELECT w.id,w.code,w.name,w.site,w.removed_at,w.removal_reason,w.review_status,
                   u.name AS removed_by_name,d.revision,d.facts_version IS NOT NULL AS facts_confirmed,b.record_id
            FROM work_items w JOIN content_documents d ON d.work_item_id=w.id
            JOIN users u ON u.id=w.removed_by {SOURCE_BINDING}
            WHERE {where} ORDER BY w.removed_at DESC,w.id DESC LIMIT %(size)s OFFSET %(offset)s""",
        {**args, "size": size, "offset": (page - 1) * size},
    ).fetchall()
    return {"items": rows, "total": total, "page": page, "pages": pages, "page_size": size}


def with_source_status(result, gateway):
    records, absent = _read_sources(gateway, result["items"])
    for item in result["items"]:
        item["restore_block"] = _source_block(item, records, absent)
        del item["record_id"], item["review_status"]
    return serial(result)


def _item_for_update(c, user, item_id, settings):
    scope, args = _scope(user, settings)
    item = c.execute(
        f"SELECT w.*,b.record_id FROM work_items w {SOURCE_BINDING} WHERE w.id=%(id)s AND {scope} FOR UPDATE OF w",
        {**args, "id": item_id},
    ).fetchone()
    if not item:
        fail(MANAGE_PERMISSION, 403)
    return item


def remove(c, user, item_id, revision, data, settings):
    reason = data.get("reason")
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500 or "\x00" in reason:
        fail("请填写移出原因（1 到 500 字）", 422)
    reason = reason.strip()
    # Serialize with artwork allocation, start and review before taking the item lock.
    c.execute("SELECT pg_advisory_xact_lock(58017002)")
    item = _item_for_update(c, user, item_id, settings)
    if item["removed_at"]:
        fail("商品已移出工作台，请刷新列表")
    doc = get_doc(c, item_id, revision)
    task = c.execute(
        "SELECT * FROM artwork_tasks WHERE document_id=%s AND state NOT IN ('accepted','withdrawn') FOR UPDATE",
        (doc["id"],),
    ).fetchone()
    if task and task["state"] not in ("pool", "waiting"):
        fail("商品有进行中的制作、验收或返修，请处理完成后再移出")
    if task:
        withdraw_unstarted_artwork(c, item_id, user, task, reason)
        project(c, item_id)
    withdrawn = c.execute(
        "UPDATE market_submissions SET state='withdrawn' WHERE document_id=%s AND state='queued' RETURNING id",
        (doc["id"],),
    ).fetchall()
    c.execute("UPDATE content_documents SET revision=revision+1 WHERE id=%s", (doc["id"],))
    c.execute(
        "UPDATE work_items SET removed_at=now(),removed_by=%s,removal_reason=%s WHERE id=%s",
        (user["id"], reason, item_id),
    )
    event(c, item_id, user, "item.remove", {"reason": reason, "withdrawn_submissions": [row["id"] for row in withdrawn]})
    return {"id": item_id, "code": item["code"]}


def restore(c, user, item_id, revision, gateway):
    item = _item_for_update(c, user, item_id, gateway.s)
    if not item["removed_at"]:
        fail("商品已在工作台中，请刷新列表")
    doc = get_doc(c, item_id, revision)
    records, absent = _read_sources(gateway, [item])
    block = _source_block(item, records, absent)
    if block:
        fail(block, 503 if block == SOURCE_UNVERIFIED else 409)
    c.execute("UPDATE content_documents SET revision=revision+1 WHERE id=%s", (doc["id"],))
    c.execute("UPDATE work_items SET removed_at=NULL,removed_by=NULL,removal_reason=NULL WHERE id=%s", (item_id,))
    event(c, item_id, user, "item.restore", {"removed_at": item["removed_at"], "removed_by": item["removed_by"],
                                          "removal_reason": item["removal_reason"]})
    return {"id": item_id, "code": item["code"], "facts_confirmed": bool(doc["facts_version"])}
