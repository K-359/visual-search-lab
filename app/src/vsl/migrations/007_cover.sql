-- ピープルの代表写真（ADR 0028）
ALTER TABLE people
    ADD COLUMN cover_face_id bigint REFERENCES faces(id) ON DELETE SET NULL,  -- 本人が選んだ代表。NULL なら自動で選ぶ
    ADD COLUMN is_child      boolean NOT NULL DEFAULT false;                  -- 子ども。見栄えは採点しない

-- 写りの採点（indexer が書く）。同じ人の写真の中で比べるためだけに使い、画面・ログ・API には出さない
ALTER TABLE faces
    ADD COLUMN look       real,  -- 採点の言葉への近さ。採点できなかった写真は NULL
    ADD COLUMN look_sharp real,  -- 顔のはっきりさ
    ADD COLUMN look_kind  text;  -- 採点の種類と版（looks.py の kind）。今の種類と違えば採点し直す
