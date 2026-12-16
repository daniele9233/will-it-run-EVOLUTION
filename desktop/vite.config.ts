import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  base: "./",
  plugins: [react()],
  server: { host: "127.0.0.1" },
  publicDir: false,
  build: { target: "es2022", modulePreload: false, cssCodeSplit: false },
  test: { environment: "node", include: ["src/**/*.test.ts"] },
});