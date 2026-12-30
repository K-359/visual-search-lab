"""見比べで選んだ代表と「子ども」の印を、本番に登録する SQL を出す（名前は含まない）。

顔がその人のものでなくなっていれば、その行は何もしない。画面で先に変えた代表は上書きしない。
"""

import json

from common import DATA

s = json.loads((DATA / "result.json").read_text())
print("BEGIN;")
for p in s["children"] or []:
    print(f"UPDATE people SET is_child = true WHERE id = {int(p)};")
    print(f"UPDATE faces SET look = NULL, look_sharp = NULL, look_kind = NULL WHERE person_id = {int(p)};")
for p, f in s["picks"].items():
    if f:
        print(f"UPDATE people p SET cover_face_id = f.id FROM faces f WHERE p.id = {int(p)} AND f.id = {int(f)}"
              " AND f.person_id = p.id AND p.cover_face_id IS NULL;")
print("COMMIT;")
print("SELECT count(cover_face_id) AS chosen, count(*) FILTER (WHERE is_child) AS children, count(*) AS people FROM people;")
