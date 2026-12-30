import { expect, test as base, type Page } from "@playwright/test";
import { FakeApi } from "./fakeApi";

/** 画面の操作でよく使うもの */
export class App {
  constructor(readonly page: Page) {}

  async open() {
    await this.page.goto("/");
    await expect(this.title("検索")).toBeVisible();
  }
  tab(name: string) {
    return this.page.getByRole("navigation", { name: "メインメニュー" }).getByRole("button", { name, exact: true });
  }
  title(name: string) {
    return this.page.getByRole("heading", { level: 1, name, exact: true });
  }
  async go(name: string) {
    await this.tab(name).click();
    await expect(this.title(name)).toBeVisible();
  }
  async person(name: string) {
    await this.go("ピープル");
    await this.page.getByRole("button", { name }).first().click();
    await expect(this.title(name)).toBeVisible();
  }
  /** スクロールするのは画面全体ではなく中身の枠（src/scroller.ts） */
  scrollTop() {
    return this.page.locator("main.page").evaluate((el) => el.scrollTop);
  }
  async scrollTo(top: number) {
    await this.page.locator("main.page").evaluate((el, y) => el.scrollTo(0, y), top);
    await expect.poll(() => this.scrollTop()).toBeGreaterThan(top - 2); // 枠がスクロールできなければ、ここで失敗する
  }
}

/** どのテストでも、画面のエラーと、用意していない通信がないことを最後に確かめる */
export const test = base.extend<{ api: FakeApi; app: App }>({
  api: async ({ page }, use) => {
    const api = new FakeApi();
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await api.install(page);
    await use(api);
    expect(errors, "画面のエラー").toEqual([]);
    expect(api.unexpected, "用意していない API への通信").toEqual([]);
  },
  app: async ({ page, api: _api }, use) => {
    const app = new App(page);
    await app.open();
    await use(app);
  },
});
export { expect };
