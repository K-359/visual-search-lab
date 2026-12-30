"""同じ人の写真の中だけで比べて、代表の候補を並べる。人どうしは比べない。"""

import numpy as np

SIZE_WEIGHT = 0.3  # 同じくらいなら大きく写っている方
SAME_SHOT = 0.95  # これより似ている写真は、連写とみなして1枚だけ出す
BLUR_DROP = 0.15  # いちばんぼけている側から外す割合


def z(x: np.ndarray) -> np.ndarray:
    sd = x.std()
    return (x - x.mean()) / sd if sd > 1e-9 else np.zeros_like(x)


def rank(vec, sharp, size, prompts, child: bool, top: int = 5) -> list[int]:
    """並べた結果の添字を返す（最大 top 個）。"""
    vec = vec / np.linalg.norm(vec, axis=1, keepdims=True)
    kind = "child" if child else "adult"
    score = z(vec @ prompts[f"{kind}_pos"].mean(0) - vec @ prompts[f"{kind}_neg"].mean(0))
    score = score + SIZE_WEIGHT * z(np.log(size.astype(float)))
    if child:
        score = score + 0.5 * z(np.log(sharp + 1))
    ok = np.ones(len(score), bool)
    if len(score) >= 10:
        ok = sharp >= np.quantile(sharp, BLUR_DROP)
    out: list[int] = []
    for i in np.argsort(-score, kind="stable"):
        if ok[i] and all(vec[i] @ vec[j] < SAME_SHOT for j in out):
            out.append(int(i))
        if len(out) == top:
            break
    return out
