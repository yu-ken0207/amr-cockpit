/// <reference types="vitest" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// `npm run dev` serves on 5173 and forwards data to a running server on 8960.
const BACKEND = "http://localhost:8960";

export default defineConfig({
  plugins: [react()],
  base: "./", // the same page serves one robot at / and each of several at /r/<id>/
  build: { outDir: "dist", emptyOutDir: true },
  worker: { format: "es" },
  server: {
    port: 5173,
    proxy: {
      "/api": BACKEND,
      "/stream": BACKEND,
      "/ws": { target: BACKEND, ws: true },
    },
  },
  test: { environment: "node" },
});
