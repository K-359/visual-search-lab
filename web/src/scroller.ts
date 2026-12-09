import { useEffect } from "react";

/*
 * 画面は、画面全体（window）ではなく中身（main.page）だけをスクロールする（styles.css の .page）。
 * 画面全体が慣性でスクロールしている間にタブバーを押すと、iPhone はそのタップをスクロールを止めるだけに使い、
 * ページにイベントを 1 つも送らないので、タブが替わらなかった。中身の枠の外（タブバー）へのタップは、枠がスクロールしている間も届く。
 * nebou-ogori の lib/scroller.ts・lib/statusTap.ts（2026-12-09）と同じ作り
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
    let timer = 0;
    // 置き直すのは、iPhone が 0 へ戻す動きが終わってから（途中で戻すと取り合う）
    const parkLater = (ms: number) => {
      window.clearTimeout(timer);
      timer = window.setTimeout(parkWindow, ms);
    };
    const onScroll = () => {
      if (window.scrollY <= 0) {
        if ((pageScroller()?.scrollTop ?? 0) > 0) scrollPageTop(true);
        parkLater(400);
      } else if (window.scrollY !== 1) {
        parkLater(100);
      }
    };
    parkWindow();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("scroll", onScroll);
    };
  }, []);
}
