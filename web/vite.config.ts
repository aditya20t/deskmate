import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  // The page comes from the same computer, so one file with the Markdown and math code is fine.
  build: { outDir: "../src/deskmate/static", emptyOutDir: true, chunkSizeWarningLimit: 1000 },
  server: {
    proxy: { "/api": { target: "http://127.0.0.1:8321", changeOrigin: true } },
  },
});
