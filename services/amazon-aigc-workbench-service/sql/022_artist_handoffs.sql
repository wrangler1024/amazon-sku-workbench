CREATE TABLE artist_handoffs (
 id uuid PRIMARY KEY, environment text NOT NULL, source_id uuid NOT NULL REFERENCES users,
 lead_id uuid NOT NULL REFERENCES users, reason text NOT NULL,
 historical_count integer NOT NULL, changed_tasks uuid[] NOT NULL DEFAULT '{}', deferred_tasks uuid[] NOT NULL DEFAULT '{}',
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX artist_handoffs_recent ON artist_handoffs(lead_id, environment, created_at DESC);

CREATE TABLE artist_handoff_tasks (
 handoff_id uuid NOT NULL REFERENCES artist_handoffs, task_id uuid NOT NULL REFERENCES artwork_tasks,
 action text NOT NULL CHECK (action IN ('pool','transfer','follow')),
 previous_state text NOT NULL, successor_id uuid REFERENCES users,
 asset_ids uuid[] NOT NULL DEFAULT '{}', outbox_id bigint REFERENCES sync_outbox,
 PRIMARY KEY (handoff_id, task_id),
 CHECK ((action='transfer') = (successor_id IS NOT NULL))
);
CREATE INDEX artist_handoff_task_history ON artist_handoff_tasks(task_id, action);
ALTER TABLE artwork_tasks ADD COLUMN first_review_artist_id uuid REFERENCES users;
