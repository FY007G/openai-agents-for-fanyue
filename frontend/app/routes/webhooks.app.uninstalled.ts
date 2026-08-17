import type { ActionFunctionArgs } from "react-router";
import { authenticate } from "../shopify.server";
import { GATEWAY_URL } from "../utils/gateway.server";

function jsonResponse(data: unknown, options?: { status?: number }) {
  return new Response(JSON.stringify(data), {
    status: options?.status || 200,
    headers: { "Content-Type": "application/json" },
  });
}

export async function action({ request }: ActionFunctionArgs) {
  const { topic, shop } = await authenticate.webhook(request);

  if (topic !== "APP_UNINSTALLED") {
    return jsonResponse({ error: "Invalid webhook topic" }, { status: 400 });
  }

  try {
    if (GATEWAY_URL) {
      await fetch(`${GATEWAY_URL}/api/auth/uninstalled`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ shop_name: shop }),
      }).catch((err) => console.error("[app/uninstalled] Gateway relay failed:", err));
    }

    console.log(`[app/uninstalled] App uninstalled from ${shop}`);
    return jsonResponse({ success: true });
  } catch (error) {
    console.error("[app/uninstalled] Error:", error);
    return jsonResponse({ error: "Internal server error" }, { status: 500 });
  }
}
