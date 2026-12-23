import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Builds into FastAPI's static folder, so the app still has one origin and the CSP stays script-src 'self'.
// File names are fixed; src/app/web.py static_url() adds the content hash for cache busting.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  publicDir: false,
  resolve: {
    // input.css (the design tokens) lives outside this folder but imports "tailwindcss".
    alias: [{ find: /^tailwindcss$/, replacement: fileURLToPath(new URL("node_modules/tailwindcss/index.css", import.meta.url)) }],
  },
  build: {
    outDir: "../src/app/static/react",
    emptyOutDir: true,
    rollupOptions: {
      input: { home: "src/main.tsx" },
      output: { entryFileNames: "[name].js", chunkFileNames: "[name].js", assetFileNames: "[name][extname]" },
    },
  },
});
