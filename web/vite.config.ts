/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  // MathLive alone is ~700 kB minified; one chunk is fine for a single-page app.
  build: { chunkSizeWarningLimit: 1200 },
  // Unit tests live next to the code; e2e/ is Playwright's (npm run e2e).
  test: { include: ["src/**/*.test.ts"] },
  server: {
    port: 5173,
    proxy: { "/api": { target: "http://localhost:8000", ws: true } },
  },
});
