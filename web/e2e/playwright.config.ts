import { defineConfig, devices } from "@playwright/test";

// 本番と同じビルドを、手元だけで配って試す。ふだんの開発サーバー（5173）とは別の番号を使う
const PORT = 5398;

export default defineConfig({
  testDir: ".",
  testMatch: /.*\.e2e\.ts$/,
  outputDir: "./.results",
  fullyParallel: true,
  workers: "50%",
  timeout: 20_000,
  expect: { timeout: 5_000 },
  reporter: [["list"]],
  use: {
    ...devices["iPhone 15"], // WebKit
    viewport: { width: 393, height: 852 }, // ホーム画面のアプリで開いたときの大きさ（Safari のアドレスの欄がない）
    locale: "ja-JP",
    timezoneId: "Asia/Tokyo",
    actionTimeout: 5_000,
    // 外へは何も出さない。テストが受け止め忘れた通信は、行き先のないプロキシへ向かって必ず失敗する
    proxy: { server: "http://127.0.0.1:9", bypass: "127.0.0.1" },
    baseURL: `http://127.0.0.1:${PORT}`,
  },
  webServer: {
    command: `npx vite build --outDir e2e/dist --emptyOutDir --logLevel error && npx vite preview --outDir e2e/dist --host 127.0.0.1 --port ${PORT} --strictPort --logLevel error`,
    cwd: "..",
    port: PORT,
    reuseExistingServer: false,
  },
});
