import { reactRouter } from "@react-router/dev/vite";
import { defineConfig } from "vite";
import basicSsl from "@vitejs/plugin-basic-ssl";
import tsconfigPaths from "vite-tsconfig-paths";

// Fix Host/Origin mismatch when behind Shopify tunnel.
// React Router's CSRF check rejects POST requests where Host != Origin.
// When Shopify CLI proxies through a tunnel, Host is "localhost:PORT" while
// Origin is the tunnel URL. This middleware normalizes Host to match
// X-Forwarded-Host (set by Shopify CLI) before React Router sees it.
function forwardedHostPlugin() {
  return {
    name: "forwarded-host-fix",
    configureServer(server: any) {
      server.middlewares.use((req: any, _res: any, next: any) => {
        const fwd = req.headers["x-forwarded-host"];
        if (fwd && typeof fwd === "string") {
          req.headers["host"] = fwd;
        }
        next();
      });
    },
  };
}

// CORS plugin for /api/* routes.
// IMPORTANT: This plugin only runs under `vite dev`. In production (`react-router-serve`
// or any other adapter) the plugin is a no-op. Production CORS is therefore handled
// inside each route via `app/utils/cors.server.ts` (jsonWithCors / corsPreflight).
function corsPlugin() {
  return {
    name: "cors-plugin",
    configureServer(server: any) {
      server.middlewares.use((req: any, res: any, next: any) => {
        const url = req.url?.split("?")[0] || "";

        // Handle OPTIONS preflight requests
        if (req.method === "OPTIONS" && url.startsWith("/api/")) {
          res.setHeader("Access-Control-Allow-Origin", "*");
          res.setHeader("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
          res.setHeader("Access-Control-Allow-Headers", "Content-Type");
          res.statusCode = 204;
          res.end();
          return;
        }

        // For API routes, intercept res.end to add CORS headers before response is sent
        if (url.startsWith("/api/")) {
          const originalEnd = res.end.bind(res);
          res.end = function(...args: any[]) {
            if (!res.headersSent) {
              res.setHeader("Access-Control-Allow-Origin", "*");
              res.setHeader("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
              res.setHeader("Access-Control-Allow-Headers", "Content-Type");
            }
            return originalEnd(...args);
          };
        }

        next();
      });
    },
  };
}

// Shopify CLI injects the tunnel URL as HOST; production typically uses SHOPIFY_APP_URL.
const appUrl = process.env.SHOPIFY_APP_URL || process.env.HOST || "http://localhost";
const host = new URL(appUrl).hostname;

// When Shopify CLI is running, it provides its own HTTPS proxy and forwards to
// the backend over plain HTTP. Only enable HTTPS in Vite when running standalone.
const useHttps = !process.env.PORT;

export default defineConfig({
  define: {
    "process.env.SHOPIFY_API_KEY": JSON.stringify(process.env.SHOPIFY_API_KEY || ""),
  },
  server: {
    // Shopify CLI injects a random PORT that its proxy forwards to.
    // Falling back to 5173 keeps plain `npm run dev` working.
    host: "::",
    port: Number(process.env.PORT) || 5173,
    https: useHttps,
    // Allow the tunnel host (trycloudflare.com, ngrok, etc.) to reach Vite.
    allowedHosts: [
      host,
      "app.example.com",
      ".trycloudflare.com",
      ".ngrok-free.app",
      ".ngrok-free.dev",
      ".ngrok.app",
      ".ngrok.dev",
      ".ngrok.io",
    ],
    hmr: host === "localhost" ? undefined : { protocol: "wss", host, clientPort: 443 },
    fs: { allow: ["app", "node_modules"] },
  },
  plugins: [...(useHttps ? [basicSsl()] : []), forwardedHostPlugin(), reactRouter(), tsconfigPaths(), corsPlugin()],
});
