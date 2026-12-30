"""選んだ結果を件数だけで出す（名前・顔は出さない）。"""

from collections import Counter

import scoring
from serve import GROUPS, PROMPTS, state

s = state()
c: Counter = Counter()
for pid, face in s["picks"].items():
    g = GROUPS[int(pid)]
    ranked = [g["cands"][i].face for i in
              scoring.rank(g["vec"], g["sharp"], g["size"], PROMPTS, int(pid) in (s["children"] or []))]
    if face == 0:
        c["どれも違う"] += 1
    elif ranked and face == ranked[0]:
        c["いまの代表と新しい1位が同じ" if face == g["cover"] else "新しい1位"] += 1
    elif face == g["cover"]:
        c["いまの代表"] += 1
    else:
        c["新しい2〜5位"] += 1
print(f"{len(s['picks'])} / {len(GROUPS)} 人", dict(c))
