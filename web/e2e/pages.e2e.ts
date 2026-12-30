import type { Locator } from "@playwright/test";
import { expect, test } from "./fixtures";

const TABS = ["検索", "写真", "ピープル", "追加", "状況"];

declare const Buffer: { from(text: string): any }; // これだけのために @types/node を入れない

/** 画面の右か左にはみ出している要素。検索の絞り込み（.filters）は、入りきらなければ横に送って見る作りなので除く */
const overflowing = () =>
  [...document.querySelectorAll<HTMLElement>("body *")]
    .filter((el) => el.checkVisibility() && !el.closest("svg, select, input[type=file], .filters > *"))
    .filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && (r.right > innerWidth + 1 || r.left < -1);
    })
    .map((el) => `${el.tagName}.${el.className}`);

for (const width of [393, 320]) {
  test(`5つのタブが開き、横にはみ出さない（幅 ${width}）`, async ({ app, page }) => {
    await page.setViewportSize({ width, height: 700 });
    for (const name of TABS) {
      await app.go(name);
      await page.waitForLoadState("networkidle");
      await expect(app.tab(name)).toHaveAttribute("aria-current", "page");
      expect(await page.evaluate(overflowing), name).toEqual([]);
    }
  });
}

test("写真をスクロールすると続きを読み、同じタブを押すと先頭へ戻る", async ({ app, page }) => {
  await app.go("写真");
  await expect(page.locator(".cell")).toHaveCount(120);
  await app.scrollTo(4000);
  await expect(page.locator(".cell")).toHaveCount(240);
  await app.tab("写真").click();
  await expect.poll(() => app.scrollTop()).toBe(0);
});

test("スクロールした後に別のタブへ移ると先頭から出て、移った先もスクロールできる", async ({ app, page }) => {
  await app.go("写真");
  await expect(page.locator(".cell")).toHaveCount(120);
  await app.scrollTo(2000);
  await app.go("ピープル");
  await expect(page.getByRole("button", { name: "花子" })).toBeVisible();
  expect(await app.scrollTop()).toBe(0);
  await app.scrollTo(300);
});

/** 指1本で (200, 300) から動かして離す */
const swiper = (viewer: Locator) => async (dx: number, dy: number) => {
  const at = (x: number, y: number) => [{ identifier: 1, clientX: x, clientY: y }];
  await viewer.dispatchEvent("touchstart", { touches: at(200, 300), changedTouches: at(200, 300) });
  await viewer.dispatchEvent("touchmove", { touches: at(200 + dx, 300 + dy), changedTouches: at(200 + dx, 300 + dy) });
  await viewer.dispatchEvent("touchend", { touches: [], changedTouches: at(200 + dx, 300 + dy) });
};

test("写真を開き、スワイプで前後に移り、下へ引いて閉じる", async ({ app, page }) => {
  await app.go("写真");
  await page.locator(".cell").nth(1).click();
  const viewer = page.getByRole("dialog", { name: "写真" });
  const swipe = swiper(viewer);
  await expect(viewer).toContainText("2 / 120");
  await swipe(-120, 10);
  await expect(viewer).toContainText("3 / 120");
  await expect(viewer).toContainText("IMG_0003.HEIC");
  await swipe(120, 10);
  await expect(viewer).toContainText("2 / 120");
  await swipe(-30, 5); // 少しずれただけでは移らない
  await expect(viewer).toContainText("2 / 120");
  await swipe(5, 160);
  await expect(viewer).toBeHidden();
});

// 2本指の拡大そのものはここではできないので、拡大の倍率と、拡大で画面全体の位置が動いた状態だけを作る
test("写真を拡大している間は、見ている場所を戻さず、写真も移らない", async ({ app, page }) => {
  await app.go("写真");
  await page.locator(".cell").nth(1).click();
  const viewer = page.getByRole("dialog", { name: "写真" });
  const zoom = (scale: number) =>
    page.evaluate((to) => {
      Object.defineProperty(window.visualViewport, "scale", { value: to, configurable: true });
      window.visualViewport!.dispatchEvent(new Event("resize"));
    }, scale);
  const windowTop = () => page.evaluate(() => window.scrollY);

  await zoom(3);
  await page.evaluate(() => {
    document.body.style.minHeight = "3000px";
    window.scrollTo(0, 200);
  });
  await page.waitForTimeout(600); // 戻す処理は 0.1〜0.4 秒後に動く
  expect(await windowTop()).toBe(200);
  await swiper(viewer)(-120, 10);
  await swiper(viewer)(5, 160);
  await expect(viewer).toContainText("2 / 120");

  await zoom(1);
  await expect.poll(windowTop).toBe(1); // 時計の所を押して先頭へ戻るための位置
  await swiper(viewer)(-120, 10);
  await expect(viewer).toContainText("3 / 120");
});

test("写真を追加すると、結果と処理の進み具合が出る", async ({ app, api, page }) => {
  await page.clock.install();
  await app.go("追加");
  const file = (name: string) => ({ name, mimeType: "image/jpeg", buffer: Buffer.from("x") });
  api.counts = { ...api.counts, received: 4 };
  await page.locator(".primary-button input").setInputFiles(["a.jpg", "b.jpg", "c.jpg", "d.jpg", "dup.jpg"].map(file));
  await expect(page.getByText("5 / 5")).toBeVisible();
  await expect(page.locator(".row", { hasText: "新しく追加" })).toContainText("4");
  await expect(page.locator(".row", { hasText: "重複" })).toContainText("1");
  expect(api.called("POST /api/images")).toHaveLength(2); // 4枚ずつ送る
  await expect(page.getByRole("status")).toContainText("残り 4 枚");
  api.counts = { ...api.counts, received: 0 };
  await page.clock.runFor(6000);
  await expect(page.getByRole("status")).toContainText("処理が終わりました");
});

test("状況で、失敗した写真をやり直し、サーバーの停止を頼める", async ({ app, api, page }) => {
  await app.go("状況");
  await page.getByRole("button", { name: "IMG_0900.HEIC を再試行" }).click();
  await expect(page.getByText("失敗した写真")).toBeHidden();
  page.once("dialog", (d) => d.dismiss()); // 確認でやめたら頼まない
  await page.getByRole("button", { name: "サーバーを停止" }).click();
  expect(api.called("POST /api/system/stop")).toHaveLength(0);
  page.once("dialog", (d) => d.accept());
  await page.getByRole("button", { name: "サーバーを停止" }).click();
  await expect(page.getByText("停止します。1分ほどで止まります")).toBeVisible();
});

test("読み込めなかったら、どのタブでも理由が出る", async ({ app, api, page }) => {
  for (const key of ["GET /api/search", "GET /api/images", "GET /api/people"]) api.failing.set(key, 503);
  await page.getByRole("searchbox").fill("海");
  await page.keyboard.press("Enter");
  await expect(page.getByText("検索できませんでした（失敗 503）")).toBeVisible();
  for (const name of ["写真", "ピープル", "状況"]) {
    await app.go(name);
    await expect(page.getByText("読み込めませんでした（失敗 503）"), name).toBeVisible();
  }
});
