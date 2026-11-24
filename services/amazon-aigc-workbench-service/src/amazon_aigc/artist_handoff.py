"""Departing artists keep authorship. The art lead changes only the next work to do."""

import hashlib
import json
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from .domain import active_artist, event, fail, is_admin, project, serial
from .feishu import value
from .roster_sync import fresh


class HandoffChoice(BaseModel):
    task_id: UUID
    snapshot: str = Field(pattern=r"^[0-9a-f]{64}$")
    action: Literal["pool", "transfer", "follow"]
    successor_id: UUID | None = None
    checked_no_local_work: bool = False


class HandoffRequest(BaseModel):
    source_id: UUID
    reason: str = Field(min_length=1, max_length=500)
    tasks: list[HandoffChoice] = Field(min_length=1, max_length=1000)


def access_mode(c, user, settings):
    if not user["active"] or not user["internal"] or user.get("read_only_preview") or not fresh(user):
        return None
    if (
        is_admin(user)
        and c.execute(
            "SELECT 1 FROM artist_handoff_viewers WHERE environment=%s AND user_id=%s",
            (settings.environment, user["id"]),
        ).fetchone()
    ):
        return "view"
    if "art_lead" in user["roles"] and active_artist(user):
        return "manage"
    return None


TASKS = """
    FROM artwork_tasks t JOIN content_documents d ON d.id=t.document_id
    JOIN work_items w ON w.id=d.work_item_id
"""
SCOPE = """w.environment=%(environment)s AND w.removed_at IS NULL
    AND (%(all_groups)s OR w.group_name=ANY(%(groups)s::text[]))"""


def scope(c, user, settings, *, write=False):
    mode = access_mode(c, user, settings)
    if write and mode != "manage":
        fail("美工离职交接仅限在职美工负责人办理", 403)
    if mode is None:
        fail("没有查看美工离职交接的权限", 403)
    # Named viewers use their administrator read scope; leads retain their current group and receipt scope.
    groups = [] if mode == "view" else user["groups"]
    return {
        "environment": settings.environment,
        "groups": groups,
        "all_groups": not groups,
        "viewer": mode == "view",
        "actor": user["id"],
    }


def legacy_history(c, groups, settings, source=None):
    # Completed sets from the Base cutover have no work item or artwork task.
    # Project only the identifying fields; they can never be submitted as choices.
    records = c.execute(
        """SELECT u.id AS artist_id,u.name AS artist_name,u.active,
        l.snapshot->'选品SKU' AS code,l.snapshot->'中文品名' AS name,l.snapshot->'目标站点' AS site,
        l.snapshot->'运营小组' AS group_name FROM legacy_migration_records l JOIN users u ON u.id=l.artist_id
        WHERE l.base_id=%s AND l.table_id=%s AND l.cohort='history' AND l.work_item_id IS NULL
        AND (%s::uuid IS NULL OR l.artist_id=%s) ORDER BY l.record_id""",
        (settings.base_id, settings.sku_table_id, source, source),
    ).fetchall()
    return [r for r in records if not groups or value(r["group_name"]) in groups]


def directory(c, user, settings, *, receipt_offset=0, receipt_source=None):
    args = scope(c, user, settings)
    artists = c.execute(
        f"""SELECT DISTINCT u.id,u.name,u.active {TASKS}
        JOIN users u ON u.id=t.assignee_id WHERE {SCOPE} AND t.state NOT IN ('pool','withdrawn')
        ORDER BY u.name,u.id""",
        args,
    ).fetchall()
    recent = c.execute(
        """SELECT h.id,h.created_at,u.name,lead.name AS lead_name FROM artist_handoffs h
        JOIN users u ON u.id=h.source_id JOIN users lead ON lead.id=h.lead_id
        WHERE h.environment=%(environment)s AND (h.lead_id=%(actor)s OR %(viewer)s)
          AND (%(source)s::uuid IS NULL OR h.source_id=%(source)s)
        ORDER BY h.created_at DESC,h.id DESC LIMIT 21 OFFSET %(offset)s""",
        {**args, "source": receipt_source, "offset": receipt_offset},
    ).fetchall()
    by_id = {a["id"]: a for a in artists}
    if args["viewer"]:
        for artist in c.execute(
            """SELECT DISTINCT u.id,u.name,u.active FROM artist_handoffs h
            JOIN users u ON u.id=h.source_id WHERE h.environment=%s""",
            (settings.environment,),
        ).fetchall():
            by_id.setdefault(artist["id"], artist)
    for row in legacy_history(c, args["groups"], settings):
        by_id.setdefault(
            row["artist_id"], {"id": row["artist_id"], "name": row["artist_name"], "active": row["active"]}
        )
    return {
        "artists": sorted(by_id.values(), key=lambda a: (a["name"], a["id"])),
        "recent": recent[:20],
        "more_receipts": len(recent) > 20,
    }


def _inventory(c, args):
    # An upload has an item, uploader and timestamp, but no task FK. Scope it to the
    # current batch. Explicit draft/delivery references also cover imported originals.
    return c.execute(
        f"""SELECT t.id,t.state,t.revision,t.market_sites,t.current_delivery_id,
        t.assignee_id,t.due_date,t.batch,t.first_review_result,w.id AS item_id,w.code,w.name,w.site,w.review_status,
        w.owner_id,owner.name AS owner_name,owner.active AS owner_active,t.started_at,
        EXISTS(SELECT 1 FROM legacy_migration_records l WHERE t.legacy_takeover AND l.work_item_id=w.id
               AND coalesce(l.snapshot->'成品图','[]'::jsonb) NOT IN ('null'::jsonb,'[]'::jsonb,'""'::jsonb)) AS legacy_files,
        EXISTS(SELECT 1 FROM legacy_migration_records l WHERE t.legacy_takeover AND l.work_item_id=w.id
               AND coalesce(l.snapshot->'验收意见','[]'::jsonb) NOT IN ('null'::jsonb,'[]'::jsonb,'""'::jsonb)) AS legacy_feedback,
        ARRAY(SELECT a.id FROM assets a WHERE a.work_item_id=w.id AND a.uploaded_by=t.assignee_id
              AND (a.created_at>=t.created_at OR
                   (t.legacy_takeover AND EXISTS(SELECT 1 FROM legacy_attachment_links l WHERE l.asset_id=a.id)))
              ORDER BY a.id) AS uploads,
        ARRAY(SELECT DISTINCT asset FROM artwork_deliveries ad CROSS JOIN LATERAL unnest(ad.asset_ids) asset
              WHERE ad.task_id=t.id ORDER BY asset) AS delivered_assets,
        (SELECT count(*) FROM artwork_deliveries ad WHERE ad.task_id=t.id) AS deliveries,
        coalesce((SELECT jsonb_agg(jsonb_build_object('site',m.site,'state',m.state,'revision',m.revision,
              'drafts',m.draft_asset_ids,'note',m.draft_note<>'','delivered',m.current_delivery_id IS NOT NULL)
              ORDER BY m.site) FROM artwork_task_markets m WHERE m.task_id=t.id),'[]') AS markets,
        ARRAY(SELECT DISTINCT asset FROM artist_handoff_tasks h CROSS JOIN LATERAL unnest(h.asset_ids) asset
              WHERE h.task_id=t.id AND h.action='transfer' AND h.successor_id=t.assignee_id ORDER BY asset) AS inherited,
        (SELECT u.name FROM artist_handoff_tasks line JOIN artist_handoffs h ON h.id=line.handoff_id
              JOIN users u ON u.id=h.lead_id WHERE line.task_id=t.id AND line.action='follow'
              AND h.source_id=t.assignee_id AND u.active ORDER BY h.created_at DESC LIMIT 1) AS following
        {TASKS} LEFT JOIN users owner ON owner.id=w.owner_id WHERE {SCOPE}
        AND t.assignee_id=%(source)s AND t.state NOT IN ('pool','withdrawn')
        ORDER BY w.code,w.site,t.batch,t.id""",
        args,
    ).fetchall()


def disposition(row):
    if row["state"] == "accepted":
        return "history"
    markets = row["markets"]
    if row["review_status"] != "审核通过" or set(row["market_sites"]) != {m["site"] for m in markets}:
        return "check"
    states = {m["state"] for m in markets}
    has_unfinished_site = bool(states & {"waiting", "working", "revision"})
    if row["state"] == "pending" and not has_unfinished_site:
        if (
            not row["owner_active"]
            or (not markets and not row["current_delivery_id"])
            or any(not m["delivered"] for m in markets)
        ):
            return "check"
        return "following" if row["following"] else "follow"
    if (
        row["state"] == "revision"
        or row["deliveries"]
        or row["current_delivery_id"]
        or row["uploads"]
        or row["legacy_files"]
        or row["inherited"]
        or row["legacy_feedback"]
        or row["first_review_result"]
    ):
        return "transfer"
    if any(
        m["drafts"] or m["note"] or m["delivered"] or m["state"] in ("pending", "revision", "accepted") for m in markets
    ):
        return "transfer"
    return "pool"


def _snapshot(row):
    return hashlib.sha256(json.dumps(serial(row), ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def preview(c, user, settings, source):
    args = scope(c, user, settings)
    rows = _inventory(c, {**args, "source": source})
    return {
        "legacy_history": [
            {k: value(r[k]) for k in ("code", "name", "site")}
            for r in legacy_history(c, args["groups"], settings, source)
        ],
        "tasks": [
            {
                **{
                    key: r[key]
                    for key in (
                        "id",
                        "name",
                        "code",
                        "site",
                        "batch",
                        "state",
                        "due_date",
                        "owner_name",
                        "following",
                        "deliveries",
                        "legacy_files",
                    )
                },
                "snapshot": _snapshot(r),
                "disposition": disposition(r),
                "upload_count": len(r["uploads"]),
                "markets": [
                    {"site": m["site"], "state": m["state"], "draft_count": len(m["drafts"]), "has_note": m["note"]}
                    for m in r["markets"]
                ],
            }
            for r in rows
        ],
    }


def apply(c, user, settings, request):
    args = {**scope(c, user, settings, write=True), "source": request.source_id}
    ids = [choice.task_id for choice in request.tasks]
    reason = request.reason.strip()
    if not reason or "\x00" in reason or len(ids) != len(set(ids)):
        fail("请填写交接原因并移除重复任务", 422)
    # Use the normal assignment/review lock order, then lock the item rows used
    # by image uploads. Read evidence in a fresh statement after acquiring both.
    c.execute("SELECT pg_advisory_xact_lock(58017002)")
    c.execute(
        f"""SELECT t.id {TASKS} WHERE {SCOPE} AND t.assignee_id=%(source)s
        AND t.id=ANY(%(ids)s::uuid[]) ORDER BY t.id FOR UPDATE OF t,w""",
        {**args, "ids": ids},
    )
    rows = {r["id"]: r for r in _inventory(c, args)}
    if not rows:
        fail("该人员的可交接任务已变化，请重新预览")
    source_name = c.execute("SELECT name FROM users WHERE id=%s", (request.source_id,)).fetchone()["name"]
    targets = {v.successor_id for v in request.tasks if v.successor_id is not None}
    people = {
        u["id"]: u
        for u in c.execute(
            "SELECT * FROM users WHERE id=ANY(%s::uuid[]) ORDER BY id FOR SHARE", (list(targets),)
        ).fetchall()
    }
    handoff = uuid4()
    historical = sum(r["state"] == "accepted" for r in rows.values()) + len(
        legacy_history(c, args["groups"], settings, request.source_id)
    )
    selected = set(ids)
    deferred = [
        r["id"] for r in rows.values() if r["id"] not in selected and disposition(r) not in ("history", "following")
    ]
    c.execute(
        """INSERT INTO artist_handoffs(id,environment,source_id,lead_id,reason,historical_count,deferred_tasks)
        VALUES(%s,%s,%s,%s,%s,%s,%s::uuid[])""",
        (handoff, settings.environment, request.source_id, user["id"], reason, historical, deferred),
    )
    changed = []
    for choice in request.tasks:
        row = rows.get(choice.task_id)
        if not row or choice.snapshot != _snapshot(row):
            changed.append(str(choice.task_id))
            continue
        category = disposition(row)
        allowed = {"pool": {"pool", "transfer"}, "transfer": {"transfer"}, "follow": {"follow"}}
        if choice.action not in allowed.get(category, set()):
            fail("所选处理方式与任务进度不符，请重新核对", 422)
        successor = people.get(choice.successor_id)
        assets = []
        outbox = None
        if choice.action == "pool":
            if not choice.checked_no_local_work:
                fail("请核实本地源文件及未上传成果后再退回公共池", 422)
            c.execute(
                """UPDATE artwork_tasks SET state='pool',assignee_id=NULL,assigned_by=NULL,assigned_at=NULL,
                started_at=NULL,revision=revision+1 WHERE id=%s""",
                (row["id"],),
            )
            c.execute(
                """UPDATE artwork_task_markets SET state='waiting',revision=revision+1
                WHERE task_id=%s AND state='working'""",
                (row["id"],),
            )
        elif choice.action == "transfer":
            if not successor or successor["id"] == request.source_id or not active_artist(successor):
                fail("请选择另一名在职内部美工接手", 422)
            assets = sorted(
                {str(a) for a in row["uploads"] + row["inherited"] + row["delivered_assets"]}
                | {a for m in row["markets"] for a in m["drafts"]}
            )
            c.execute(
                """UPDATE artwork_tasks SET first_review_artist_id=CASE WHEN first_review_result IS NOT NULL
                THEN coalesce(first_review_artist_id,assignee_id) ELSE first_review_artist_id END,
                assignee_id=%s,assigned_by=%s,assigned_at=now(),revision=revision+1 WHERE id=%s""",
                (successor["id"], user["id"], row["id"]),
            )
        if choice.action != "transfer" and choice.successor_id is not None:
            fail("只有原任务转交可以指定接手美工", 422)
        if choice.action != "follow":
            outbox = project(c, row["item_id"], artist_handoff=True)
        c.execute(
            """INSERT INTO artist_handoff_tasks(handoff_id,task_id,action,previous_state,successor_id,asset_ids,outbox_id)
            VALUES(%s,%s,%s,%s,%s,%s::uuid[],%s)""",
            (handoff, row["id"], choice.action, row["state"], choice.successor_id, assets, outbox),
        )
        event(
            c,
            row["item_id"],
            user,
            "artwork.handoff",
            {
                "handoff_id": handoff,
                "task_id": row["id"],
                "from": request.source_id,
                "source_name": source_name,
                "to": choice.successor_id,
                "successor_name": successor["name"] if successor else None,
                "state": row["state"],
                "action": choice.action,
                "reason": reason,
                "checked_no_local_work": choice.checked_no_local_work,
            },
        )
    c.execute("UPDATE artist_handoffs SET changed_tasks=%s::uuid[] WHERE id=%s", (changed, handoff))
    return {"id": str(handoff)}


def receipt(c, user, settings, batch_id):
    args = scope(c, user, settings)
    batch = c.execute(
        """SELECT h.id,h.created_at,h.reason,h.historical_count,h.changed_tasks,h.deferred_tasks,
        u.name AS source_name,lead.name AS lead_name FROM artist_handoffs h JOIN users u ON h.source_id=u.id
        JOIN users lead ON lead.id=h.lead_id
        WHERE h.id=%(batch)s AND (h.lead_id=%(actor)s OR %(viewer)s) AND h.environment=%(environment)s""",
        {**args, "batch": batch_id},
    ).fetchone()
    if not batch:
        fail("交接记录不存在或无权查看", 404)
    lines = c.execute(
        f"""SELECT t.id,t.state,w.code,w.name,w.site,line.action,owner.name AS owner_name,
        current_artist.name AS current_artist,successor.name AS successor_name,o.payload->>'verified_artwork_state' AS feishu_state,
        CASE WHEN line.outbox_id IS NULL THEN 'none'
             WHEN (o.state='succeeded' AND o.attempts=0) OR NOT EXISTS(SELECT 1 FROM external_bindings b
                  WHERE b.work_item_id=w.id AND b.provider='feishu') THEN 'unlinked'
             WHEN o.state IN ('queued','failed') AND NOT %(enabled)s THEN 'disabled'
             WHEN o.state='failed' AND o.attempts<5 THEN 'retrying'
             ELSE o.state END AS sync_state
        FROM artist_handoff_tasks line JOIN artwork_tasks t ON t.id=line.task_id
        JOIN content_documents d ON d.id=t.document_id JOIN work_items w ON w.id=d.work_item_id
        LEFT JOIN users owner ON owner.id=w.owner_id LEFT JOIN users current_artist ON current_artist.id=t.assignee_id
        LEFT JOIN users successor ON successor.id=line.successor_id LEFT JOIN sync_outbox o ON o.id=line.outbox_id
        WHERE line.handoff_id=%(batch)s AND {SCOPE} ORDER BY w.code,w.site,t.batch""",
        {**args, "batch": batch_id, "enabled": settings.sync_enabled},
    ).fetchall()
    changed = (
        c.execute(
            f"""SELECT t.id,w.code {TASKS} WHERE {SCOPE} AND t.id=ANY(%(ids)s::uuid[])
        ORDER BY w.code,t.id""",
            {**args, "ids": batch["changed_tasks"]},
        ).fetchall()
        if batch["changed_tasks"]
        else []
    )
    return {**batch, "tasks": lines, "changed_items": changed}
