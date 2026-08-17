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

  if (topic !== "ORDERS_CREATE") {
    return jsonResponse({ error: "Invalid webhook topic" }, { status: 400 });
  }

  try {
    const order = payload as {
      id: number;
      name: string;
      total_price: string;
      currency: string;
      cart_token?: string;
      checkout_token?: string;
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
          event_type: "purchase",
          source: "webhook",
          cart_token: order.cart_token,
          order_id: String(order.id),
          value: parseFloat(order.total_price),
          currency: order.currency,
          metadata: {
            orderName: order.name,
            lineItems: order.line_items?.map((item) => ({
              productId: item.product_id,
              variantId: item.variant_id,
              title: item.title,
              price: item.price,
              quantity: item.quantity,
            })),
          },
        }),
      }).catch((err) => console.error("[orders/create] Gateway relay failed:", err));
    }

    console.log(`[orders/create] Recorded purchase for order ${order.id} from ${shop}`);

    return jsonResponse({ success: true });
  } catch (error) {
    console.error("[orders/create] Error:", error);
    return jsonResponse({ error: "Internal server error" }, { status: 500 });
  }
}
