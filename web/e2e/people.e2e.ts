import { expect, test } from "./fixtures";

const face = (id: number) => `/api/faces/${id}/thumbnail`;

test("人のページでピープルのタブを押すと、一覧の先頭に戻る", async ({ app, page }) => {
  await app.person("花子");
  await expect(page.locator(".cell")).toHaveCount(40);
  await app.scrollTo(500);
  await app.tab("ピープル").click();
  await expect(app.title("ピープル")).toBeVisible();
  expect(await app.scrollTop()).toBe(0);
});

test("代表写真を変えると一覧にも出て、自動に戻せる", async ({ app, api, page }) => {
  const cover = page.getByRole("button", { name: "花子" }).locator("img");
  await app.person("花子");
  await page.getByRole("button", { name: "代表写真を変える" }).click();
  const choices = page.locator(".face-choice");
  await expect(choices).toHaveCount(12);
  await expect(choices.first()).toHaveAttribute("aria-pressed", "true"); // 最初は自動の1位
  await page.getByRole("button", { name: "もっと見る" }).click();
  await expect(choices).toHaveCount(40);

  await choices.nth(20).click();
  await expect(page.getByText("代表写真を変えました")).toBeVisible();
  await expect(choices.nth(20)).toHaveAttribute("aria-pressed", "true");
  await expect(choices.first()).toHaveAttribute("aria-pressed", "false");
  await app.go("ピープル");
  await expect(cover).toHaveAttribute("src", face(120));

  await app.person("花子");
  await page.getByRole("button", { name: "代表写真を変える" }).click();
  await page.getByRole("button", { name: "自動に戻す" }).click();
  await expect(page.getByText("自動に戻しました")).toBeVisible();
  await expect(page.getByRole("button", { name: "自動に戻す" })).toBeHidden();
  await app.go("ピープル");
  await expect(cover).toHaveAttribute("src", face(100));
  expect(api.called("PUT /api/people/1/cover").map((c) => c.body)).toEqual([{ face_id: 120 }, { face_id: null }]);
});

test("名前のない顔に名前を付けると、その人のページが開く", async ({ app, page }) => {
  await app.go("ピープル");
  await page.locator(".face-item").last().click();
  await expect(app.title("名前のない顔")).toBeVisible();
  await page.getByLabel("この人の名前").fill("次郎");
  await page.getByRole("button", { name: "名前を付ける" }).click();
  await expect(app.title("次郎")).toBeVisible();
  await expect(page.locator(".cell")).toHaveCount(5);
});

test("名前を保存している間に一覧へ戻ったら、人のページへ引き戻さない", async ({ app, api, page }) => {
  let release = () => {};
  api.holding.set("POST /api/people", new Promise((r) => (release = r)));
  await app.go("ピープル");
  await page.locator(".face-item").last().click();
  await page.getByLabel("この人の名前").fill("次郎");
  await page.getByRole("button", { name: "名前を付ける" }).click();
  await expect(page.getByRole("button", { name: "付けています…" })).toBeVisible();
  await app.go("ピープル");
  const saved = page.waitForResponse((r) => r.request().method() === "POST");
  release();
  await saved;
  await page.waitForTimeout(300); // 引き戻すなら、この間に起きる
  await expect(app.title("ピープル")).toBeVisible();
});

test("名前を変え、同じ名前の人がいれば確かめてからまとめる", async ({ app, page }) => {
  await app.person("太郎");
  page.once("dialog", (d) => d.accept("三郎"));
  await page.getByRole("button", { name: "名前を変える" }).click();
  await expect(app.title("三郎")).toBeVisible();

  const asked: string[] = [];
  page.on("dialog", (d) => {
    asked.push(d.type());
    return d.accept(d.type() === "prompt" ? "花子" : undefined);
  });
  await page.getByRole("button", { name: "名前を変える" }).click();
  await expect(app.title("花子")).toBeVisible();
  await expect(page.getByText("「花子」にまとめました")).toBeVisible();
  await expect(page.locator(".cell")).toHaveCount(46);
  expect(asked).toEqual(["prompt", "confirm"]);
});

test("違う人の顔を選んで外せる", async ({ app, api, page }) => {
  await app.person("太郎");
  await page.getByRole("tab", { name: "顔を確かめる" }).click();
  const faces = page.locator(".face-pick");
  await expect(faces).toHaveCount(6);
  await faces.nth(0).click();
  await faces.nth(2).click();
  await expect(page.getByText("2個を選んでいます")).toBeVisible();
  await page.getByRole("button", { name: "この人ではない" }).click();
  await expect(page.getByText("2個の顔を「太郎」から外しました")).toBeVisible();
  await expect(faces).toHaveCount(4);
  expect(api.called("POST /api/people/2/faces/remove")[0].body).toEqual({ face_ids: [205, 203] });
});
