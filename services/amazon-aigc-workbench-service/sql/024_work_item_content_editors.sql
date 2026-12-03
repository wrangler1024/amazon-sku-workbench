CREATE TABLE work_item_content_editors (
    work_item_id uuid NOT NULL REFERENCES work_items(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    owner_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    granted_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (work_item_id, user_id)
);

CREATE INDEX work_item_content_editors_by_user ON work_item_content_editors(user_id, work_item_id);
