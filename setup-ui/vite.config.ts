import path from "node:path";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
  base: "/assets/",
  build: {
    outDir: path.resolve(import.meta.dirname, "../src/ereader_digest/assets/setup"),
    emptyOutDir: false,
    cssCodeSplit: false,
    assetsInlineLimit: 0,
    sourcemap: false,
    rollupOptions: {
      input: path.resolve(import.meta.dirname, "src/main.tsx"),
      output: {
        format: "iife",
        entryFileNames: "setup.js",
        chunkFileNames: "setup-[name].js",
        assetFileNames: (assetInfo) => {
          const name = assetInfo.name ?? "";
          if (name.endsWith(".css")) {
            return "setup.css";
          }
          if (name.endsWith(".woff2")) {
            return "[name][extname]";
          }
          return "[name][extname]";
        },
      },
    },
  },
});
