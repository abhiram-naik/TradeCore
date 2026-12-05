import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// In development the API runs on :8000; Vite proxies /api and /ws to it so the
// browser talks to a single origin (same as production, where FastAPI serves
// the built files).
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      "/api": "http://localhost:8000",
      "/ws": { target: "ws://localhost:8000", ws: true },
    },
  },
  build: { chunkSizeWarningLimit: 900 },
  test: {
    environment: "jsdom",
  },
});
