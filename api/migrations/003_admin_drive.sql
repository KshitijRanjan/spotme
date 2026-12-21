ALTER TABLE events ADD COLUMN IF NOT EXISTS drive_folder_id text;
ALTER TABLE events ADD COLUMN IF NOT EXISTS expires_at timestamptz;
ALTER TABLE events ADD COLUMN IF NOT EXISTS ended_at timestamptz;

ALTER TABLE photos ADD COLUMN IF NOT EXISTS source_id text;
-- Partial: photos without a source id (CLI uploads) must never collide on NULL.
CREATE UNIQUE INDEX IF NOT EXISTS photos_event_source_uniq
    ON photos (event_id, source_id) WHERE source_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS import_jobs (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id    uuid NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    state       text NOT NULL DEFAULT 'queued'
                CHECK (state IN ('queued', 'running', 'done', 'failed')),
    total       integer NOT NULL DEFAULT 0,
    done        integer NOT NULL DEFAULT 0,
    failed      integer NOT NULL DEFAULT 0,
    skipped     integer NOT NULL DEFAULT 0,
    error       text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    started_at  timestamptz,
    finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS import_jobs_event_created_idx
    ON import_jobs (event_id, created_at DESC);
