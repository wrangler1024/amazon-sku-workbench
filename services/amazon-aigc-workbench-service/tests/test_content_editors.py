from uuid import uuid4

import pytest
from fastapi import HTTPException

from amazon_aigc.domain import detail, get_item, write_document
from amazon_aigc.schemas import DocumentWrite
from amazon_aigc.workbench_query import workbench_page


def test_named_peer_can_edit_one_item_without_owner_operations(db, setup):
    users, item, _ = setup
    owner = users["operator"]
    peer_id = uuid4()
    with db.connection() as c:
        peer = c.execute(
            "INSERT INTO users(id,name,roles,groups,active,internal,verified_at) "
            "VALUES(%s,'peer',ARRAY['operator'],%s,true,true,now()) RETURNING *",
            (peer_id, owner["groups"]),
        ).fetchone()
        with pytest.raises(HTTPException) as missing:
            detail(c, peer, item)
        assert missing.value.status_code == 404

        c.execute(
            "INSERT INTO work_item_content_editors(work_item_id,user_id,owner_id) VALUES(%s,%s,%s),(%s,%s,%s)",
            (item, peer_id, owner["id"], item, users["other"]["id"], owner["id"]),
        )
        assert str(item) in str(workbench_page(c, peer, scope="all", days=0))
        assert str(item) not in str(workbench_page(c, users["other"], scope="all", days=0))
        assert detail(c, peer, item)["can_edit_content"]
        result = write_document(c, peer, item, DocumentWrite(revision=0, section="facts", body={"source_text": "peer draft"}))
        assert result["document"]["revision"] == 1
        assert result["document"]["body"]["facts"]["source_text"] == "peer draft"
        assert str(result["item"]["owner_id"]) == str(owner["id"])

        with pytest.raises(HTTPException) as denied:
            get_item(c, peer, item, True)
        assert denied.value.status_code == 403

        c.execute("UPDATE work_items SET owner_id=%s WHERE id=%s", (users["other"]["id"], item))
        assert str(item) not in str(workbench_page(c, peer, scope="all", days=0))
        with pytest.raises(HTTPException) as revoked:
            write_document(c, peer, item, DocumentWrite(revision=1, section="facts", body={"source_text": "not permitted"}))
        assert revoked.value.status_code == 404
