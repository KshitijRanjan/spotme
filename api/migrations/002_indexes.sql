-- Cascade deletes (delete_event) and per-event lookups scan these FK columns.
CREATE INDEX IF NOT EXISTS faces_photo_id_idx ON faces (photo_id);
CREATE INDEX IF NOT EXISTS photos_event_id_idx ON photos (event_id);
