-- 写真に写っている顔（ADR 0025）。顔のベクトルは生体情報なので、ログ・エラー・検索結果に出さない
ALTER TABLE images
    ADD COLUMN faces_at    timestamptz,  -- 顔を探し終えた時刻（顔が0個でも入れる）
    ADD COLUMN faces_error text;         -- 探せなかったときの理由（例外の型名だけ）

CREATE INDEX images_faces_todo_idx ON images (created_at) WHERE faces_at IS NULL;

CREATE TABLE faces (
    id          bigserial PRIMARY KEY,
    image_id    uuid NOT NULL REFERENCES images(id) ON DELETE CASCADE,  -- 写真を完全に削除したら顔も消える
    box         real[] NOT NULL CHECK (array_length(box, 1) = 4),       -- プレビューに対する割合（x, y, 幅, 高さ）
    score       real NOT NULL,                                          -- 検出のスコア
    size_px     integer NOT NULL,                                       -- プレビュー（長辺 1600px）での顔の短辺
    embedding   real[] NOT NULL,                                        -- 長さ1にした顔のベクトル
    model       text NOT NULL,                                          -- 検出・ベクトルのモデルと前処理の版
    cluster     integer,                                                -- 最後にまとめたときの番号（大きい順に 1, 2, …）。まとまらなければ NULL
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX faces_image_idx ON faces (image_id);
CREATE INDEX faces_cluster_idx ON faces (cluster) WHERE cluster IS NOT NULL;
