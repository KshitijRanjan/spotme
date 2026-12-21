CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS events (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug       text NOT NULL UNIQUE,
    name       text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS photos (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id   uuid NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    key        text NOT NULL,
    thumb_key  text NOT NULL,
    UNIQUE (event_id, key)
);

CREATE TABLE IF NOT EXISTS faces (
    id         bigserial PRIMARY KEY,
    photo_id   uuid NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    event_id   uuid NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    embedding  vector(512) NOT NULL
);

CREATE INDEX IF NOT EXISTS faces_embedding_hnsw
    ON faces USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS faces_event_id_idx ON faces (event_id);
