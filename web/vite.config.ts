import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { VitePWA } from "vite-plugin-pwa";

// The API holds the DeepSeek key and the CAMeL database; the browser never talks to
// turath.io directly (its API CORS-allowlists only its own origins anyway).
const API = process.env.LUGHAT_API ?? "http://127.0.0.1:8000";

const PROXY = {
  "/search": API,
  "/entry": API,
  "/dictionaries": API,
  "/health": API,
};

export default defineConfig({
  plugins: [
    react(),
    VitePWA({
      registerType: "autoUpdate",
      // No includeAssets: it overlapped globPatterns and precached all 10 fonts and
      // 3 icons TWICE (32 manifest entries, 19 unique). Workbox deduped only because
      // the revisions happened to match.
      manifest: {
        // A stable id keeps installs attached if start_url ever changes.
        id: "/",
        name: "Lughat — لغات",
        short_name: "Lughat",
        description: "Classical Arabic dictionaries, side by side",
        lang: "ar",
        dir: "rtl",
        start_url: "/",
        display: "standalone",
        orientation: "portrait",
        background_color: "#FBF7EF",
        // In display:standalone the manifest value wins and is NOT media-scoped, so
        // this is the colour a dark-theme install actually gets. Matched to the dark
        // paper rather than madder.
        theme_color: "#16130F",
        icons: [
          { src: "/icons/icon-192.png", sizes: "192x192", type: "image/png" },
          { src: "/icons/icon-512.png", sizes: "512x512", type: "image/png" },
          {
            src: "/icons/icon-maskable-512.png",
            sizes: "512x512",
            type: "image/png",
            purpose: "maskable",
          },
        ],
      },
      workbox: {
        // Arabic webfonts are large and immutable; precache them so the shell renders
        // correctly offline rather than falling back to a system font mid-word.
        globPatterns: ["**/*.{js,css,html,woff2,png,svg}"],
        // Nastaliq is ~4x the weight of the entire rest of the shell and is only
        // needed if the reader picks Urdu. Let the browser fetch it on demand.
        globIgnores: ["**/notonastaliqurdu-*.woff2"],
        maximumFileSizeToCacheInBytes: 3 * 1024 * 1024,
        runtimeCaching: [
          {
            // Entries are immutable once ingested, so a previously-read entry stays
            // readable offline. Search itself needs the network.
            urlPattern: /\/entry\/\d+$/,
            handler: "CacheFirst",
            options: {
              cacheName: "lughat-entries",
              // ~12 KB per entry, so 500 was ~6 MB on top of the precache.
              expiration: { maxEntries: 200, maxAgeSeconds: 60 * 60 * 24 * 90, purgeOnQuotaError: true },
              cacheableResponse: { statuses: [200] },
            },
          },
          {
            urlPattern: /\/dictionaries$/,
            handler: "StaleWhileRevalidate",
            options: { cacheName: "lughat-meta" },
          },
        ],
      },
      devOptions: { enabled: false },
    }),
  ],
  // Same proxy for `dev` and `preview`: the app calls the API same-origin so that
  // the service worker sees one origin and no CORS preflight is involved.
  server: { proxy: PROXY },
  preview: { proxy: PROXY },
  build: { target: "es2020" },
});
