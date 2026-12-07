import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Status } from "./api";

// CPU機の indexer は1枚12秒ほど（ADR 0021）。まだ進み具合が分からないときの見込みに使う
const SEC_PER_IMAGE = 12;
// 処理中だけ状況を取り直す。処理が終われば止める（API へのアクセスが続くと、CPU機が自動で止まらないため）
const POLL_MS = 5000;

export type Processing = {
  status: Status | null;
  pending: number; // サムネイル待ち＋インデックス待ち
  peak: number; // 今回の処理で一番多かった pending（進み具合の分母）
  etaSec: number | null;
  finished: { failed: number } | null; // 処理が終わったとき。閉じるまで出す
  refresh: () => void;
  dismiss: () => void;
};

type Run = { start: number; startPending: number; startFailed: number; last: number };

export function useProcessing(): Processing {
  const [status, setStatus] = useState<Status | null>(null);
  const [peak, setPeak] = useState(0);
  const [etaSec, setEtaSec] = useState<number | null>(null);
  const [finished, setFinished] = useState<{ failed: number } | null>(null);
  const run = useRef<Run | null>(null);

  const refresh = useCallback(async () => {
    let s: Status;
    try {
      s = await api.status();
    } catch {
      return; // 一時的な失敗は次の取り直しに任せる
    }
    setStatus(s);
    const pending = s.counts.received + s.counts.thumbnailed;
    const now = Date.now();
    const r = run.current;
    if (pending > 0) {
      if (!r) {
        run.current = { start: now, startPending: pending, startFailed: s.counts.failed, last: pending };
        setPeak(pending);
        setFinished(null);
      } else {
        if (pending > r.last) {
          // 途中で写真が足された。速さはここから測り直す
          r.start = now;
          r.startPending = pending;
        }
        r.last = pending;
        setPeak((p) => Math.max(p, pending));
      }
      const cur = run.current!;
      const done = cur.startPending - pending;
      const elapsed = (now - cur.start) / 1000;
      const perSec = done > 0 && elapsed >= 30 ? done / elapsed : 1 / SEC_PER_IMAGE;
      setEtaSec(pending / perSec);
    } else if (r) {
      run.current = null;
      setEtaSec(null);
      setFinished({ failed: Math.max(0, s.counts.failed - r.startFailed) });
    }
  }, []);

  const pending = status ? status.counts.received + status.counts.thumbnailed : 0;
  const active = pending > 0;

  useEffect(() => {
    refresh();
    const onVisible = () => document.visibilityState === "visible" && refresh();
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [refresh]);

  useEffect(() => {
    if (!active) return;
    const t = setInterval(refresh, POLL_MS);
    return () => clearInterval(t);
  }, [active, refresh]);

  const dismiss = useCallback(() => setFinished(null), []);
  return { status, pending, peak, etaSec, finished, refresh, dismiss };
}

export function formatEta(sec: number) {
  return sec < 60 ? "1分以内" : `約 ${Math.ceil(sec / 60)} 分`;
}
