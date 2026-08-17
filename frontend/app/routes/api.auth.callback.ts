import type { LoaderFunctionArgs } from "react-router";
import { GATEWAY_URL } from "../utils/gateway.server";

const API_KEY = process.env.SHOPIFY_API_KEY || "";
const API_SECRET = process.env.SHOPIFY_API_SECRET || "";

/**
 * OAuth callback — Shopify redirects here after the merchant authorizes the app.
 * Exchange the authorization code for an offline access token via gateway,
 * then redirect back to the app home.
 */
export async function loader({ request }: LoaderFunctionArgs) {
  const url = new URL(request.url);
  const code = url.searchParams.get("code");
  const shop = url.searchParams.get("shop") || "";

  if (!code || !shop) {
    return new Response("Missing code or shop", { status: 400 });
  }

  // Exchange code for access token via Shopify
  const shopName = shop.replace(".myshopify.com", "");
  const tokenUrl = `https://${shopName}.myshopify.com/admin/oauth/access_token`;
  const tokenResp = await fetch(tokenUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      client_id: API_KEY,
      client_secret: API_SECRET,
      code,
    }),
  });

  if (!tokenResp.ok) {
    const body = await tokenResp.text();
    console.error(`[oauth/callback] Token exchange failed: ${tokenResp.status} ${body}`);
    return new Response("Token exchange failed", { status: 500 });
  }

  const tokenData = await tokenResp.json();
  const accessToken = tokenData.access_token || "";
  const scope = tokenData.scope || "";

  if (!accessToken) {
    return new Response("No access token in response", { status: 500 });
  }

  // Save to gateway DB
  if (GATEWAY_URL) {
    try {
      await fetch(`${GATEWAY_URL}/api/auth/save-token`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          shop_name: shopName,
          access_token: accessToken,
          scope,
        }),
      });
    } catch (e) {
      console.error("[oauth/callback] Failed to save token to gateway:", e);
    }
  }

  // Redirect back to the app
  const appUrl = process.env.SHOPIFY_APP_URL || `https://${shop}/admin`;
  return new Response(null, {
    status: 302,
    headers: { Location: `${appUrl}?shop=${shop}&auth=success` },
  });
}
