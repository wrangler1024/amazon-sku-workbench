ALTER TABLE work_items
  ADD COLUMN removed_at timestamptz,
  ADD COLUMN removed_by uuid REFERENCES users,
  ADD COLUMN removal_reason text,
  ADD CONSTRAINT work_item_removal_metadata CHECK (
    (removed_at IS NULL AND removed_by IS NULL AND removal_reason IS NULL)
    OR (removed_at IS NOT NULL AND removed_by IS NOT NULL AND removal_reason IS NOT NULL
        AND length(btrim(removal_reason)) BETWEEN 1 AND 500)
  );

CREATE INDEX work_item_removals ON work_items(environment, removed_at DESC, id DESC)
  WHERE removed_at IS NOT NULL;

ALTER TABLE market_submissions DROP CONSTRAINT market_submissions_state_check;
ALTER TABLE market_submissions ADD CHECK (state IN ('queued','published','withdrawn'));
