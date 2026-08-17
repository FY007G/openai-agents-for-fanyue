import type { ActionFunctionArgs } from "react-router";
import { authenticate } from "../shopify.server";

function jsonResponse(data: unknown, options?: { status?: number }) {
  return new Response(JSON.stringify(data), {
    status: options?.status || 200,
    headers: { "Content-Type": "application/json" },
  });
}

export async function action({ request }: ActionFunctionArgs) {
  const { topic, shop, payload } = await authenticate.webhook(request);

  if (topic !== "CARTS_CREATE") {
    return jsonResponse({ error: "Invalid webhook topic" }, { status: 400 });
  }

  try {
    const cart = payload as {
      id: number;
      token: string;
    };

    console.log(`[carts/create] Cart ${cart.token} created on ${shop}`);

    return jsonResponse({ success: true });
  } catch (error) {
    console.error("[carts/create] Error:", error);
    return jsonResponse({ error: "Internal server error" }, { status: 500 });
  }
}
