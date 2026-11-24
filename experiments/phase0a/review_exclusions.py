"""アップロードしない写真を、ブラウザで確認して除外リストに保存する。

検索とOCR（ocr_scan.py）の結果を候補として並べ、本人がチェックを付ける。
サーバーはこのMacの中（127.0.0.1）だけで動き、写真は外に出ない。チェックするたびに保存する。

例:
    uv run python review_exclusions.py /Volumes/VSL/runs/2b-1024 --list /Volumes/VSL/exclude/exclude.jsonl
    uv run python review_exclusions.py /Volumes/VSL/runs/2b-1024 --list /Volumes/VSL/exclude/exclude.jsonl --extra-query 水着
"""

from __future__ import annotations

import argparse
import html
import io
import json
import os
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np

import common
from search import thumbnail

QUERIES = [
    "マイナンバーカード", "運転免許証", "パスポート", "健康保険証", "在留カード", "身分証明書",
    "クレジットカード", "キャッシュカード", "銀行の通帳", "暗証番号が書かれたメモ",
    "パスワードが表示された画面", "パスワードのメモ", "2要素認証の復旧コード", "認証用のQRコード",
    "給与明細", "源泉徴収票",
]
PAGE_SIZE = 200
STOP_AFTER = 100  # 最後の該当以降、この枚数を確認して該当がなければ終了の目安
# 編集後のコピー（IMG_E1234）などを、原本（IMG_1234）と同じ写真として扱う。
# ファイル名の番号は9999の次に0001へ戻り、別の年の写真と番号が重なる（IMG_1234 1.HEIC など）。
# 編集後のコピーは原本と作成日時が同じなので、日時も比べる
SAME_PHOTO = re.compile(r"^IMG_[EO]?(\d+)", re.IGNORECASE)
SAME_PHOTO_MAX_GAP_SEC = 10


def photo_key(path: str) -> tuple[str, str] | None:
    p = Path(path)
    m = SAME_PHOTO.match(p.name)
    return (str(p.parent), m.group(1)) if m else None


class Review:
    """候補の順位と、チェックの状態を持つ。"""

    def __init__(self, run_dir: Path, list_path: Path, model, instruction: str, queries: list[str]):
        self.lock = threading.Lock()
        self.run_dir = run_dir
        self.list_path = list_path
        self.embeddings, manifest, _ = common.load_run(run_dir)

        # 同じ内容のファイルは1枚として扱う
        self.index_of: dict[str, int] = {}
        for i, m in enumerate(manifest):
            self.index_of.setdefault(m["sha256"], i)
        self.manifest = manifest
        self.by_key: dict[tuple[str, str], dict[str, float]] = {}
        for m in manifest:
            key = photo_key(m["path"])
            if key:
                self.by_key.setdefault(key, {})[m["sha256"]] = common.birth(Path(m["path"]))

        self.ocr = {r["sha256"]: r for r in common.read_jsonl(run_dir / "ocr.jsonl")}
        self.ocr_missing = sum(sha not in self.ocr for sha in self.index_of)
        self._rank(model, instruction, queries)

        # 処理できず候補に並べられない画像は、確認できないので除外しておく
        processed = {m["path"] for m in manifest}
        self.unprocessed: dict[str, str] = {}
        for row in common.read_jsonl(run_dir / "errors.jsonl"):
            p = Path(row["path"])
            if row["path"] not in processed and p.exists():
                self.unprocessed[common.sha256_file(p)] = p.name

        self.reviewed_path = run_dir / "exclusion_reviewed.json"
        self.reviewed: set[str] = set(json.loads(self.reviewed_path.read_text())) if self.reviewed_path.exists() else set()
        self.manual: set[str] = set()
        self.others: dict[str, dict] = {}  # この run にない既存の項目。消さずに残す
        auto: set[str] = set()
        for item in common.read_jsonl(list_path):
            if item["sha256"] not in self.index_of and item.get("reason") != "unprocessed":
                self.others[item["sha256"]] = item
            elif item.get("reason") == "manual":
                self.manual.add(item["sha256"])
            elif item.get("reason") == "same_photo":
                auto.add(item["sha256"])
        # 自動で除外していた写真は本人が判断していないので、除外が外れたら未確認に戻す
        released = (auto - set(self.excluded())) & self.reviewed
        if released:
            self.reviewed -= released
            self.save_reviewed()
            print(f"自動の除外が外れた {len(released)} 枚を未確認に戻しました。")
        self.save()

    def _rank(self, model, instruction: str, queries: list[str]) -> None:
        q = model.encode(queries, prompt=instruction, convert_to_numpy=True).astype(np.float32)
        scores = self.embeddings @ q.T
        self.score = scores.max(axis=1)
        self.best_query = [queries[j] for j in scores.argmax(axis=1)]

        def has_ocr_flag(sha: str) -> bool:
            row = self.ocr.get(sha)
            return bool(row and (row["hits"] or row.get("error")))

        order = sorted(self.index_of.items(), key=lambda kv: (not has_ocr_flag(kv[0]), -self.score[kv[1]]))
        self.ranked = [sha for sha, _ in order]
        self.ocr_count = sum(has_ocr_flag(sha) for sha in self.ranked)

    def excluded(self) -> dict[str, str]:
        """除外する SHA-256 と、その理由を返す。"""
        result = {sha: "manual" for sha in self.manual}
        for sha in self.manual:
            key = photo_key(self.manifest[self.index_of[sha]]["path"])
            group = self.by_key.get(key, {}) if key else {}
            for other, t in group.items():
                if abs(t - group[sha]) <= SAME_PHOTO_MAX_GAP_SEC:
                    result.setdefault(other, "same_photo")
        for sha in self.unprocessed:
            result.setdefault(sha, "unprocessed")
        return result

    def save(self) -> None:
        items = [self.others[sha] for sha in sorted(self.others)]
        for sha, reason in sorted(self.excluded().items()):
            if sha in self.index_of:
                name = Path(self.manifest[self.index_of[sha]]["path"]).name
            else:
                name = self.unprocessed[sha]
            items.append({"sha256": sha, "name": name, "reason": reason})
        self.list_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.list_path.with_name(self.list_path.name + ".tmp")
        tmp.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items))
        os.replace(tmp, self.list_path)  # 書き込み中に止まっても壊さない

    def toggle(self, sha: str, checked: bool) -> None:
        with self.lock:
            if sha not in self.index_of:
                raise KeyError(sha)
            if checked:
                self.manual.add(sha)
            else:
                self.manual.discard(sha)
            self.save()

    def mark_reviewed(self, shas: list[str]) -> None:
        with self.lock:
            self.reviewed.update(s for s in shas if s in self.index_of)
            self.save_reviewed()

    def save_reviewed(self) -> None:
        tmp = self.reviewed_path.with_name(self.reviewed_path.name + ".tmp")
        tmp.write_text(json.dumps(sorted(self.reviewed)))
        os.replace(tmp, self.reviewed_path)

    def similar(self) -> list[str]:
        """チェックした写真に似ていて、まだ確認していない写真を返す。"""
        if not self.manual:
            return []
        idx = [self.index_of[s] for s in self.manual]
        sim = (self.embeddings @ self.embeddings[idx].T).max(axis=1)
        excluded = self.excluded()
        shas = [s for s in self.index_of if s not in excluded and s not in self.reviewed]
        shas.sort(key=lambda s: -sim[self.index_of[s]])
        return shas[:PAGE_SIZE]

    def progress(self) -> dict:
        excluded = self.excluded()
        pending_ocr = sum(s not in self.reviewed and s not in excluded for s in self.ranked[: self.ocr_count])
        rest = self.ranked[self.ocr_count :]
        # 自動で除外した編集後のコピーは、原本から離れた順位に並ぶことがあるので数えない
        last_hit = max((i for i, s in enumerate(rest) if s in self.manual), default=-1)
        clean = sum(s in self.reviewed for s in rest[last_hit + 1 :])
        return {
            "excluded": len(excluded),
            "reviewed": len(self.reviewed),
            "total": len(self.ranked),
            "pending_ocr": pending_ocr,
            "clean": clean,
        }


PAGE_CSS = """
body{font-family:-apple-system,sans-serif;margin:16px;color:#222}
header{position:sticky;top:0;background:#fff;padding:8px 0;border-bottom:1px solid #ccc;z-index:1}
.note{color:#b00020;font-weight:600}
.g{display:flex;flex-wrap:wrap;gap:10px;margin-top:12px}
.c{width:180px;font-size:11px;word-break:break-all;border:3px solid transparent;padding:2px}
.c.on{border-color:#b00020;background:#fdecea}
.c.seen{opacity:.65}
.c.on.seen{opacity:1}
img{width:180px;height:180px;object-fit:contain;background:#eee;display:block}
label{display:block;font-size:13px;margin:4px 0;font-weight:600}
button{font-size:14px;padding:6px 12px}
nav a{margin-right:12px}
"""

PAGE_JS = """
async function post(path, body) {
  const r = await fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}
function apply(state) {
  const excluded = new Set(state.excluded_shas), manual = new Set(state.manual_shas);
  document.querySelectorAll('.c').forEach(c => {
    const box = c.querySelector('input'), on = excluded.has(c.dataset.sha);
    box.checked = on;
    box.disabled = on && !manual.has(c.dataset.sha);
    c.classList.toggle('on', on);
  });
  document.getElementById('progress').textContent = state.summary;
}
document.querySelectorAll('.c input').forEach(box => box.addEventListener('change', async e => {
  const sha = e.target.closest('.c').dataset.sha;
  try { apply(await post('toggle', {sha, checked: e.target.checked})); }
  catch (err) { alert('保存できませんでした: ' + err.message); location.reload(); }
}));
document.getElementById('done').addEventListener('click', async () => {
  const shas = [...document.querySelectorAll('.c')].map(c => c.dataset.sha);
  try { await post('reviewed', {shas}); location.href = document.getElementById('done').dataset.next; }
  catch (err) { alert('保存できませんでした: ' + err.message); }
});
"""


def summary(p: dict) -> str:
    return (
        f"除外 {p['excluded']} 枚 / 確認済み {p['reviewed']} / {p['total']} 枚 / "
        f"OCR候補の未確認 {p['pending_ocr']} 枚 / 最後の該当以降 {p['clean']} 枚確認して該当なし（目安 {STOP_AFTER} 枚）"
    )


class Server(ThreadingHTTPServer):
    request_queue_size = 128  # 1ページで多数のサムネイルを同時に取得するため


def make_handler(review: Review, token: str):
    prefix = f"/{token}/"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:  # 標準出力にファイル情報を流さない
            pass

        def send(self, body: bytes, ctype: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def state(self) -> None:
            excluded = review.excluded()
            self.send(json.dumps({
                "excluded_shas": sorted(excluded),
                "manual_shas": sorted(review.manual),
                "summary": summary(review.progress()),
            }).encode(), "application/json")

        def do_GET(self) -> None:
            url = urlparse(self.path)
            if not url.path.startswith(prefix):
                return self.send(b"not found", "text/plain", 404)
            route = url.path[len(prefix) :]
            try:
                if route == "":
                    page = int(parse_qs(url.query).get("page", ["0"])[0])
                    return self.send(self.page(page), "text/html; charset=utf-8")
                if route == "similar":
                    return self.send(self.similar_page(), "text/html; charset=utf-8")
                kind, _, sha = route.partition("/")
                if kind in ("thumb", "full") and sha in review.index_of:
                    entry = review.manifest[review.index_of[sha]]
                    if kind == "thumb":
                        thumbnail(review.run_dir, entry)
                        data = (review.run_dir / "thumbs" / f"{sha[:16]}.jpg").read_bytes()
                    else:
                        im, _ = common.load_image(Path(entry["path"]), 1600)
                        buf = io.BytesIO()
                        im.save(buf, "JPEG", quality=85)
                        data = buf.getvalue()
                    return self.send(data, "image/jpeg")
            except Exception as e:
                return self.send(repr(e).encode(), "text/plain; charset=utf-8", 500)
            self.send(b"not found", "text/plain", 404)

        def do_POST(self) -> None:
            url = urlparse(self.path)
            if not url.path.startswith(prefix):
                return self.send(b"not found", "text/plain", 404)
            route = url.path[len(prefix) :]
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                if route == "toggle":
                    review.toggle(body["sha"], bool(body["checked"]))
                elif route == "reviewed":
                    review.mark_reviewed(list(body["shas"]))
                else:
                    return self.send(b"not found", "text/plain", 404)
            except Exception as e:
                return self.send(repr(e).encode(), "text/plain; charset=utf-8", 400)
            self.state()

        def render(self, shas: list[str], title: str, nav: str, next_href: str) -> bytes:
            excluded = review.excluded()
            cards = []
            for sha in shas:
                i = review.index_of[sha]
                name = Path(review.manifest[i]["path"]).name
                ocr = review.ocr.get(sha, {})
                reasons = [f"OCR: {h}" for h in ocr.get("hits", [])]
                if ocr.get("error"):
                    reasons.append("OCR失敗")
                reasons.append(f"{review.best_query[i]} {review.score[i]:.3f}")
                on = sha in excluded
                disabled = " disabled" if on and sha not in review.manual else ""
                classes = "c" + (" on" if on else "") + (" seen" if sha in review.reviewed else "")
                cards.append(
                    f"<div class='{classes}' data-sha='{sha}'>"
                    f"<a href='full/{sha}' target='_blank'><img loading='lazy' src='thumb/{sha}'></a>"
                    f"<label><input type='checkbox'{' checked' if on else ''}{disabled}> 除外する</label>"
                    f"{html.escape(name)}<br>{html.escape(' / '.join(reasons))}</div>"
                )
            warnings = []
            if review.ocr_missing:
                warnings.append(f"OCRが未実施の画像が {review.ocr_missing} 枚あります。")
            if review.unprocessed:
                warnings.append(f"読み込めなかった画像 {len(review.unprocessed)} 枚は自動で除外しています。")
            note = f"<p class='note'>{' '.join(warnings)}</p>" if warnings else ""
            return (
                f"<!doctype html><meta charset='utf-8'><title>{html.escape(title)}</title><style>{PAGE_CSS}</style>"
                f"<header><strong>{html.escape(title)}</strong> {nav}"
                f"<div id='progress'>{html.escape(summary(review.progress()))}</div>{note}</header>"
                f"<div class='g'>{''.join(cards)}</div>"
                f"<p><button id='done' data-next='{next_href}'>このページを確認済みにして次へ</button></p>"
                f"<script>{PAGE_JS}</script>"
            ).encode()

        def page(self, page: int) -> bytes:
            last = max(len(review.ranked) - 1, 0) // PAGE_SIZE
            page = min(max(page, 0), last)
            shas = review.ranked[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
            nav = "<nav>"
            if page > 0:
                nav += f"<a href='./?page={page - 1}'>前へ</a>"
            nav += f"{page + 1} / {last + 1} ページ <a href='similar'>チェックした写真に似たものを見る</a></nav>"
            return self.render(shas, "候補の確認", nav, f"./?page={min(page + 1, last)}")

        def similar_page(self) -> bytes:
            nav = "<nav><a href='./'>候補の確認に戻る</a></nav>"
            return self.render(review.similar(), "チェックした写真に似たもの", nav, "similar")

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("--list", type=Path, required=True, help="除外リストの保存先（JSONL）")
    ap.add_argument("--extra-query", action="append", default=[], help="候補を探す語を追加する（複数指定可）")
    ap.add_argument("--port", type=int, default=0, help="0で空いているポートを使う")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--dtype", default=None, help="省略時は run と同じ dtype（cpu なら fp32）")
    ap.add_argument("--instruction", default=common.QUERY_INSTRUCTION)
    args = ap.parse_args()

    if not str(args.run_dir.resolve()).startswith("/Volumes/"):
        print(f"注意: {args.run_dir} は外付けSSD上にありません。縮小画像がここに保存されます。")

    meta = json.loads((args.run_dir / "meta.json").read_text())
    device = common.pick_device(args.device)
    dtype = args.dtype or ("fp32" if device == "cpu" else meta["dtype"])
    model = common.load_model(meta["model_id"], device, dtype)
    review = Review(args.run_dir, args.list, model, args.instruction, QUERIES + args.extra_query)
    del model

    token = secrets.token_urlsafe(16)
    server = Server(("127.0.0.1", args.port), make_handler(review, token))
    print(f"{review.progress()['total']} 枚 / OCR候補 {review.ocr_count} 枚 / 除外リスト {args.list}")
    print(f"ブラウザで開いてください: http://127.0.0.1:{server.server_address[1]}/{token}/")
    print("終了は Ctrl-C です。チェックはその都度保存されます。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    print(f"\n除外 {review.progress()['excluded']} 枚を {args.list} に保存しました。")


if __name__ == "__main__":
    main()
