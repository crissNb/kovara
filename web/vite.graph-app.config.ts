import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";
import { viteSingleFile } from "vite-plugin-singlefile";

/** The MCP App: one HTML file without fonts, because clients block every other request. */
export default defineConfig({
  plugins: [react(), viteSingleFile()],
  publicDir: false,
  build: {
    outDir: path.resolve(__dirname, "../src/kovara/assets"),
    emptyOutDir: false,
    rollupOptions: { input: path.resolve(__dirname, "graph-app.html") },
  },
});
