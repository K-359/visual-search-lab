-- 本人が「この人ではない」と外した顔（ADR 0025）。自動で結び付けるときに、同じ人へ戻さない
CREATE TABLE face_not_person (
    face_id    bigint NOT NULL REFERENCES faces(id) ON DELETE CASCADE,
    person_id  bigint NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (face_id, person_id)
);
