import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "../src/study_app/static", emptyOutDir: true },
  server: {
    proxy: { "/api": { target: "http://127.0.0.1:8321", changeOrigin: true } },
  },
});
