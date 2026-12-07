"""import-cli: Mac の写真フォルダを一括で取り込む・完全削除する（要件 F-02、F-11）。

取り込み:
    vsl-import upload /Volumes/VSL/iphone-export --api http://localhost:8080 \\
        --exclude /Volumes/VSL/exclude/exclude.jsonl

写真アプリの日付（ファイルの更新日時）を送る（「写真」のタブの並びに使う。送るのは SHA-256 と日時だけ）:
    vsl-import file-times /Volumes/VSL/iphone-export --api http://localhost:8080

完全削除（除外リストにも追加する）:
    vsl-import purge <画像ID または SHA-256> ... --api http://localhost:8080 \\
        --exclude /Volumes/VSL/exclude/exclude.jsonl

- 除外リストの写真は送らない。登録済みの写真も送らない（中断しても、もう一度実行すれば続きから）
- 全件を送る前に、security.md の投入前チェックリストを終えること（要件 N-11）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from vsl.ids import sha256_stream

IMAGE_EXTS = {".heic", ".heif", ".jpg", ".jpeg", ".png", ".webp"}
BATCH_FILES = 8
BATCH_BYTES = 64 * 1024 * 1024


# --- 除外リスト・ハッシュのキャッシュ ----------------------------------------


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text().splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass  # 書き込み途中で切れた最後の行
    return rows


def append_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def load_excluded(path: Path | None) -> set[str]:
    if path is None:
        return set()
    if not path.exists():
        sys.exit(f"除外リストが見つかりません: {path}")
    return {r["sha256"] for r in read_jsonl(path)}


def hash_files(files: list[Path], cache_path: Path) -> dict[Path, str]:
    """SHA-256 を計算する。大きさと更新日時が同じなら、前回の結果を使う。"""
    cache = {(r["path"], r["size"], r["mtime"]): r["sha256"] for r in read_jsonl(cache_path)}
    out, new = {}, []
    t = time.monotonic()
    for i, p in enumerate(files, 1):
        st = p.stat()
        key = (str(p), st.st_size, st.st_mtime)
        sha = cache.get(key)
        if sha is None:
            with p.open("rb") as f:
                sha, _ = sha256_stream(f)
            new.append({"path": key[0], "size": key[1], "mtime": key[2], "sha256": sha})
            if len(new) >= 500:
                append_jsonl(cache_path, new)
                new = []
        out[p] = sha
        if time.monotonic() - t > 10:
            print(f"  ハッシュを計算中 {i}/{len(files)}", flush=True)
            t = time.monotonic()
    append_jsonl(cache_path, new)
    return out


# --- 取り込み -----------------------------------------------------------------


def find_images(root: Path) -> list[Path]:
    return sorted(
        p for p in root.rglob("*") if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in IMAGE_EXTS
    )


def batches(files: list[Path]) -> list[list[Path]]:
    out, cur, size = [], [], 0
    for p in files:
        s = p.stat().st_size
        if cur and (len(cur) >= BATCH_FILES or size + s > BATCH_BYTES):
            out.append(cur)
            cur, size = [], 0
        cur.append(p)
        size += s
    if cur:
        out.append(cur)
    return out


def send_batch(client: httpx.Client, batch: list[Path]) -> list[dict]:
    handles = [p.open("rb") for p in batch]
    try:
        files = [("files", (p.name, h)) for p, h in zip(batch, handles, strict=True)]
        res = client.post("/api/images", files=files, data={"source": "import"})
        res.raise_for_status()
        return res.json()["results"]
    finally:
        for h in handles:
            h.close()


def cmd_upload(args: argparse.Namespace) -> None:
    root: Path = args.dir.expanduser()
    excluded = load_excluded(args.exclude)
    files = find_images(root)
    cache = args.hash_cache or root.with_name(root.name + ".vsl-hashes.jsonl")
    print(f"画像 {len(files)} 枚 / 除外リスト {len(excluded)} 件")
    hashes = hash_files(files, cache)

    # 同じ内容のファイルは1回だけ送る
    by_sha: dict[str, Path] = {}
    for p in files:
        by_sha.setdefault(hashes[p], p)
    candidates = {sha: p for sha, p in by_sha.items() if sha not in excluded}
    skipped_excluded = len(by_sha) - len(candidates)

    with httpx.Client(base_url=args.api, timeout=600) as client:
        missing: list[str] = []
        shas = list(candidates)
        for i in range(0, len(shas), 5000):
            res = client.post("/api/images/check", json={"sha256": shas[i : i + 5000]})
            res.raise_for_status()
            missing += res.json()["missing"]
        todo = [candidates[s] for s in missing]
        print(
            f"重複を除いて {len(by_sha)} 枚 / 除外 {skipped_excluded} 枚 / "
            f"登録済み {len(candidates) - len(todo)} 枚 / これから送る {len(todo)} 枚"
        )
        if not todo or args.dry_run:
            return
        if not args.yes:
            answer = input("security.md の投入前チェックリストは終わっていますか？ 送信するなら yes: ")
            if answer.strip() != "yes":
                print("中止しました。")
                return

        counts = {"new": 0, "duplicate": 0, "error": 0}
        done = 0
        with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            futures = {pool.submit(send_batch, client, b): b for b in batches(todo)}
            for fut in as_completed(futures):
                batch = futures[fut]
                try:
                    results = fut.result()
                except Exception as e:  # ネットワークの失敗など。もう一度実行すれば送り直す
                    counts["error"] += len(batch)
                    print(f"  送信に失敗しました（{len(batch)} 枚）: {type(e).__name__}", file=sys.stderr)
                else:
                    for r in results:
                        counts[r["result"]] += 1
                        if r["result"] == "error":
                            print(f"  {r['name']}: {r['error']}", file=sys.stderr)
                done += len(batch)
                print(f"  {done}/{len(todo)}  新規 {counts['new']} / 重複 {counts['duplicate']} / 失敗 {counts['error']}",
                      flush=True)
    if counts["error"]:
        print("失敗した分は、同じコマンドをもう一度実行すると送り直します。")


# --- 完全削除 -----------------------------------------------------------------


def cmd_purge(args: argparse.Namespace) -> None:
    if not args.exclude:
        sys.exit("--exclude を指定してください（削除した写真を除外リストに追加し、再び送らないようにするため）")
    with httpx.Client(base_url=args.api, timeout=60) as client:
        for target in args.targets:
            image_id = target
            if len(target) == 64:  # SHA-256 から ID を引く
                from vsl.ids import image_id as to_id

                image_id = str(to_id(target.lower()))
            meta = client.get(f"/api/images/{image_id}")
            if meta.status_code == 404:
                print(f"{target}: 見つかりません（削除済みかもしれません）")
                continue
            meta.raise_for_status()
            info = meta.json()
            if not args.yes:
                answer = input(f"{info['original_name']} を完全に削除します。よければ yes: ")
                if answer.strip() != "yes":
                    print("中止しました。")
                    continue
            res = client.delete(f"/api/images/{image_id}")
            res.raise_for_status()
            # 先に除外リストへ追加してから報告する（取り込み直しで再び送らない）
            append_jsonl(args.exclude, [{"sha256": info["sha256"], "name": info["original_name"], "reason": "purged"}])
            print(f"{info['original_name']}: 削除し、除外リストに追加しました")


# イメージキャプチャは、写真アプリの日付をファイルの更新日時にする（EXIF の撮影日時がある写真では、99.9% が2秒以内で一致した）
JST = timezone(timedelta(hours=9))
FILE_TIMES_BATCH = 500


def file_times(cache_rows: list[dict]) -> dict[str, str]:
    """ハッシュのキャッシュの行から、SHA-256 ごとの写真アプリの日付（日本時間、時差なし）を作る。同じ中身なら古い方。"""
    out: dict[str, float] = {}
    for r in cache_rows:
        sha, mtime = r.get("sha256"), r.get("mtime")
        if not sha or mtime is None or Path(r.get("path", "")).suffix.lower() not in IMAGE_EXTS:
            continue
        out[sha] = min(mtime, out.get(sha, mtime))
    return {sha: datetime.fromtimestamp(m, JST).replace(tzinfo=None).isoformat() for sha, m in out.items()}


def cmd_file_times(args: argparse.Namespace) -> None:
    root = args.dir.resolve()
    cache = args.hash_cache or root.with_name(root.name + ".vsl-hashes.jsonl")
    if not cache.exists():
        sys.exit(f"ハッシュのキャッシュが見つかりません: {cache}（upload を先に実行する）")
    times = file_times(read_jsonl(cache))
    items = [{"sha256": sha, "file_time": t} for sha, t in times.items()]
    print(f"{len(items)} 件の日付を送ります")
    updated, missing = 0, 0
    with httpx.Client(base_url=args.api, timeout=120) as client:
        for i in range(0, len(items), FILE_TIMES_BATCH):
            res = client.post("/api/images/file-times", json={"items": items[i:i + FILE_TIMES_BATCH]})
            res.raise_for_status()
            body = res.json()
            updated += body["updated"]
            missing += len(body["missing"])
            print(f"  {min(i + FILE_TIMES_BATCH, len(items))}/{len(items)}  書き込み {updated} / 未登録 {missing}")
    print(f"終わりました（書き込み {updated} 件、未登録 {missing} 件。未登録は除外リストの写真など）")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--api", default=os.environ.get("VSL_API", "http://localhost:8080"))
    sub = ap.add_subparsers(dest="cmd", required=True)

    up = sub.add_parser("upload", help="フォルダの写真を取り込む", parents=[common])
    up.add_argument("dir", type=Path)
    up.add_argument("--exclude", type=Path, help="除外リスト（review_exclusions.py の出力）")
    up.add_argument("--hash-cache", type=Path, help="SHA-256 のキャッシュ（既定はフォルダの隣）")
    up.add_argument("--concurrency", type=int, default=4)
    up.add_argument("--dry-run", action="store_true", help="件数を数えるだけで送らない")
    up.add_argument("--yes", action="store_true", help="確認せずに送る")
    up.set_defaults(func=cmd_upload)

    ft = sub.add_parser("file-times", help="写真アプリの日付（ファイルの更新日時）を送る", parents=[common])
    ft.add_argument("dir", type=Path)
    ft.add_argument("--hash-cache", type=Path, help="SHA-256 のキャッシュ（既定はフォルダの隣）")
    ft.set_defaults(func=cmd_file_times)

    pg = sub.add_parser("purge", help="写真を完全に削除し、除外リストに追加する", parents=[common])
    pg.add_argument("targets", nargs="+", help="画像ID または SHA-256")
    pg.add_argument("--exclude", type=Path, required=False)
    pg.add_argument("--yes", action="store_true")
    pg.set_defaults(func=cmd_purge)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
