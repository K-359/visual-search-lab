-- 画像のメタデータと処理状態。キューも兼ねる（ADR 0003）
CREATE TABLE images (
    id              uuid PRIMARY KEY,           -- 原本のSHA-256から導出（QdrantのPoint IDと同じ）
    sha256          text NOT NULL UNIQUE CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    original_name   text NOT NULL,
    source          text NOT NULL CHECK (source IN ('web', 'import')),
    content_type    text NOT NULL,
    size_bytes      bigint NOT NULL,
    status          text NOT NULL DEFAULT 'received'
                    CHECK (status IN ('received', 'thumbnailed', 'indexed', 'failed')),
    failed_stage    text CHECK (failed_stage IN ('thumbnail', 'index')),
    attempts        integer NOT NULL DEFAULT 0,
    last_error      text,
    locked_until    timestamptz,                -- 処理中のリース。期限が切れたら別のワーカーが拾う
    width           integer,
    height          integer,
    taken_at        timestamp,                  -- 撮影日時（EXIFの現地時刻のまま）
    taken_at_offset text,                       -- EXIFの時差（例: +09:00）。ない写真もある
    gps_lat         double precision,
    gps_lon         double precision,
    is_screenshot   boolean,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX images_status_created_idx ON images (status, created_at);
CREATE INDEX images_created_idx ON images (created_at DESC);
