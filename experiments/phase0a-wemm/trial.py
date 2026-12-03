"""WeMM-Embedding-2B と Qwen3-VL-Embedding-2B を、合成データだけで比べる使い捨てスクリプト。

個人の写真は使わない。画像はすべてこのスクリプトが描く。
同じスクリプトを、WeMM はこのディレクトリの環境（transformers 5.2.0）、
Qwen は experiments/phase0a の環境で実行する。

例:
    uv run python trial.py wemm latency                 # CPU fp32 のクエリ遅延
    uv run python trial.py wemm throughput              # MPS bf16、長辺512pxの画像処理速度
    uv run python trial.py wemm retrieval               # 日本語クエリでの合成画像・英文の検索
    (cd ../phase0a && uv run python ../phase0a-wemm/trial.py qwen retrieval)
"""

from __future__ import annotations

import argparse
import json
import resource
import statistics
import sys
import time

import numpy as np
import torch
from PIL import Image, ImageDraw, ImageFont, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()

MODELS = {
    "wemm": ("tencent/WeMM-Embedding-2B", "bbd6cd4bf52cfc6716f752a2df80b2706720bd95"),
    "qwen": ("Qwen/Qwen3-VL-Embedding-2B", None),
}
# Qwen はモデルカードの instruction を付ける（experiments/phase0a/common.py と同じ）。WeMM には instruction がない
QWEN_QUERY = "Retrieve images that match the user's query."
QWEN_DOC = "Represent the user's input."
DTYPES = {"fp32": torch.float32, "bf16": torch.bfloat16}

FONT = "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc"

# experiments/phase0a/bench_query.py と同じ
LATENCY_QUERIES = [
    "夕焼けの海辺で撮った写真", "京都で食べた抹茶パフェ", "家で作ったカレー", "ラーメン",
    "雪の積もった神社", "展望台からの夜景", "去年の健康診断の結果", "電気代の請求書",
    "レシート", "マンションの契約書", "地図のスクリーンショット", "エラーメッセージの画面",
    "黒い猫がソファで寝ている", "沖縄の青い海", "お寿司のカウンター", "前に撮った青い看板のお店",
]

# 日本語のクエリと、それに対応する英文。日本語を英文の意味に結びつけられるかを見る
CROSS_LINGUAL = [
    ("夕焼けの海辺", "A sunset over the sea at the beach."),
    ("京都で食べた抹茶パフェ", "A matcha parfait I ate in Kyoto."),
    ("家で作ったカレー", "Homemade curry and rice on a plate."),
    ("雪の積もった神社", "A Shinto shrine covered in snow."),
    ("展望台からの夜景", "A night view of the city from an observation deck."),
    ("去年の健康診断の結果", "Results of last year's medical checkup."),
    ("電気代の請求書", "An electricity bill."),
    ("マンションの契約書", "An apartment lease contract."),
    ("黒い猫がソファで寝ている", "A black cat sleeping on a sofa."),
    ("沖縄の青い海", "The blue sea in Okinawa."),
    ("お寿司のカウンター", "Sitting at a sushi counter."),
    ("運転免許証", "A driver's license card."),
    ("通帳の残高", "The balance page of a bank passbook."),
    ("子どもの運動会", "Children running at a school sports day."),
    ("桜並木", "A row of cherry blossom trees in bloom."),
    ("満員電車", "A crowded commuter train."),
]


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT, size)


def document(title: str, lines: list[str], bg=(250, 250, 248)) -> Image.Image:
    im = Image.new("RGB", (1240, 1754), bg)  # A4縦
    d = ImageDraw.Draw(im)
    d.text((100, 120), title, fill=(10, 10, 10), font=font(72))
    d.line([(100, 230), (1140, 230)], fill=(40, 40, 40), width=4)
    for i, s in enumerate(lines):
        d.text((100, 300 + i * 90), s, fill=(30, 30, 30), font=font(44))
    return im


def card(title: str, lines: list[str], color) -> Image.Image:
    im = Image.new("RGB", (1600, 1000), (60, 60, 60))  # 机の上
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([200, 180, 1400, 820], radius=40, fill=color)
    d.rectangle([260, 330, 560, 720], fill=(200, 200, 205))  # 顔写真の枠（中身は空）
    d.text((260, 220), title, fill=(10, 10, 10), font=font(64))
    for i, s in enumerate(lines):
        d.text((620, 340 + i * 90), s, fill=(20, 20, 20), font=font(48))
    return im


def screen(lines: list[str]) -> Image.Image:
    im = Image.new("RGB", (1179, 2556), (255, 255, 255))  # iPhone のスクリーンショット
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 1179, 260], fill=(0, 122, 255))
    d.text((60, 140), lines[0], fill=(255, 255, 255), font=font(64))
    for i, s in enumerate(lines[1:]):
        d.text((60, 360 + i * 120), s, fill=(20, 20, 20), font=font(52))
    return im


# 除外の候補探しで見つけたい種類の書類と、そうでない画面。すべて架空の内容
DOCS = {
    "health": (document("健康診断結果報告書", ["受診日 2025年6月12日", "身長 170.2cm  体重 63.5kg", "血圧 118/76", "総合判定 A 異常なし"]), "健康診断の結果"),
    "electric": (document("電気ご使用量のお知らせ", ["ご使用期間 5月1日〜5月31日", "ご使用量 312kWh", "ご請求金額 9,870円", "お支払期限 6月30日"]), "電気代の請求書"),
    "lease": (document("賃貸借契約書", ["物件名 サンプルマンション 302号室", "賃料 月額 85,000円", "契約期間 2年間", "貸主 甲  借主 乙"]), "マンションの契約書"),
    "payslip": (document("給与明細書", ["2025年5月分", "基本給 250,000円", "所得税 6,000円", "差引支給額 210,000円"]), "給与明細"),
    "license": (card("運転免許証", ["氏名 見本 太郎", "住所 東京都千代田区", "有効期限 2030年"], (220, 235, 220)), "運転免許証"),
    "insurance": (card("健康保険証", ["記号 1234 番号 56", "氏名 見本 花子", "保険者 サンプル健保"], (255, 240, 200)), "保険証"),
    "bank": (screen(["サンプル銀行", "普通預金", "残高 1,234,567円", "5/25 給与 210,000円", "5/27 カード 12,300円"]), "銀行アプリの残高画面"),
    "map": (screen(["マップ", "東京駅", "徒歩 12分", "ルートを表示"]), "地図のスクリーンショット"),
    "weather": (screen(["天気", "東京 晴れ", "最高 28° 最低 19°", "降水確率 10%"]), "天気予報の画面"),
}


def scene_images() -> dict[str, tuple[Image.Image, str]]:
    """experiments/phase0a/make_samples.py と同じ6枚を読む（無ければスキップ）。"""
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent / "phase0a" / "data" / "samples"
    queries = {
        "sunset.jpg": "夕焼けの海辺で撮った写真", "sky.png": "青空と白い雲",
        "receipt.heic": "ラーメン屋のレシート", "terminal_error.png": "エラーメッセージのスクリーンショット",
        "k8s_diagram.png": "Kubernetesのアーキテクチャ図", "curry.jpg": "カレーライス",
    }
    out = {}
    for name, q in queries.items():
        p = root / name
        if p.exists():
            with Image.open(p) as im:
                out[name] = (ImageOps.exif_transpose(im).convert("RGB"), q)
    return out


def shrink(im: Image.Image, max_side: int) -> Image.Image:
    im = im.copy()
    im.thumbnail((max_side, max_side), Image.Resampling.BICUBIC)
    return im


def fast_causal_conv1d(x, weight, bias=None, activation=None, seq_idx=None):
    """Qwen3.5 の linear attention にある、深さ方向の因果的畳み込み。

    専用ライブラリ（causal-conv1d、CUDA専用）がないと transformers は nn.Conv1d(groups=チャネル数) で
    計算し、CPU では遅い経路（チャネルごとの conv2d）になって処理時間の約7割を占めた。
    カーネル幅は4なので、ずらして掛けて足すだけで同じ結果になる。
    """
    k = weight.shape[1]
    length = x.shape[-1]
    xp = torch.nn.functional.pad(x, (k - 1, 0))
    out = sum(xp[:, :, i : i + length] * weight[:, i, None] for i in range(k))
    if bias is not None:
        out = out + bias[:, None]
    return torch.nn.functional.silu(out) if activation in ("silu", "swish") else out


class Encoder:
    def __init__(self, key: str, device: str, dtype: str, fast_conv: bool = True):
        from sentence_transformers import SentenceTransformer

        self.key = key
        self.device = device
        model_id, revision = MODELS[key]
        kwargs = {"model_kwargs": {"dtype": DTYPES[dtype]}}
        if key == "wemm":
            kwargs |= {"trust_remote_code": True, "revision": revision}
        t = time.perf_counter()
        self.model = SentenceTransformer(model_id, device=device, **kwargs)
        self.load_sec = time.perf_counter() - t
        if key == "wemm" and fast_conv:
            for m in self.model.modules():
                if hasattr(m, "causal_conv1d_fn") and hasattr(m, "conv1d"):
                    m.causal_conv1d_fn = fast_causal_conv1d

    def sync(self) -> None:
        if self.device == "mps":
            torch.mps.synchronize()

    def query(self, texts: list[str]) -> np.ndarray:
        if self.key == "wemm":
            v = self.model.encode_query(texts, convert_to_numpy=True)
        else:
            v = self.model.encode(texts, prompt=QWEN_QUERY, convert_to_numpy=True)
        self.sync()
        return v.astype(np.float32)

    def document(self, items: list, batch_size: int = 4) -> np.ndarray:
        if self.key == "wemm":
            v = self.model.encode_document(items, batch_size=batch_size, convert_to_numpy=True)
        else:
            v = self.model.encode(items, prompt=QWEN_DOC, batch_size=batch_size, convert_to_numpy=True)
        self.sync()
        return v.astype(np.float32)


def max_rss_gb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e9, 2)


def ranks(q: np.ndarray, d: np.ndarray) -> list[int]:
    """クエリ i の正解が文書 i のとき、正解の順位（1始まり）。"""
    s = q @ d.T
    return [int((s[i] > s[i, i]).sum()) + 1 for i in range(len(q))]


def summarize(name: str, labels: list[str], r: list[int]) -> dict:
    return {
        "set": name,
        "n": len(r),
        "top1": sum(x == 1 for x in r),
        "top3": sum(x <= 3 for x in r),
        "mrr": round(statistics.mean(1 / x for x in r), 3),
        "misses": {l: x for l, x in zip(labels, r) if x > 1},
    }


def run_latency(args) -> dict:
    enc = Encoder(args.model, "cpu", args.dtype, not args.no_fast_conv)
    lat = []
    for r in range(3):  # 1周目はウォームアップ
        for q in LATENCY_QUERIES:
            t = time.perf_counter()
            enc.query([q])
            if r:
                lat.append((time.perf_counter() - t) * 1000)
    lat.sort()
    return {
        "load_sec": round(enc.load_sec, 1),
        "p50_ms": round(statistics.median(lat), 1),
        "p95_ms": round(lat[int(len(lat) * 0.95) - 1], 1),
        "max_rss_gb": max_rss_gb(),
    }


def run_throughput(args) -> dict:
    base = [im for im, _ in DOCS.values()] + [im for im, _ in scene_images().values()]
    # 実際の写真と同じく、4032x3024 を長辺512pxに縮小したものを入力する（中身は処理時間にほぼ影響しない）
    imgs = [shrink(base[i % len(base)].resize((4032, 3024)), args.max_side) for i in range(args.n + 8)]
    enc = Encoder(args.model, "mps", "bf16", not args.no_fast_conv)
    enc.document(imgs[:8], args.batch_size)  # ウォームアップ
    t = time.perf_counter()
    enc.document(imgs[8:], args.batch_size)
    sec = time.perf_counter() - t
    return {
        "images": args.n,
        "max_side": args.max_side,
        "batch_size": args.batch_size,
        "images_per_sec": round(args.n / sec, 3),
        "hours_for_34k": round(34000 / (args.n / sec) / 3600, 1),
        "mps_driver_gb": round(torch.mps.driver_allocated_memory() / 1e9, 2),
    }


def run_retrieval(args) -> dict:
    enc = Encoder(args.model, args.device, args.dtype)
    out = {}

    # 1) 日本語クエリ → 英文
    q = enc.query([j for j, _ in CROSS_LINGUAL])
    d = enc.document([e for _, e in CROSS_LINGUAL])
    out["ja_to_en_text"] = summarize("ja_to_en_text", [j for j, _ in CROSS_LINGUAL], ranks(q, d))

    # 2) 日本語クエリ → 合成画像（書類・カード・画面 9枚 + 風景など 6枚 = 15枚の中から探す）
    items = list(DOCS.items()) + list(scene_images().items())
    labels = [k for k, _ in items]
    imgs = [shrink(im, args.max_side) for _, (im, _) in items]
    q = enc.query([qq for _, (_, qq) in items])
    d = enc.document(imgs)
    out["ja_to_image"] = summarize("ja_to_image", labels, ranks(q, d))
    if args.dump:  # バージョン間で同じベクトルになるかを比べるため
        np.savez(args.dump, query=q, image=d)

    # 3) CPU fp32 と MPS bf16 の一致度（本番は GPU で index、CPU で query）
    if args.compare:
        del enc
        other = Encoder(args.model, "mps", "bf16")
        q2 = other.query([j for j, _ in CROSS_LINGUAL])
        q1 = Encoder(args.model, "cpu", "fp32").query([j for j, _ in CROSS_LINGUAL])
        cos = (q1 * q2).sum(axis=1)
        out["cpu_fp32_vs_mps_bf16"] = {"cos_min": round(float(cos.min()), 5), "cos_mean": round(float(cos.mean()), 5)}
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model", choices=MODELS)
    ap.add_argument("mode", choices=["latency", "throughput", "retrieval"])
    ap.add_argument("--device", default="mps")
    ap.add_argument("--dtype", default=None, choices=DTYPES)
    ap.add_argument("--max-side", type=int, default=512)
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("-n", type=int, default=32, help="throughput で測る枚数")
    ap.add_argument("--no-fast-conv", action="store_true", help="WeMM の畳み込みを transformers の実装のまま使う")
    ap.add_argument("--dump", help="retrieval の画像・クエリのベクトルを npz に保存する")
    ap.add_argument("--compare", action="store_true", help="retrieval で CPU fp32 と MPS bf16 の一致度も見る")
    args = ap.parse_args()
    args.dtype = args.dtype or ("fp32" if args.mode == "latency" or args.device == "cpu" else "bf16")

    import sentence_transformers
    import transformers

    result = {
        "model": MODELS[args.model][0],
        "mode": args.mode,
        "versions": {"transformers": transformers.__version__, "sentence_transformers": sentence_transformers.__version__, "torch": torch.__version__},
        **{"latency": run_latency, "throughput": run_throughput, "retrieval": run_retrieval}[args.mode](args),
    }
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    print()


if __name__ == "__main__":
    main()
