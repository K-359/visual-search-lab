import { expect, test } from "./fixtures";

test("言葉で探し、年・人・スクショで絞り込める", async ({ app: _app, api, page }) => {
  const last = () => Object.fromEntries(api.called("GET /api/search").at(-1)!.query);
  await page.getByRole("searchbox").fill("海");
  await page.keyboard.press("Enter");
  await expect(page.locator(".cell")).toHaveCount(24);
  expect(last()).toMatchObject({ q: "海" });

  await page.getByLabel("写真の年").selectOption("2025");
  await expect.poll(last).toMatchObject({ q: "海", year: "2025" });
  await page.getByLabel("写っている人").selectOption({ label: "花子" });
  await expect(page.locator(".cell")).toHaveCount(3);
  expect(last()).toMatchObject({ q: "海", year: "2025", person: "1" });
  await page.getByRole("button", { name: "スクショを除く" }).click();
  await expect.poll(last).toMatchObject({ year: "2025", person: "1", no_screenshots: "true" });

  await page.getByRole("searchbox").fill("ないもの");
  await page.keyboard.press("Enter");
  await expect(page.getByText("条件に合う写真がありません")).toBeVisible();
});

test("開いた写真から似た写真を探し、やめると最初の画面に戻る", async ({ app, api, page }) => {
  await app.go("写真");
  await page.locator(".cell").first().click();
  await page.getByRole("button", { name: "似た写真を探す" }).click();
  await expect(app.title("検索")).toBeVisible();
  await expect(page.getByText("この写真に似た写真")).toBeVisible();
  await expect(page.locator(".cell")).toHaveCount(10);
  expect(api.calls.some((c) => c.key.endsWith("/similar"))).toBe(true);
  await page.getByRole("button", { name: "似た写真の表示をやめる" }).click();
  await expect(page.locator(".cell")).toHaveCount(0);
});
