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

  if (topic !== "CHECKOUTS_CREATE") {
    return jsonResponse({ error: "Invalid webhook topic" }, { status: 400 });
  }

  try {
    const checkout = payload as {
      id: number;
      token: string;
      cart_token?: string;
      total_price: string;
      currency: string;
      line_items?: Array<{
        product_id: number;
        variant_id: number;
        title: string;
        price: string;
        quantity: number;
      }>;
    };

    if (GATEWAY_URL) {
      await fetch(`${GATEWAY_URL}/api/events/track`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          shop,
          event_type: "checkout_start",
          source: "webhook",
          cart_token: checkout.cart_token,
          value: parseFloat(checkout.total_price),
          currency: checkout.currency,
          metadata: {
            checkoutId: checkout.id,
            checkoutToken: checkout.token,
            lineItems: checkout.line_items?.map((item) => ({
              productId: item.product_id,
              variantId: item.variant_id,
              title: item.title,
              price: item.price,
              quantity: item.quantity,
            })),
          },
        }),
      }).catch((err) => console.error("[checkouts/create] Gateway relay failed:", err));
    }

    console.log(`[checkouts/create] Checkout ${checkout.token} started on ${shop}`);

    return jsonResponse({ success: true });
  } catch (error) {
    console.error("[checkouts/create] Error:", error);
    return jsonResponse({ error: "Internal server error" }, { status: 500 });
  }
}
