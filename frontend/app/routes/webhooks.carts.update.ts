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
  const { topic, shop, payload } = await authenticate.webhook(request);

  if (topic !== "CARTS_UPDATE") {
    return jsonResponse({ error: "Invalid webhook topic" }, { status: 400 });
  }

  try {
    const cart = payload as {
      id: number;
      token: string;
      line_items?: Array<{
        id: number;
        product_id: number;
        variant_id: number;
        title: string;
        quantity: number;
        price: string;
      }>;
    };

    if (GATEWAY_URL) {
      await fetch(`${GATEWAY_URL}/api/events/track`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          shop,
          event_type: "add_to_cart",
          source: "webhook",
          cart_token: cart.token,
          metadata: {
            lineItems: cart.line_items?.map((item) => ({
              productId: item.product_id,
              variantId: item.variant_id,
              title: item.title,
              quantity: item.quantity,
              price: item.price,
            })),
          },
        }),
      }).catch((err) => console.error("[carts/update] Gateway relay failed:", err));
    }

    console.log(`[carts/update] Cart ${cart.token} updated on ${shop}`);

    return jsonResponse({ success: true });
  } catch (error) {
    console.error("[carts/update] Error:", error);
    return jsonResponse({ error: "Internal server error" }, { status: 500 });
  }
}
