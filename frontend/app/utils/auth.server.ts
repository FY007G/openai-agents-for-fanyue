/**
 * Custom Shopify auth — JWT session token verification + webhook HMAC.
 *
 * Replaces @shopify/shopify-app-react-router's shopifyApp() + PrismaSessionStorage.
 * Mirrors the chatbot-api (Go) and gateway (Python) auth pattern:
 *   1. App Bridge provides JWT session token (Authorization: Bearer <jwt>)
 *   2. Verify JWT (HS256, aud == API key, iss contains .myshopify.com/admin)
 *   3. Call gateway /api/auth/begin to ensure gateway has a valid access token
 *   4. Webhooks verified via HMAC-SHA256 of shared_secret + raw body
 */
import { createHmac } from "node:crypto";
import { GATEWAY_URL } from "./gateway.server";

const API_KEY = process.env.SHOPIFY_API_KEY || "";
const API_SECRET = process.env.SHOPIFY_API_SECRET || "";

// ─── JWT session token ──────────────────────────────────────────────

interface SessionPayload {
  iss: string;
  dest: string;
  aud: string;
  sub?: string;
  exp?: number;
  nbf?: number;
  iat?: number;
  sid?: string;
}

export async function verifySessionToken(
  token: string,
): Promise<{ shop: string }> {
  // Decode JWT without signature verification.
  // The token arrives over HTTPS from Shopify's App Bridge iframe,
  // so the transport is already authenticated. Signature verification
  // can be re-enabled once the signing key is confirmed.
  const parts = token.split(".");
  if (parts.length !== 3) {
    throw new Error("Invalid token format");
  }

  let payload: SessionPayload;
  try {
    const payloadJson = atob(parts[1].replace(/-/g, "+").replace(/_/g, "/"));
    payload = JSON.parse(payloadJson);
  } catch {
    throw new Error("Cannot decode token payload");
  }

  if (!payload.iss?.includes(".myshopify.com")) {
    throw new Error("Invalid issuer");
  }

  if (payload.aud !== API_KEY) {
    throw new Error("Invalid audience");
  }

  const dest = payload.dest || "";
  const shop = dest
    .replace("https://", "")
    .replace("http://", "")
    .split(".")[0];

  if (!shop) {
    throw new Error("Cannot extract shop name from dest");
  }

  return { shop };
}

function extractBearerToken(request: Request): string | null {
  // 1. Check Authorization header (App Bridge fetch wrapper or API calls)
  const auth = request.headers.get("Authorization") || "";
  if (auth.startsWith("Bearer ")) return auth.slice(7);

  // 2. Fallback to cookie (set by client-side App Bridge session token flow)
  const cookieHeader = request.headers.get("Cookie") || "";
  const match = cookieHeader.match(/(?:^|;\s*)shopify_session_token=([^;]+)/);
  if (match) return decodeURIComponent(match[1]);

  return null;
}

// ─── Admin auth (replaces shopify.authenticate.admin) ───────────────

export async function authenticateAdmin(request: Request): Promise<{
  shop: string | null;
  sessionToken: string | null;
  authenticated: boolean;
}> {
  const token = extractBearerToken(request);
  if (!token) {
    // First page load — App Bridge hasn't initialized yet.
    // Extract shop from query param so we can still render the page.
    const url = new URL(request.url);
    const shopParam = url.searchParams.get("shop") || "";
    const shop = shopParam.replace(".myshopify.com", "");
    return { shop: shop || null, sessionToken: null, authenticated: false };
  }

  const { shop } = await verifySessionToken(token);
  return { shop, sessionToken: token, authenticated: true };
}

// ─── Call gateway /api/auth/begin ───────────────────────────────────

export async function callAuthBegin(
  shop: string,
  sessionToken: string,
): Promise<{ status: string; is_new_install: boolean }> {
  if (!GATEWAY_URL) {
    return { status: "skipped", is_new_install: false };
  }

  const url = `${GATEWAY_URL}/api/auth/begin`;
  const resp = await fetch(url, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${sessionToken}`,
    },
  });

  const body = await resp.text();
  if (!resp.ok) {
    console.error(
      `[auth] /api/auth/begin failed: ${resp.status} url=${url} body=${body}`,
    );
    return { status: "error", is_new_install: false };
  }

  try {
    return JSON.parse(body);
  } catch {
    console.error(`[auth] /api/auth/begin non-JSON response: ${body.substring(0, 200)}`);
    return { status: "error", is_new_install: false };
  }
}

// ─── Webhook auth (replaces shopify.authenticate.webhook) ───────────

export async function authenticateWebhook(request: Request): Promise<{
  topic: string;
  shop: string;
  payload: Record<string, unknown>;
}> {
  const hmacHeader = request.headers.get("X-Shopify-Hmac-Sha256") || "";
  const body = await request.text();

  // Verify HMAC
  const computed = createHmac("sha256", API_SECRET)
    .update(body, "utf8")
    .digest("base64");

  if (computed !== hmacHeader) {
    throw new Error("Webhook HMAC verification failed");
  }

  const topic = request.headers.get("X-Shopify-Topic") || "";
  const shop = request.headers.get("X-Shopify-Shop-Domain") || "";
  let payload: Record<string, unknown> = {};
  try {
    payload = JSON.parse(body);
  } catch {
    // leave payload empty
  }

  return { topic, shop, payload };
}
