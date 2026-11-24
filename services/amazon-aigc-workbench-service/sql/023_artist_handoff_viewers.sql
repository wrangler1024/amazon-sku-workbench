CREATE TABLE artist_handoff_viewers (
 environment text NOT NULL,
 user_id uuid NOT NULL REFERENCES users,
 granted_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY (environment, user_id)
);
