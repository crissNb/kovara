import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: path.resolve(__dirname, "../src/kovara/web/static"),
    emptyOutDir: true,
    sourcemap: false,
    assetsInlineLimit: 0, // the content policy of the server allows no data: fonts
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:7337",
        changeOrigin: true,
      },
    },
  },
});
