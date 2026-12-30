"""いまの代表と新しい候補を見比べる画面。この Mac の中（127.0.0.1）だけで開く。"""

import json
from collections import defaultdict
from pathlib import Path

import httpx
import numpy as np
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

import scoring
from common import API, DATA, candidates

app = FastAPI()
HERE = Path(__file__).parent
STATE = DATA / "result.json"  # {"children": [人の ID] か null, "picks": {人の ID: 顔の ID か 0（どれも違う）}}


def state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {"children": None, "picks": {}}


def save(s: dict) -> None:
    STATE.write_text(json.dumps(s))


def groups() -> dict[int, dict]:
    vec, sharp = {}, {}
    for p in (DATA / "steps").glob("*.npz"):
        d = np.load(p)
        for f, v, s in zip(d["face"], d["vec"], d["sharp"]):
            vec[int(f)], sharp[int(f)] = v, float(s)
    out: dict[int, dict] = defaultdict(lambda: {"cands": [], "cover": None})
    for c in candidates():
        if c.face in vec:
            out[c.person]["cands"].append(c)
            if c.cover:
                out[c.person]["cover"] = c.face
    for g in out.values():
        g["vec"] = np.stack([vec[c.face] for c in g["cands"]])
        g["sharp"] = np.array([sharp[c.face] for c in g["cands"]])
        g["size"] = np.array([c.size for c in g["cands"]])
    return out


GROUPS = groups()
PROMPTS = dict(np.load(DATA / "prompts.npz"))
try:  # 名前は保存せず、起動のたびに api から読む
    NAMES = {p["id"]: p["name"] for p in httpx.get(f"{API}/api/people", timeout=20).json()["people"]}
except (httpx.HTTPError, ValueError):
    NAMES = {}


@app.get("/")
def page() -> FileResponse:
    return FileResponse(HERE / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/people")
def list_people() -> dict:
    s = state()
    order = {pid: i for i, pid in enumerate(NAMES)}
    out = []
    for pid in sorted(GROUPS, key=lambda p: order.get(p, len(order))):
        g = GROUPS[pid]
        row = {"id": pid, "name": NAMES.get(pid, f"人物 {pid}"), "cover": g["cover"], "pick": s["picks"].get(str(pid))}
        if s["children"] is not None:  # 子どもを選び終えるまでは採点しない
            idx = scoring.rank(g["vec"], g["sharp"], g["size"], PROMPTS, pid in s["children"])
            row["ranked"] = [g["cands"][i].face for i in idx]
        out.append(row)
    return {"children": s["children"], "people": out}


class Children(BaseModel):
    ids: list[int]


@app.post("/children")
def set_children(body: Children) -> dict:
    s = state()
    s["children"] = sorted(set(body.ids) & set(GROUPS))
    save(s)
    return {"ok": True}


class Pick(BaseModel):
    person: int
    face: int  # 0 は「どれも違う」


@app.post("/pick")
def pick(body: Pick) -> dict:
    if body.person not in GROUPS:
        raise HTTPException(404)
    s = state()
    s["picks"][str(body.person)] = body.face
    save(s)
    return {"ok": True}


@app.get("/faces/{face}")
def face(face: int) -> FileResponse:
    path = DATA / "faces" / f"{face}.webp"
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/webp")


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=5210, log_level="warning")
