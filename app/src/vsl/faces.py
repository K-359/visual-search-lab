"""写真の顔を見つけてベクトルにし、近い顔をまとめる（ADR 0025）。

例:
    python -m vsl.faces worker                     # 顔をまだ探していない写真を順に処理する
    python -m vsl.faces worker --limit 400         # 400枚だけ処理して、かかった時間を出す
    python -m vsl.faces cluster --sweep 0.4,0.45,0.5,0.55  # しきい値ごとのまとまり方（数だけ）を比べる
    python -m vsl.faces cluster                    # まとめた結果を faces.cluster に書く（既定 0.65・5）
    python -m vsl.faces assign --dry-run           # 名前のない顔のうち、名前の付いた人に結び付けられる数
    python -m vsl.faces stats                      # 処理の進み具合と顔の数
    python -m vsl.faces retry                      # 探せなかった写真を、もう一度探す対象に戻す
    python -m vsl.faces purge-all --yes            # 顔のデータを全部消す（先に faces ワーカーを止める）

入力はプレビュー（長辺 1600px、回転補正済み）。顔のベクトル・枠・写真の ID はログに出さず、数だけを出す。
"""

from __future__ import annotations

import argparse
import io
import logging
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import cv2
import httpx
import numpy as np
from PIL import Image

from vsl import db, storage
from vsl.config import get_settings
from vsl.storage import ObjectNotFound
from vsl.worker import Stopper, run_loop, setup_logging

log = logging.getLogger("vsl.faces")

# モデルの重みは OpenCV Zoo のもの（YuNet: MIT、SFace: Apache-2.0）。app/Dockerfile でチェックサムを確かめてイメージに入れる
DETECTOR_FILE = "face_detection_yunet_2023mar.onnx"
RECOGNIZER_FILE = "face_recognition_sface_2021dec.onnx"
# 検出・ベクトル・入力のどれかを変えたら上げる。版の違う顔どうしは比べられないので、全件を作り直す
MODEL = "yunet2023mar+sface2021dec/preview1600/v1"

SCORE_THRESHOLD = 0.8  # 顔として記録する検出スコアの下限
MIN_FACE_PX = 20  # これより小さい顔は記録しない（プレビューでの短辺）
# まとめる・人に自動で結び付けるのは、この大きさとスコア以上の顔だけ（小さい顔・自信のない顔は候補にとどめる）
ASSIGN_MIN_PX = 40
ASSIGN_MIN_SCORE = 0.9
# 同じ人とみなす cosine 類似度と、核になる顔の近くに要る顔の数。OpenCV の目安（0.363）よりずっと厳しくする。
# 本番の 1.7万個の顔では、0.5・3 だと似た顔が鎖のようにつながり、85% が1つにまとまった（2026-12-08、deploy/aws/README.md）
DEFAULT_SIM = 0.65
DEFAULT_MIN_SAMPLES = 5


@dataclass(frozen=True)
class Face:
    box: tuple[float, float, float, float]  # プレビューに対する割合（x, y, 幅, 高さ）
    score: float
    size_px: int
    embedding: np.ndarray  # 長さ1の float32（128次元）


class FaceModel:
    """YuNet で顔を見つけ、ランドマークで位置を合わせてから SFace でベクトルにする。"""

    def __init__(self, model_dir: Path) -> None:
        for f in (DETECTOR_FILE, RECOGNIZER_FILE):
            if not (model_dir / f).is_file():
                raise FileNotFoundError(f"顔のモデルがありません: {model_dir / f}")
        self.detector = cv2.FaceDetectorYN.create(
            str(model_dir / DETECTOR_FILE), "", (320, 320), SCORE_THRESHOLD, 0.3, 5000)
        self.recognizer = cv2.FaceRecognizerSF.create(str(model_dir / RECOGNIZER_FILE), "")

    def detect(self, bgr: np.ndarray) -> list[Face]:
        h, w = bgr.shape[:2]
        self.detector.setInputSize((w, h))
        _, rows = self.detector.detect(bgr)
        if rows is None:
            return []
        faces = []
        for r in rows:
            x, y, fw, fh = (float(v) for v in r[:4])
            size = int(min(fw, fh))
            if size < MIN_FACE_PX:
                continue
            feat = self.recognizer.feature(self.recognizer.alignCrop(bgr, r)).flatten().astype(np.float32)
            norm = float(np.linalg.norm(feat))
            if norm == 0:
                continue
            x0, y0 = max(x, 0.0), max(y, 0.0)
            x1, y1 = min(x + fw, float(w)), min(y + fh, float(h))
            faces.append(Face((x0 / w, y0 / h, (x1 - x0) / w, (y1 - y0) / h), float(r[14]), size, feat / norm))
        return faces


Detect = Callable[[np.ndarray], list[Face]]
Fetch = Callable[[dict], bytes]  # images の行からプレビューのバイト列を返す（スレッドから呼ぶ）


def from_api(base_url: str) -> Fetch:
    """api の /api/images/{id}/preview から受け取る（CPU機。faces は AWS の権限を持たない）。"""
    base = base_url.rstrip("/")

    def fetch(row: dict) -> bytes:
        res = httpx.get(f"{base}/api/images/{row['id']}/preview", timeout=60)
        if res.status_code == 404:
            raise ObjectNotFound(str(row["id"]))
        res.raise_for_status()
        return res.content

    return fetch


def from_storage(store: storage.Storage) -> Fetch:
    return lambda row: store.get_bytes(storage.preview_key(row["sha256"]))


def decode(data: bytes) -> np.ndarray:
    """プレビュー（回転補正済みの WebP）を OpenCV の BGR にする。"""
    with Image.open(io.BytesIO(data)) as im:
        rgb = np.asarray(im.convert("RGB"))
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def save(conn, image_id, faces: list[Face], error: str | None = None) -> bool:
    """顔を記録し、写真を「探し終えた」にする。途中で写真が削除されていたら何もしない。"""
    with conn.transaction():
        cur = conn.execute(
            "UPDATE images SET faces_at = now(), faces_error = %s WHERE id = %s AND faces_at IS NULL",
            (error, image_id),
        )
        if cur.rowcount == 0:
            return False
        conn.execute("DELETE FROM faces WHERE image_id = %s", (image_id,))
        if faces:
            conn.cursor().executemany(
                "INSERT INTO faces (image_id, box, score, size_px, embedding, model)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                [(image_id, [float(v) for v in f.box], f.score, f.size_px, f.embedding.tolist(), MODEL) for f in faces],
            )
    return True


class Worker:
    """顔をまだ探していない写真を、古い順に1バッチずつ処理する。

    faces ワーカーは1つだけ動かすので、行を借りない（images.locked_until は thumbnailer・indexer が使う）。
    取得とデコードはスレッドで行い、検出と DB への書き込みはメインスレッドだけで行う。
    """

    def __init__(self, conn, fetch: Fetch, detect: Detect, pool: ThreadPoolExecutor,
                 batch: int, limit: int | None = None, auto_assign: bool = True) -> None:
        self.conn, self.fetch, self.detect, self.pool = conn, fetch, detect, pool
        self.batch, self.limit, self.auto_assign = batch, limit, auto_assign
        self.refs: References | None = None
        self.stats = {"images": 0, "faces": 0, "errors": 0, "assigned": 0, "sec": 0.0}

    def _load(self, row: dict) -> np.ndarray:
        return decode(self.fetch(row))

    def step(self) -> int:
        n = self.batch
        if self.limit is not None:
            n = min(n, self.limit - self.stats["images"])
            if n <= 0:
                return 0
        rows = self.conn.execute(
            "SELECT id, sha256 FROM images WHERE faces_at IS NULL AND status IN ('thumbnailed', 'indexed')"
            " ORDER BY created_at LIMIT %s",
            (n,),
        ).fetchall()
        if not rows:
            return 0
        t = time.perf_counter()
        found = done = 0
        for row, fut in [(r, self.pool.submit(self._load, r)) for r in rows]:
            try:
                faces = self.detect(fut.result())
            except httpx.TransportError as e:
                # api が起動中・再起動中。写真のせいではないので記録せず、少し待ってから同じ写真をやり直す
                log.warning("api につながりません（%s）。待ってからやり直します", type(e).__name__)
                break
            except Exception as e:  # 削除された・壊れたプレビューなど。写真の ID や中身はログに出さない
                self.stats["errors"] += 1
                save(self.conn, row["id"], [], type(e).__name__)
                done += 1
                continue
            if save(self.conn, row["id"], faces):
                found += len(faces)
            done += 1
        if done == 0:
            return 0
        if self.auto_assign and found:
            # 名前の付いた人に、この写真たちの顔を結び付ける（ADR 0025）
            self.refs = refresh_references(self.conn, self.refs)
            ids = [r["id"] for r in rows[:done]]
            self.stats["assigned"] += sum(assign_faces(self.conn, self.refs, image_ids=ids).values())
        self.stats["images"] += done
        self.stats["faces"] += found
        self.stats["sec"] += time.perf_counter() - t
        log.info("%d 枚で顔 %d 個（累計 %d 枚・顔 %d 個・人に結び付けた顔 %d 個・失敗 %d 枚、%.2f 枚/s）",
                 done, found, self.stats["images"], self.stats["faces"], self.stats["assigned"],
                 self.stats["errors"], self.stats["images"] / self.stats["sec"])
        return done


# --- まとめる ------------------------------------------------------------------


def dbscan(x: np.ndarray, sim: float, min_samples: int, chunk: int = 512) -> np.ndarray:
    """長さ1のベクトルを cosine 類似度で DBSCAN の考え方でまとめ、まとまりの番号を返す（まとまらなければ -1）。

    - 類似度が sim 以上の顔（自分を含む）が min_samples 個以上ある顔を「核」とし、核どうしのつながりで1つのまとまりにする
    - 核でない顔は、sim 以上でいちばん近い核のまとまりに入れる
    - 番号は大きいまとまりから 1, 2, … と振る
    近い顔の一覧をメモリに持たず、ブロックごとに計算し直す（顔が5万個でも数百MBで済む）。
    """
    n = len(x)
    labels = np.full(n, -1, dtype=np.int64)
    if n == 0:
        return labels
    x = np.ascontiguousarray(x, dtype=np.float32)
    counts = np.empty(n, dtype=np.int64)
    for i in range(0, n, chunk):
        counts[i:i + chunk] = (x[i:i + chunk] @ x.T >= sim).sum(axis=1)
    core = np.flatnonzero(counts >= min_samples)
    if len(core) == 0:
        return labels
    xc = x[core]
    m = len(core)
    # 核どうしのつながり: 隣の核のうち最小の番号をもらう、を変わらなくなるまで繰り返す
    lab = np.arange(m, dtype=np.int32)
    while True:
        new = np.empty_like(lab)
        for i in range(0, m, chunk):
            adj = xc[i:i + chunk] @ xc.T >= sim
            new[i:i + chunk] = np.where(adj, lab[None, :], np.int32(m)).min(axis=1)
        while True:  # 番号の番号をたどって、早く収束させる
            nxt = new[new]
            if np.array_equal(nxt, new):
                break
            new = nxt
        if np.array_equal(new, lab):
            break
        lab = new
    labels[core] = lab
    border = np.flatnonzero(counts < min_samples)
    for i in range(0, len(border), chunk):
        idx = border[i:i + chunk]
        s = x[idx] @ xc.T
        best = s.argmax(axis=1)
        ok = s[np.arange(len(idx)), best] >= sim
        labels[idx[ok]] = lab[best[ok]]
    # 大きい順に 1, 2, … と振り直す
    ids, sizes = np.unique(labels[labels >= 0], return_counts=True)
    order = ids[np.argsort(-sizes, kind="stable")]
    remap = np.full(m, -1, dtype=np.int64)
    remap[order] = np.arange(1, len(order) + 1)
    out = np.full(n, -1, dtype=np.int64)
    out[labels >= 0] = remap[labels[labels >= 0]]
    return out


def summarize(labels: np.ndarray) -> dict:
    """まとまり方を数だけで表す（顔や写真を特定できる情報は入れない）。"""
    sizes = np.bincount(labels[labels > 0])[1:] if (labels > 0).any() else np.array([], dtype=np.int64)
    sizes = np.sort(sizes[sizes > 0])[::-1]
    buckets = {"100以上": (100, np.inf), "20〜99": (20, 99), "5〜19": (5, 19), "2〜4": (2, 4), "1": (1, 1)}
    return {
        "faces": int(len(labels)),
        "clusters": int(len(sizes)),
        "unclustered": int((labels < 0).sum()),
        "sizes_top10": sizes[:10].tolist(),
        "clusters_by_size": {k: int(((sizes >= lo) & (sizes <= hi)).sum()) for k, (lo, hi) in buckets.items()},
    }


def _matrix(rows: list[dict]) -> np.ndarray:
    """行の embedding を (行数, 次元) の行列にする（0行でも形を保つ）。"""
    if not rows:
        return np.zeros((0, 128), dtype=np.float32)
    return np.array([r["embedding"] for r in rows], dtype=np.float32)


def load_for_clustering(conn) -> tuple[list[int], np.ndarray]:
    rows = conn.execute(
        "SELECT id, embedding FROM faces WHERE size_px >= %s AND score >= %s AND model = %s"
        " AND person_id IS NULL ORDER BY id",  # 名前を付けた顔はまとめ直さない
        (ASSIGN_MIN_PX, ASSIGN_MIN_SCORE, MODEL),
    ).fetchall()
    return [r["id"] for r in rows], _matrix(rows)


def write_clusters(conn, ids: list[int], labels: np.ndarray) -> None:
    keep = labels > 0
    with conn.transaction():
        conn.execute("UPDATE faces SET cluster = NULL WHERE cluster IS NOT NULL")
        conn.execute(
            "UPDATE faces f SET cluster = v.c FROM unnest(%s::bigint[], %s::int[]) AS v(id, c) WHERE f.id = v.id",
            ([i for i, k in zip(ids, keep, strict=True) if k], labels[keep].tolist()),
        )


# --- 名前の付いた人に、新しい顔を結び付ける ---------------------------------------

ASSIGN_SIM = DEFAULT_SIM  # いちばん近い人の顔との類似度の下限（まとめるときと同じ）
ASSIGN_MARGIN = 0.1  # 2番目に近い別の人との差の下限。似た家族の顔を取り違えないようにする
ASSIGN_VOTES = 2  # その人の顔のうち、ASSIGN_SIM 以上のものがこの数以上（1つの顔だけに似ている、を避ける）


@dataclass
class References:
    """名前の付いた人の確認済みの顔（まとまりに名前を付けた・手で結び付けた）。自動で結び付けた顔は含めない。"""

    person_ids: np.ndarray
    x: np.ndarray
    signature: tuple


def _references_signature(conn) -> tuple:
    r = conn.execute(
        "SELECT count(*) AS n, coalesce(sum(person_id), 0) AS s, coalesce(max(id), 0) AS m"
        " FROM faces WHERE assigned_by IN ('cluster', 'manual')"
    ).fetchone()
    return (r["n"], int(r["s"]), r["m"])


def load_references(conn) -> References:
    sig = _references_signature(conn)
    rows = conn.execute(
        "SELECT person_id, embedding FROM faces"
        " WHERE assigned_by IN ('cluster', 'manual') AND person_id IS NOT NULL AND model = %s",
        (MODEL,),
    ).fetchall()
    return References(np.array([r["person_id"] for r in rows], dtype=np.int64), _matrix(rows), sig)


def refresh_references(conn, refs: References | None) -> References:
    """名前を付けた・外したなどで確認済みの顔が変わっていれば、読み直す。"""
    if refs is not None and refs.signature == _references_signature(conn):
        return refs
    return load_references(conn)


def decide(sims: np.ndarray, person_ids: np.ndarray, rejected: list[set[int]]) -> list[int | None]:
    """顔ごとに、結び付ける人を決める（決められなければ None）。sims は (顔, 確認済みの顔) の類似度。"""
    persons = np.unique(person_ids)
    if len(persons) == 0:
        return [None] * len(sims)
    best = np.empty((len(sims), len(persons)), dtype=np.float32)
    votes = np.empty((len(sims), len(persons)), dtype=np.int64)
    for k, p in enumerate(persons):
        sub = sims[:, person_ids == p]
        best[:, k] = sub.max(axis=1)
        votes[:, k] = (sub >= ASSIGN_SIM).sum(axis=1)
    out: list[int | None] = []
    for i in range(len(sims)):
        order = np.argsort(-best[i])
        top = order[0]
        second = best[i, order[1]] if len(persons) > 1 else -1.0
        ok = (best[i, top] >= ASSIGN_SIM and votes[i, top] >= ASSIGN_VOTES
              and best[i, top] - second >= ASSIGN_MARGIN and int(persons[top]) not in rejected[i])
        out.append(int(persons[top]) if ok else None)
    return out


def assign_faces(conn, refs: References, image_ids: list | None = None, dry_run: bool = False,
                 chunk: int = 1024) -> dict[int, int]:
    """名前のない、まとめる対象の大きさの顔を、名前の付いた人に結び付ける。人ごとの数を返す。"""
    if len(refs.person_ids) == 0:
        return {}
    sql = (
        "SELECT f.id, f.embedding, coalesce(array_agg(n.person_id) FILTER (WHERE n.person_id IS NOT NULL), '{}')"
        " AS rejected FROM faces f LEFT JOIN face_not_person n ON n.face_id = f.id"
        " WHERE f.person_id IS NULL AND f.size_px >= %s AND f.score >= %s AND f.model = %s"
    )
    params: list = [ASSIGN_MIN_PX, ASSIGN_MIN_SCORE, MODEL]
    if image_ids is not None:
        sql += " AND f.image_id = ANY(%s)"
        params.append(image_ids)
    rows = conn.execute(sql + " GROUP BY f.id ORDER BY f.id", params).fetchall()
    pairs: list[tuple[int, int]] = []
    for i in range(0, len(rows), chunk):
        part = rows[i:i + chunk]
        x = np.array([r["embedding"] for r in part], dtype=np.float32)
        chosen = decide(x @ refs.x.T, refs.person_ids, [set(r["rejected"]) for r in part])
        pairs += [(r["id"], p) for r, p in zip(part, chosen, strict=True) if p is not None]
    if pairs and not dry_run:
        conn.execute(
            "UPDATE faces f SET person_id = v.p, assigned_by = 'auto'"
            " FROM unnest(%s::bigint[], %s::bigint[]) AS v(id, p) WHERE f.id = v.id AND f.person_id IS NULL",
            ([a for a, _ in pairs], [b for _, b in pairs]),
        )
    counts: dict[int, int] = {}
    for _, p in pairs:
        counts[p] = counts.get(p, 0) + 1
    return counts


# --- コマンド -------------------------------------------------------------------


def stats(conn) -> dict:
    img = conn.execute(
        """
        SELECT count(*) FILTER (WHERE faces_at IS NULL AND status IN ('thumbnailed', 'indexed')) AS todo,
               count(*) FILTER (WHERE faces_at IS NOT NULL AND faces_error IS NULL) AS done,
               count(*) FILTER (WHERE faces_error IS NOT NULL) AS errors
        FROM images
        """
    ).fetchone()
    per = conn.execute(
        """
        SELECT CASE WHEN n >= 6 THEN '6以上' WHEN n >= 3 THEN '3〜5' ELSE n::text END AS k, count(*) AS images
        FROM (SELECT i.id, count(f.id) AS n FROM images i LEFT JOIN faces f ON f.image_id = i.id
              WHERE i.faces_at IS NOT NULL AND i.faces_error IS NULL GROUP BY i.id) t
        GROUP BY 1 ORDER BY 1
        """
    ).fetchall()
    f = conn.execute(
        """
        SELECT count(*) AS faces,
               count(*) FILTER (WHERE size_px >= %s AND score >= %s) AS assignable,
               count(*) FILTER (WHERE cluster IS NOT NULL) AS clustered,
               count(DISTINCT cluster) AS clusters,
               count(*) FILTER (WHERE person_id IS NOT NULL) AS with_person,
               count(*) FILTER (WHERE assigned_by = 'auto') AS auto_assigned
        FROM faces
        """,
        (ASSIGN_MIN_PX, ASSIGN_MIN_SCORE),
    ).fetchone()
    return {"images": dict(img), "faces_per_image": {r["k"]: r["images"] for r in per}, "faces": dict(f)}


def _print(obj: dict) -> None:
    import json

    print(json.dumps(obj, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("worker", help="顔をまだ探していない写真を処理する")
    w.add_argument("--batch", type=int, default=16, help="1回に処理する枚数")
    w.add_argument("--load-threads", type=int, default=2, help="プレビューの取得・デコードのスレッド数")
    w.add_argument("--limit", type=int, help="この枚数を処理したら終わる（時間を測るとき）")
    w.add_argument("--exit-when-empty", action="store_true", help="処理するものがなくなったら終了する")
    c = sub.add_parser("cluster", help="顔をまとめる")
    c.add_argument("--sim", type=float, default=DEFAULT_SIM, help="同じ人とみなす cosine 類似度")
    c.add_argument("--min-samples", type=int, default=DEFAULT_MIN_SAMPLES)
    c.add_argument("--sweep", help="カンマ区切りのしきい値ごとに、まとまり方の数だけを出す（書き込まない）")
    a = sub.add_parser("assign", help="名前のない顔を、名前の付いた人に結び付ける（既存の写真に一度だけ）")
    a.add_argument("--dry-run", action="store_true", help="数だけ出して、書き込まない")
    sub.add_parser("stats", help="処理の進み具合と顔の数")
    sub.add_parser("retry", help="探せなかった写真を、もう一度探す対象に戻す")
    p = sub.add_parser("purge-all", help="顔のデータを全部消す（先に faces ワーカーを止める）")
    p.add_argument("--yes", action="store_true", help="確認のため必須")
    args = ap.parse_args(argv)
    setup_logging()
    settings = get_settings()

    with db.connect() as conn:
        db.migrate(conn)
        if args.cmd == "worker":
            t0 = time.perf_counter()
            model = FaceModel(settings.face_model_dir)
            log.info("顔のモデルを読み込みました %.1fs model=%s", time.perf_counter() - t0, MODEL)
            fetch = from_api(settings.originals_url) if settings.originals_url else from_storage(storage.get_storage())
            stopper = Stopper()
            with ThreadPoolExecutor(args.load_threads, thread_name_prefix="load") as pool:
                worker = Worker(conn, fetch, model.detect, pool, args.batch, args.limit)
                run_loop(worker.step, stopper, idle_sleep=10.0,
                         exit_when_empty=args.exit_when_empty or args.limit is not None)
            log.info("faces ワーカーを終了しました（%d 枚・顔 %d 個・失敗 %d 枚）",
                     worker.stats["images"], worker.stats["faces"], worker.stats["errors"])
        elif args.cmd == "cluster":
            t0 = time.perf_counter()
            ids, x = load_for_clustering(conn)
            log.info("まとめる顔 %d 個を読み込みました %.1fs", len(ids), time.perf_counter() - t0)
            if args.sweep:
                for s in (float(v) for v in args.sweep.split(",")):
                    t = time.perf_counter()
                    _print({"sim": s, "min_samples": args.min_samples,
                            **summarize(dbscan(x, s, args.min_samples)), "sec": round(time.perf_counter() - t, 1)})
                return
            t = time.perf_counter()
            labels = dbscan(x, args.sim, args.min_samples)
            write_clusters(conn, ids, labels)
            _print({"sim": args.sim, "min_samples": args.min_samples, **summarize(labels),
                    "sec": round(time.perf_counter() - t, 1)})
        elif args.cmd == "assign":
            refs = load_references(conn)
            counts = assign_faces(conn, refs, dry_run=args.dry_run)
            _print({"dry_run": args.dry_run, "references": int(len(refs.person_ids)),
                    "people": int(len(np.unique(refs.person_ids))), "assigned": sum(counts.values()),
                    "per_person": sorted(counts.values(), reverse=True)})
        elif args.cmd == "stats":
            _print(stats(conn))
        elif args.cmd == "retry":
            n = conn.execute(
                "UPDATE images SET faces_at = NULL, faces_error = NULL WHERE faces_error IS NOT NULL").rowcount
            print(f"{n} 枚を、もう一度探す対象に戻しました")
        elif args.cmd == "purge-all":
            if not args.yes:
                sys.exit("顔のデータを全部消します。よければ --yes を付けて実行してください")
            with conn.transaction():
                n = conn.execute("DELETE FROM faces").rowcount
                conn.execute("UPDATE images SET faces_at = NULL, faces_error = NULL WHERE faces_at IS NOT NULL")
            print(f"顔 {n} 個を消しました（faces ワーカーを動かすと、また探し始めます）")


if __name__ == "__main__":
    main()
