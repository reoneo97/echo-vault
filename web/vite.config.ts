import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Built into the review app's static dir: one backend (review_app on the LXC) serves the API and this UI.
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "../review_app/review_app/static",
    emptyOutDir: true,
    chunkSizeWarningLimit: 900,
  },
  server: {
    proxy: {
      "/api": process.env.ECHOVAULT_API ?? "http://localhost:8020",
      // Server backend (generation jobs, tutor); Caddy strips /backend in production
      "/backend": {
        target: process.env.ECHOVAULT_BACKEND ?? "http://localhost:8100",
        rewrite: (p: string) => p.replace(/^\/backend/, ""),
      },
    },
  },
});
