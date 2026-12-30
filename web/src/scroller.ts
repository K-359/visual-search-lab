import { useEffect } from "react";

/*
 * 画面は、画面全体（window）ではなく中身（main.page）だけをスクロールする（styles.css の .page）。
 * 画面全体が慣性でスクロールしている間にタブバーを押すと、iPhone はそのタップをスクロールを止めるだけに使い、
 * ページにイベントを 1 つも送らないので、タブが替わらなかった。中身の枠の外（タブバー）へのタップは、枠がスクロールしている間も届く。
 * 自分の別のアプリと同じ作り
 */

/** スクロールする中身 */
export function pageScroller(): HTMLElement | null {
  return document.querySelector<HTMLElement>("main.page");
}

/** 中身を先頭へ戻す */
export function scrollPageTop(smooth = false): void {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  pageScroller()?.scrollTo({ top: 0, behavior: smooth && !reduce ? "smooth" : "auto" });
}

/** 指を離してから、画面全体の弾みが戻りきるまでの時間 */
const TOUCH_GRACE_MS = 700;

/** 2本指で画面を拡大しているか（縮めたときの弾みの間も含む） */
export function pageZoomed(): boolean {
  return Math.abs((window.visualViewport?.scale ?? 1) - 1) > 0.01;
}

/** 画面全体は 1px 下げておく（画面のいちばん上を押すと iPhone が 0 に戻すのを合図にするため） */
function parkWindow(): void {
  if (window.scrollY !== 1 || window.scrollX !== 0) window.scrollTo(0, 1);
}

/**
 * 画面のいちばん上（時計の所）を押したら、中身を先頭まで戻す。
 * iPhone のこの動きは画面全体のスクロールにしか効かず、ページには押されたことが届かないので、画面全体を 1px だけ
 * スクロールできる形にして（styles.css の body::after）1px 下げておき、0 に戻されたら中身を先頭へ滑らせて 1px に戻す
 */
export function useStatusBarTap(): void {
  useEffect(() => {
    /*
     * 指が触れている間と、離してから少しの間に画面全体が 0 に戻ったのは、時計の所を押したのではない。
     * 中身の枠の外（タブバー）で指が少し下にずれると、その動きは画面全体に渡って 1px から 0 へ動き、替えた先のタブが
     * 直後に先頭へ戻された。時計の所を押したときは、ページには指の動きが届かない
     */
    let touches = 0;
    let lastTouch = -Infinity;
    const onTouch = (e: TouchEvent) => {
      touches = e.touches.length;
      lastTouch = performance.now();
    };
    const byFinger = () => touches > 0 || performance.now() - lastTouch < TOUCH_GRACE_MS;
    let timer = 0;
    // 置き直すのは、iPhone が 0 へ戻す動きが終わってから（途中で戻すと取り合う）
    const parkLater = (ms: number) => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        if (!pageZoomed()) parkWindow();
      }, ms);
    };
    const onScroll = () => {
      // 拡大している間は、iPhone が見ている場所に合わせて画面全体の位置を動かす。1px に戻すと取り合って、
      // 拡大した場所と左上を行き来してちらつく。拡大をやめたら置き直す（下の visualViewport の resize）
      if (pageZoomed()) return window.clearTimeout(timer);
      if (window.scrollY <= 0) {
        if ((pageScroller()?.scrollTop ?? 0) > 0 && !byFinger()) scrollPageTop(true);
        parkLater(400);
      } else if (window.scrollY !== 1) {
        parkLater(100);
      }
    };
    const onZoom = () => {
      if (!pageZoomed()) parkLater(100);
    };
    parkWindow();
    const opts = { capture: true, passive: true } as const;
    window.addEventListener("scroll", onScroll, { passive: true });
    window.visualViewport?.addEventListener("resize", onZoom);
    for (const type of ["touchstart", "touchend", "touchcancel"] as const) document.addEventListener(type, onTouch, opts);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("scroll", onScroll);
      window.visualViewport?.removeEventListener("resize", onZoom);
      for (const type of ["touchstart", "touchend", "touchcancel"] as const) document.removeEventListener(type, onTouch, opts);
    };
  }, []);
}
