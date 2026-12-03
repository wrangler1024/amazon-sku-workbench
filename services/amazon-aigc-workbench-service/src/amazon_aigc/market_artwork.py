"""One SKU task, complete ordered deliveries and reviews for each target market."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from .domain import active_artist, detail, event, fail, get_item, project, serial
from .market_editor import activate_pending

CHILD_ACTIONS = {"save-delivery", "deliver", "save-review", "review", "cancel-review"}
MAX_MARKET_DELIVERY_IMAGES = 12


def _assets(c, user, task, value, *, minimum=None):
    if not isinstance(value, list):
        fail("交付图片列表无效", 422)
    if len(value) > MAX_MARKET_DELIVERY_IMAGES:
        fail(f"本站最多可交付 {MAX_MARKET_DELIVERY_IMAGES} 张图片。", 422)
    if len(set(map(str, value))) != len(value):
        fail("交付图片不可重复", 422)
    if minimum is not None and len(value) < minimum:
        fail(f"本站至少需交付 {minimum} 张，当前已选 {len(value)} 张。请补齐后提交。", 422)
    try:
        ids = [str(UUID(str(a))) for a in value]
    except (ValueError, TypeError):
        fail("图片编号无效", 422)
    rows = c.execute("""SELECT a.sha256,a.mime,
        (a.uploaded_by=%(user)s OR EXISTS(SELECT 1 FROM artwork_deliveries d JOIN artwork_tasks t ON t.id=d.task_id
          WHERE t.document_id=%(doc)s AND a.id=ANY(d.asset_ids)) OR EXISTS(SELECT 1 FROM artist_handoff_tasks h
          WHERE h.task_id=%(task)s AND h.successor_id=%(user)s AND a.id=ANY(h.asset_ids))) AS usable
        FROM assets a WHERE a.id=ANY(%(ids)s::uuid[]) AND a.work_item_id=%(item)s""",
        {"user":user["id"],"doc":task["document_id"],"task":task["id"],"ids":ids,"item":task["work_item_id"]}).fetchall() if ids else []
    if len(rows) != len(ids) or len({a["sha256"] for a in rows}) != len(ids) or any(not a["mime"].startswith("image/") for a in rows):
        fail("存在无权限、重复或无效图片", 422)
    if any(not a["usable"] for a in rows):
        fail("可使用本人上传、本任务交接或本商品先前交付的原图", 403)
    return ids


def _aggregate(c, task, item):
    rows = c.execute("SELECT * FROM artwork_task_markets WHERE task_id=%s", (task["id"],)).fetchall()
    states = {r["state"] for r in rows}
    state = "accepted" if states == {"accepted"} else next(s for s in ("pending", "revision", "working", "waiting") if s in states)
    primary = next((r["current_delivery_id"] for r in rows if r["site"] == item["site"]), None)
    first = "rejected" if any(r["first_review_result"] == "rejected" for r in rows) else "accepted" if all(r["first_review_result"] == "accepted" for r in rows) else None
    artist = task["first_review_artist_id"]
    if first != task["first_review_result"]:
        # The maker of the first rejected site (or last first-pass approval)
        # owns the aggregate verdict even when the task has since been handed over.
        decision = c.execute("""SELECT delivered_by FROM (
            SELECT DISTINCT ON (marketplace) delivered_by,result,reviewed_at,version FROM artwork_deliveries
            WHERE task_id=%s AND result IS NOT NULL ORDER BY marketplace,reviewed_at,version
            ) verdicts WHERE result=%s ORDER BY
            CASE WHEN result='rejected' THEN reviewed_at END ASC,reviewed_at DESC,version LIMIT 1""",
            (task["id"],first)).fetchone() if first else None
        artist = decision["delivered_by"] if decision else None
    c.execute("""UPDATE artwork_tasks SET state=%s,current_delivery_id=%s,first_review_result=%s,
              first_review_artist_id=%s,revision=revision+1 WHERE id=%s""", (state,primary,first,artist,task["id"]))
    return state


def command(c, user, task, item, action, revision, data):
    site = data.get("site")
    if site not in task["market_sites"]:
        fail("请选择当前任务中的交付站点", 422)
    child = c.execute("SELECT * FROM artwork_task_markets WHERE task_id=%s AND site=%s FOR UPDATE", (task["id"], site)).fetchone()
    if data.get("market_revision") is not None:
        if data["market_revision"] != child["revision"]:
            fail("本站交付已更新，请重新读取")
    elif revision != task["revision"]:
        fail("任务已更新，请重新读取")
    owned = str(task["assignee_id"]) == str(user["id"])
    current = c.execute("SELECT * FROM artwork_deliveries WHERE id=%s", (child["current_delivery_id"],)).fetchone() if child["current_delivery_id"] else None
    delivery_id = child["current_delivery_id"]
    if action in ("save-delivery", "deliver"):
        if not owned or not active_artist(user):
            fail("仅在职执行美工可保存或交付", 403)
        if child["state"] not in ("working", "revision") or task["state"] in ("pool", "waiting", "withdrawn"):
            fail("请先开始制作，或从本站返修重新交付")
        brief = c.execute("SELECT body FROM content_versions WHERE id=%s", (task["brief_version"],)).fetchone()["body"]
        minimum = len(brief.get("plans") or []) or brief.get("image_count", 7)
        ids = _assets(
            c, user, task, data.get("asset_ids", [str(x) for x in child["draft_asset_ids"]]),
            minimum=minimum if action == "deliver" else None,
        )
        note = data.get("note", child["draft_note"])
        if not isinstance(note, str) or len(note) > 4000:
            fail("交付说明最多4000字", 422)
        if action == "save-delivery":
            c.execute("UPDATE artwork_task_markets SET draft_asset_ids=%s,draft_note=%s WHERE task_id=%s AND site=%s", (ids, note, task["id"], site))
        else:
            delivery_id = uuid4()
            number = c.execute("SELECT coalesce(max(version),0)+1 AS n FROM artwork_deliveries WHERE task_id=%s", (task["id"],)).fetchone()["n"]
            market_version = c.execute("SELECT coalesce(max(market_version),0)+1 AS n FROM artwork_deliveries WHERE task_id=%s AND marketplace=%s", (task["id"], site)).fetchone()["n"]
            c.execute("INSERT INTO artwork_deliveries(id,task_id,version,marketplace,market_version,asset_ids,note,delivered_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)", (delivery_id, task["id"], number, site, market_version, ids, note, user["id"]))
            c.execute("UPDATE artwork_task_markets SET state='pending',current_delivery_id=%s,draft_asset_ids='{}',draft_note='' WHERE task_id=%s AND site=%s", (delivery_id, task["id"], site))
    else:
        if not set(user["roles"]) & {"admin", "operator", "supervisor"}:
            fail("验收操作由内容负责人或管理员处理", 403)
        get_item(c, user, task["work_item_id"], True)
        if owned or current and current["delivered_by"] == user["id"]:
            fail("不能验收本人制作的图片", 403)
        if not current or str(data.get("delivery_id", current["id"])) != str(current["id"]):
            fail("本站交付版本已更新，请重新读取")
        if action == "cancel-review":
            if child["state"] != "accepted" or current["result"] != "accepted":
                fail("只能取消本站当前已验收版本")
            if c.execute("SELECT 1 FROM artwork_tasks WHERE document_id=%s AND batch>%s", (task["document_id"], task["batch"])).fetchone():
                fail("已有后续制作批次，不能取消历史验收")
            canceled = {k: current[k] for k in ("result", "review_note", "image_notes", "reviewed_by", "reviewed_at")}
            canceled.update(canceled_by=user["id"], canceled_at=datetime.now(UTC))
            c.execute("UPDATE artwork_deliveries SET result=NULL,reviewed_by=NULL,reviewed_at=NULL,canceled_reviews=canceled_reviews||%s WHERE id=%s", (Jsonb([serial(canceled)]), current["id"]))
            c.execute("UPDATE image_receipts SET invalidated_at=now() WHERE delivery_id=%s AND invalidated_at IS NULL", (current["id"],))
            first = c.execute("SELECT result FROM artwork_deliveries WHERE task_id=%s AND marketplace=%s AND result IS NOT NULL ORDER BY reviewed_at,market_version LIMIT 1", (task["id"], site)).fetchone()
            c.execute("UPDATE artwork_task_markets SET state='pending',first_review_result=%s WHERE task_id=%s AND site=%s", (first["result"] if first else None, task["id"], site))
        else:
            if child["state"] != "pending":
                fail("仅本站待验收图稿可填写意见或验收")
            notes = data.get("image_notes", current["image_notes"])
            note = data.get("note", current["review_note"] or "")
            if not isinstance(notes, dict) or any(str(k) not in {str(x) for x in current["asset_ids"]} or not isinstance(v, str) or len(v) > 4000 for k, v in notes.items()) or not isinstance(note, str) or len(note) > 4000:
                fail("返修意见只能关联本站当前交付图片，每项最多4000字", 422)
            notes = {str(k): v.strip() for k, v in notes.items() if v.strip()}
            c.execute("UPDATE artwork_deliveries SET image_notes=%s,review_note=%s WHERE id=%s", (Jsonb(notes), note.strip(), current["id"]))
            if action == "review":
                result = data.get("result")
                if result not in ("accepted", "rejected") or result == "rejected" and not note.strip() and not notes:
                    fail("请选择验收结果；返修时须填写意见", 422)
                c.execute("UPDATE artwork_deliveries SET result=%s,reviewed_by=%s,reviewed_at=now() WHERE id=%s", (result, user["id"], current["id"]))
                c.execute("UPDATE artwork_task_markets SET state=%s,first_review_result=coalesce(first_review_result,%s) WHERE task_id=%s AND site=%s", ("accepted" if result == "accepted" else "revision", result, task["id"], site))
    c.execute("UPDATE artwork_task_markets SET revision=revision+1 WHERE task_id=%s AND site=%s", (task["id"], site))
    state = _aggregate(c, task, item)
    event(c, item["id"], user, "artwork." + action, {**data, "site": site, "task_id": task["id"], "delivery_id": delivery_id})
    if state == "accepted":
        activate_pending(c, task["document_id"])
    if action not in ("save-review", "save-delivery"):
        project(c, item["id"])
    return detail(c, user, item["id"])
