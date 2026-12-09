import { useLayoutEffect, useRef, type MouseEvent, type PointerEvent } from "react";

/** 横にこれだけ動かしたら、なぞっているとみなす */
const DRAG_START_PX = 8;
/** 指を離してから本物のクリックが届くまでの猶予（これより後のクリックは、別に押したものとして通す） */
const TAP_CLICK_MS = 700;

/**
 * 選んだ項目の後ろに敷く札（下のタブバー）。nebou-ogori の lib/glassPill.ts から、押したときのレンズを除いて持ってきた。
 * 札は 1 つで、選んでいる項目の位置と幅に合わせる。選び直したら、前の位置から少し伸び縮みしながら滑らせる。
 * 横になぞると札が指について動き、離したところの項目を onPick に渡す（iOS 26 のタブバーのように）。縦の動きは受け取らない
 * （CSS で `touch-action: pan-y`）。なぞったあとのクリックでは項目を押したことにしない。
 * 指で押して離したときは、クリックを待たずに項目を押す（nebou-ogori と同じ。慣性でスクロールしている間に押しても替わるのは、
 * 中身だけをスクロールする作りのおかげ。scroller.ts）。
 * 位置は `translate` で入れる（`transform` だと、押したときの CSS の `scale` が位置にもかかる）
 */
export function useGlassPill<T extends HTMLElement = HTMLElement>({
  items,
  selected,
  dep,
  onPick,
}: {
  /** 項目（box の中の CSS セレクター） */
  items: string;
  /** 選んでいる項目 */
  selected: string;
  /** 変わったら（選び直したら）札を置き直す */
  dep: unknown;
  /** なぞって離した項目（何番目か） */
  onPick(index: number): void;
}) {
  const box = useRef<T>(null);
  const pill = useRef<HTMLSpanElement>(null);
  const lastX = useRef<number | null>(null);
  const drag = useRef<{ id: number; x0: number; y0: number; on: boolean } | null>(null);
  const dragged = useRef(false);
  /**
   * 指で押して離したときに、こちらで押した項目と時刻（そのあとに来る、同じ項目への本物のクリックを捨てる）。
   * 項目で見分ける（時刻だけで捨てると、続けて別のタブを速く押したときのクリックまで捨て、タブが替わらない。nebou-ogori 2026-12-09）
   */
  const tapped = useRef<{ el: HTMLElement; at: number } | null>(null);

  const list = () => [...(box.current?.querySelectorAll<HTMLElement>(items) ?? [])];

  const put = (x: number, w: number) => {
    const p = pill.current;
    if (!p) return;
    p.style.width = `${w}px`;
    p.style.translate = `${x}px 0`;
  };

  /** 札を from から x へ、少し伸び縮みさせながら滑らせる */
  const slide = (from: number, x: number) => {
    const p = pill.current;
    if (!p || from === x || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const mid = from + (x - from) * 0.55;
    p.animate(
      [
        { translate: `${from}px 0`, transform: "none" },
        { translate: `${mid}px 0`, transform: "scale(1.14, 0.9)", offset: 0.45 },
        { translate: `${x}px 0`, transform: "none" },
      ],
      { duration: 460, easing: "cubic-bezier(0.25, 1, 0.5, 1)" },
    );
  };

  /** 札を選んでいる項目に置く。animate なら、前の位置（なぞっていた位置を含む）から滑らせる */
  const place = (animate: boolean) => {
    const p = pill.current;
    const el = box.current?.querySelector<HTMLElement>(selected);
    if (!p) return;
    if (!el) {
      p.style.opacity = "0";
      lastX.current = null;
      return;
    }
    const x = el.offsetLeft;
    const from = lastX.current;
    lastX.current = x;
    put(x, el.offsetWidth);
    p.style.opacity = "1";
    if (animate && from !== null) slide(from, x);
  };

  useLayoutEffect(() => {
    place(true);
    const ro = new ResizeObserver(() => place(false));
    if (box.current) ro.observe(box.current);
    return () => ro.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dep]);

  /** 指の下の項目（中心がいちばん近いもの） */
  const indexAt = (clientX: number) => {
    const left = box.current?.getBoundingClientRect().left ?? 0;
    let best = 0;
    let bestD = Infinity;
    list().forEach((t, i) => {
      const d = Math.abs(clientX - (left + t.offsetLeft + t.offsetWidth / 2));
      if (d < bestD) {
        bestD = d;
        best = i;
      }
    });
    return best;
  };

  const markUnder = (i: number | null) => {
    list().forEach((t, j) => t.classList.toggle("under", j === i));
  };

  const stop = () => {
    drag.current = null;
    box.current?.classList.remove("dragging");
    markUnder(null);
  };

  const handlers = {
    onPointerDown(e: PointerEvent) {
      dragged.current = false;
      drag.current =
        e.pointerType === "mouse" && e.button !== 0 ? null : { id: e.pointerId, x0: e.clientX, y0: e.clientY, on: false };
    },
    onPointerMove(e: PointerEvent) {
      const d = drag.current;
      const b = box.current;
      const p = pill.current;
      if (!d || d.id !== e.pointerId || !b || !p) return;
      const dx = e.clientX - d.x0;
      const dy = e.clientY - d.y0;
      if (!d.on) {
        if (Math.abs(dy) > DRAG_START_PX && Math.abs(dy) > Math.abs(dx)) {
          stop(); // 縦に動かした（スクロール）
          return;
        }
        if (Math.abs(dx) < DRAG_START_PX) return;
        d.on = true;
        dragged.current = true;
        try {
          b.setPointerCapture(e.pointerId);
        } catch {
          // 捕まえられなくてもなぞれる
        }
        p.getAnimations().forEach((a) => a.cancel());
        b.classList.add("dragging");
      }
      const all = list();
      const i = indexAt(e.clientX);
      const under = all[i];
      if (!under) return;
      const w = under.offsetWidth;
      const first = all[0]!;
      const last = all[all.length - 1]!;
      const min = first.offsetLeft;
      const max = last.offsetLeft + last.offsetWidth - w;
      const x = Math.max(min, Math.min(max, e.clientX - b.getBoundingClientRect().left - w / 2));
      put(x, w);
      lastX.current = x;
      markUnder(i);
    },
    onPointerUp(e: PointerEvent) {
      const on = drag.current?.on;
      const pressed = drag.current !== null;
      stop();
      if (!on) {
        if (pressed && e.pointerType !== "mouse") {
          // 指で押して離したら、クリックを待たずにここで項目を押す。あとから来る本物のクリックは onClickCapture で捨てる
          const el = (e.target as Element | null)?.closest<HTMLElement>(items);
          if (el && box.current?.contains(el)) {
            tapped.current = { el, at: performance.now() };
            el.click();
          }
        }
        return;
      }
      onPick(indexAt(e.clientX));
    },
    onPointerCancel() {
      const on = drag.current?.on;
      stop();
      if (on) place(true);
    },
    // なぞったあとのクリックで、指を置いた項目を押したことにしない（こちらで click() したもの（isTrusted でない）は通す）
    onClickCapture(e: MouseEvent) {
      if (!e.nativeEvent.isTrusted) return;
      const t = tapped.current;
      const el = (e.target as Element | null)?.closest<HTMLElement>(items);
      if (t && el === t.el && performance.now() - t.at < TAP_CLICK_MS) {
        tapped.current = null;
        e.preventDefault();
        e.stopPropagation();
        return;
      }
      if (!dragged.current) return;
      dragged.current = false;
      e.preventDefault();
      e.stopPropagation();
    },
  };

  return { box, pill, handlers, place };
}
