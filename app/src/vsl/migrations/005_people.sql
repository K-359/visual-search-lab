-- 名前を付けた人（ADR 0025）。名前は本人が付ける。Qdrant には入れない
CREATE TABLE people (
    id          bigserial PRIMARY KEY,
    name        text NOT NULL UNIQUE CHECK (length(btrim(name)) > 0),
    created_at  timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE faces
    ADD COLUMN person_id   bigint REFERENCES people(id) ON DELETE SET NULL,
    -- cluster: まとまりに名前を付けた / manual: 手で結び付けた / auto: 追加の写真で自動に結び付けた（代表にしない）
    ADD COLUMN assigned_by text CHECK (assigned_by IN ('cluster', 'manual', 'auto'));

CREATE INDEX faces_person_idx ON faces (person_id) WHERE person_id IS NOT NULL;
