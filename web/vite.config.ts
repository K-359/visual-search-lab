import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 開発時は /api を Mac の Compose の api（web コンテナ経由）へ転送する
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://localhost:8080" } },
});
