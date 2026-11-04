"""run の全画像をMac内蔵のOCR（Vision）で読み、機密情報らしい語や番号を探す。

除外候補の洗い出し用（review_exclusions.py が結果を読む）。写真はMacの外に出ない。
読み取った文字列は保存せず、当たった語や番号の種類だけを記録する。
そのため語を追加した場合は、結果のファイルを消して再実行する。中断しても再実行で続きから処理する。

例:
    uv run python ocr_scan.py /Volumes/VSL/runs/2b-1024
    uv run python ocr_scan.py /Volumes/VSL/runs/2b-1024 --extra-keyword 社員番号
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
from pathlib import Path

import objc
import Vision
from Foundation import NSURL

import common

KEYWORDS = [
    "個人番号", "マイナンバー", "運転免許", "免許証", "旅券", "PASSPORT", "在留カード",
    "保険証", "被保険者", "基礎年金番号", "年金手帳",
    "キャッシュカード", "クレジットカード", "口座番号", "通帳", "暗証番号", "セキュリティコード",
    "パスワード", "PASSWORD", "リカバリーコード", "復旧コード", "バックアップコード", "RECOVERY CODE", "秘密鍵",
    "給与明細", "源泉徴収", "確定申告",
]


def my_number_valid(digits: str) -> bool:
    """マイナンバー（12桁）の検査用数字を確認する。"""
    total = 0
    for n, ch in enumerate(reversed(digits[:11]), 1):
        total += int(ch) * (n + 1 if n <= 6 else n - 5)
    rem = total % 11
    return int(digits[11]) == (0 if rem <= 1 else 11 - rem)


def luhn_valid(digits: str) -> bool:
    """クレジットカード番号の検査用数字（Luhn）を確認する。"""
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def find_hits(text: str, keywords: list[str]) -> list[str]:
    """文字列そのものは返さず、当たった語と番号の種類だけを返す。"""
    normalized = unicodedata.normalize("NFKC", text).upper()
    compact = re.sub(r"\s", "", normalized)
    hits = [k for k in keywords if re.sub(r"\s", "", k.upper()) in compact]
    # 区切りの空白やハイフンを無視して、ちょうどその桁数の数字列を探す
    numbers = [re.sub(r"\D", "", m) for m in re.findall(r"(?<![\d])\d(?:[ \-]?\d)+(?![\d])", normalized)]
    if any(len(n) == 12 and my_number_valid(n) for n in numbers):
        hits.append("(12桁の番号)")
    if any(len(n) == 16 and luhn_valid(n) for n in numbers):
        hits.append("(カード番号)")
    return hits


def recognize(path: Path) -> str:
    with objc.autorelease_pool():
        url = NSURL.fileURLWithPath_(str(path))
        handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLanguages_(["ja-JP", "en-US"])
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        ok, error = handler.performRequests_error_([request], None)
        if not ok:
            raise RuntimeError(str(error))
        lines = []
        for observation in request.results() or []:
            candidates = observation.topCandidates_(1)
            if candidates:
                lines.append(str(candidates[0].string()))
        return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("--extra-keyword", action="append", default=[], help="追加で探す語（複数指定可）")
    ap.add_argument("--limit", type=int, default=0, help="N枚だけ処理する（0で全件）")
    args = ap.parse_args()

    manifest = common.read_manifest(args.run_dir)
    out_path = args.run_dir / "ocr.jsonl"
    # 途中で止めて切れた最後の行を除いてから続きを書く。
    # 失敗した画像は次回やり直す（同じ画像の行は review_exclusions.py が後の行を使う）
    rows = common.repair_jsonl(out_path)
    done = {r["sha256"] for r in rows if not r.get("error")}
    todo = [m for m in manifest if m["sha256"] not in done]
    if args.limit:
        todo = todo[: args.limit]
    print(f"全 {len(manifest)} 枚 / 処理済み {len(done)} 枚 / 今回 {len(todo)} 枚")

    keywords = KEYWORDS + args.extra_keyword
    common.stop_on_signals()
    try:
        scan(todo, keywords, out_path)
    except KeyboardInterrupt:
        common.ignore_stop_signals()
        print("\n中断しました。同じコマンドで続きから再開できます。")
        sys.exit(130)


def scan(todo: list[dict], keywords: list[str], out_path: Path) -> None:
    found = failed = 0
    t0 = time.perf_counter()
    with out_path.open("a") as f:
        for n, m in enumerate(todo, 1):
            row = {"sha256": m["sha256"]}
            try:
                row["hits"] = find_hits(recognize(Path(m["path"])), keywords)
                found += bool(row["hits"])
            except Exception as e:  # 読めなかった画像は review_exclusions.py で候補の先頭に出す
                row["hits"] = []
                row["error"] = repr(e)
                failed += 1
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            if n % 100 == 0 or n == len(todo):
                rate = n / (time.perf_counter() - t0)
                print(f"  {n}/{len(todo)} 枚  {rate:.2f} 枚/s  残り約 {(len(todo) - n) / rate / 60:.1f} 分  該当 {found}  失敗 {failed}", flush=True)


if __name__ == "__main__":
    main()
