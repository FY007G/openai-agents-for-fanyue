import { register } from "@shopify/web-pixels-extension";

let currentProduct = null;
let currentActionId = null;
let actionEventSource = null;
let overlayElement = null;
let styleElement = null;
let dwellTimers = [];

register(async ({ analytics, browser, settings, init }) => {
  const parsedSettings = parseSettings(settings);
  const apiEndpoint = normalizeUrl(parsedSettings.apiEndpoint);

  const EVENT_MAP = {
    page_view:       "Visitor Enter Store",
    product_view:    "View Product",
    add_to_cart:     "Add to Cart",
    remove_from_cart:"Remove from Cart",
    checkout_start:  "Initiate Checkout",
    purchase:        "Payment Completed",
    search:          "Search Product",
    cart_view:       "View Cart",
    variant_select:  "Selecting Variant",
    exit:            "Exit Store",
    pdp_dwell_15s:   "PDP Dwell Time 15s",
    pdp_dwell_30s:   "PDP Dwell Time 30s",
    view_category:   "View Category",
  };

  if (!apiEndpoint) {
    console.warn("[behavior-pixel] Missing apiEndpoint setting; events will not be sent.");
    return;
  }

  const shop = init.data.shop.myshopifyDomain.replace(/\.myshopify\.com$/, "");
  const visitorId = await ensureVisitorId(browser);
  const sessionId = await ensureSessionId(browser);

  initializeActionOverlay(init.context.document);

  if (apiEndpoint) {
    subscribeActionStream(apiEndpoint, shop, visitorId, init.context.document);
  } else {
    console.warn("[behavior-pixel] Missing apiEndpoint setting; AI action cards will not be received.");
  }

  const send = (event_type, data) => {
    // Renew session cookie on each event (30-min inactivity timeout)
    try {
      browser.cookie.set(`_bt_session_id=${sessionId}; path=/; max-age=1800`);
    } catch { /* cookie set may fail under strict privacy */ }

    const body = JSON.stringify({
      shop,
      visitor_id: visitorId,
      session_id: sessionId,
      event_type,
      source: "pixel",
      occurred_at: Date.now(),
      page_url: init.context.document.location.href,
      referrer: init.context.document.referrer,
      user_agent: init.context.navigator.userAgent,
      ...data,
    });

    // Use text/plain to bypass CORS preflight; backend still parses JSON from body.
    fetch(`${apiEndpoint}/api/events/track`, {
      method: "POST",
      headers: { "Content-Type": "text/plain" },
      body,
      keepalive: true,
    }).catch((err) => {
      console.warn("[behavior-pixel] send failed", err);
    });
  };

  const trackVariantSelection = () => {
    const doc = init.context?.document;
    if (!doc?.addEventListener) return;

    doc.addEventListener("change", (e) => {
      if (e.target?.name !== "id") return;
      send("variant_select", {
        variant_id: e.target.value,
      });
    });
  };

  trackVariantSelection();

  analytics.subscribe("page_viewed", () => send("page_view", {}));

  analytics.subscribe("product_viewed", (event) => {
    const variant =
      event.data?.productVariant || event.data?.product?.variants?.[0];

    currentProduct = variant
      ? {
          product_id: variant.product?.id,
          variant_id: variant.id,
        }
      : null;
    const productSnapshot = {
      product_id: currentProduct?.product_id,
      variant_id: currentProduct?.variant_id,
    };

    send("product_view", {
      product_id: variant?.product?.id || event.data?.product?.id,
      product_title: variant?.product?.title || event.data?.product?.title,
      variant_id: variant?.id,
      value: toNumber(variant?.price?.amount),
      currency: variant?.price?.currencyCode,
    });

    // Clear previous dwell timers so stale events aren't sent for navigated-away products
    dwellTimers.forEach(t => clearTimeout(t));
    dwellTimers = [];

    dwellTimers.push(setTimeout(() => {
      send("pdp_dwell_15s", {
        product_id: productSnapshot.product_id,
        variant_id: productSnapshot.variant_id,
        dwell_seconds: 15,
      });
    }, 15000));

    dwellTimers.push(setTimeout(() => {
      send("pdp_dwell_30s", {
        product_id: productSnapshot.product_id,
        variant_id: productSnapshot.variant_id,
        dwell_seconds: 30,
      });
    }, 30000));
  });

  analytics.subscribe("search_submitted", (event) => {
    send("search", { query: event.data?.searchResult?.query });
  });

  analytics.subscribe("product_added_to_cart", (event) => {
    const line = event.data?.cartLine;
    send("add_to_cart", {
      product_id: line?.merchandise?.product?.id,
      product_title: line?.merchandise?.product?.title,
      variant_id: line?.merchandise?.id,
      value: toNumber(line?.cost?.totalAmount?.amount),
      currency: line?.cost?.totalAmount?.currencyCode,
    });
  });

  analytics.subscribe("product_removed_from_cart", (event) => {
    const line = event.data?.cartLine;
    send("remove_from_cart", {
      product_id: line?.merchandise?.product?.id,
      product_title: line?.merchandise?.product?.title,
      variant_id: line?.merchandise?.id,
    });
  });

  analytics.subscribe("checkout_started", (event) => {
    const checkout = event.data?.checkout;
    send("checkout_start", {
      value: toNumber(checkout?.totalPrice?.amount),
      currency: checkout?.currencyCode,
      metadata: {
        item_count: checkout?.lineItems?.length,
      },
    });
  });

  analytics.subscribe("checkout_completed", (event) => {
    const checkout = event.data?.checkout;
    send("purchase", {
      order_id: checkout?.order?.id,
      value: toNumber(checkout?.totalPrice?.amount),
      currency: checkout?.currencyCode,
    });
  });

  analytics.subscribe(
    "collection_viewed",
    (event) => {
      send("view_category", {
        category_name:
          event.data?.collection?.title,
      });
    },
  );
});

function subscribeActionStream(baseUrl, shop, visitorId, doc) {
  if (!doc || !doc.createElement) return;
  if (!baseUrl) return;

  const normalizedBase = baseUrl.replace(/\/$/, "");
  const streamUrl = `${normalizedBase}/api/events/actions/stream?shop=${encodeURIComponent(shop)}&visitor_id=${encodeURIComponent(visitorId)}`;

  if (actionEventSource) {
    try { actionEventSource.close(); } catch { /* noop */ }
    actionEventSource = null;
  }

  const fetchMissed = () => {
    fetch(`${normalizedBase}/api/events/actions/pending?shop=${encodeURIComponent(shop)}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        const actions = data?.actions || [];
        for (const action of actions) {
          if (action?.action_type !== "site_message") continue;
          renderActionCard({
            event: "show_card",
            action_id: action.action_id,
            action_type: action.action_content?.message_type || "site_message",
            parameters: action.action_content || {},
          }, doc);
        }
      })
      .catch((err) => console.warn("[behavior-pixel] fetch missed actions failed", err));
  };

  try {
    actionEventSource = new EventSource(streamUrl);
  } catch (err) {
    console.warn("[behavior-pixel] EventSource init failed", err);
    setTimeout(() => subscribeActionStream(baseUrl, shop, visitorId, doc), 5000);
    return;
  }

  actionEventSource.onopen = () => {
    console.log("[behavior-pixel] Action SSE connected", streamUrl);
    fetchMissed();
  };

  actionEventSource.onmessage = (evt) => {
    if (!evt?.data) return;
    try {
      const msg = JSON.parse(evt.data);
      if (msg?.event === "show_card") {
        renderActionCard(msg, doc);
      }
    } catch (err) {
      console.warn("[behavior-pixel] invalid SSE message", err, evt.data);
    }
  };

  actionEventSource.onerror = (err) => {
    console.warn("[behavior-pixel] Action SSE error, reconnecting in 5s", err);
    try { actionEventSource.close(); } catch { /* noop */ }
    actionEventSource = null;
    setTimeout(() => subscribeActionStream(baseUrl, shop, visitorId, doc), 5000);
  };
}

function initializeActionOverlay(doc) {
  if (!doc || !doc.body) return;
  injectStyles(doc);

  overlayElement = doc.getElementById("sa-action-overlay");
  if (overlayElement) return;

  overlayElement = doc.createElement("div");
  overlayElement.id = "sa-action-overlay";
  overlayElement.innerHTML = `
    <div class="sa-action-card" id="sa-action-card">
      <div class="sa-card-header">
        <div class="sa-card-title" id="sa-card-title"></div>
        <button class="sa-card-close" id="sa-card-close" type="button">×</button>
      </div>
      <div class="sa-card-body" id="sa-card-body"></div>
      <div class="sa-card-actions" id="sa-card-actions"></div>
    </div>
  `;
  doc.body.appendChild(overlayElement);
  overlayElement.addEventListener("click", (event) => {
    const target = event.target;
    if (target === overlayElement) {
      closeActionOverlay();
      return;
    }
    if (target?.matches?.(".sa-card-close")) {
      closeActionOverlay();
      return;
    }
    if (target?.matches?.("[data-action=copy-coupon]")) {
      const code = target.getAttribute("data-code");
      if (code) {
        copyText(code);
      }
      return;
    }
    if (target?.matches?.("[data-action=close]")) {
      closeActionOverlay();
      return;
    }
  });
}

function renderActionCard(msg, doc) {
  if (!overlayElement) initializeActionOverlay(doc);
  if (!overlayElement) return;

  const { action_type: actionType, parameters = {}, action_id: actionId } = msg;
  currentActionId = actionId;

  const title = getCardTitle(actionType, parameters);
  const body = getCardBody(actionType, parameters);
  const actionsHtml = getCardActions(actionType, parameters);

  overlayElement.querySelector("#sa-card-title").textContent = title;
  overlayElement.querySelector("#sa-card-body").innerHTML = body;
  overlayElement.querySelector("#sa-card-actions").innerHTML = actionsHtml;
  overlayElement.classList.add("sa-visible");
}

function closeActionOverlay() {
  if (!overlayElement) return;
  overlayElement.classList.remove("sa-visible");
  currentActionId = null;
}

function getCardTitle(actionType, parameters) {
  switch (actionType) {
    case "coupon_card": return "优惠券已就绪";
    case "product_recommendation": return "为您推荐";
    case "smart_assistant_text": return "智能助手";
    case "countdown_timer": return "限时优惠";
    case "free_shipping": return "免运费优惠";
    case "cart_payment_reminder": return "购物车提醒";
    case "feedback_reward": return "感谢您的反馈";
    default: return "AI 推荐";
  }
}

function getCardBody(actionType, parameters) {
  const reason = parameters.reason || parameters.description || "";
  switch (actionType) {
    case "coupon_card": {
      const code = parameters.discount_code || parameters.coupon_code || "已生成优惠券";
      return `<div class="sa-card-copy">优惠码：<strong>${escapeHtml(code)}</strong></div><div>${escapeHtml(reason || "点击复制并在结账时使用。")}</div>`;
    }
    case "product_recommendation": {
      return `<div>${escapeHtml(reason || "我们为您挑选了这款商品。")}</div>`;
    }
    case "smart_assistant_text": {
      return `<div>${escapeHtml(reason || parameters.text || "这里有一个智能建议。")}</div>`;
    }
    case "countdown_timer": {
      const minutes = parameters.duration_minutes ?? 15;
      return `<div>优惠将在 <strong>${escapeHtml(String(minutes))} 分钟</strong> 内过期。</div><div>${escapeHtml(reason || "请尽快完成购买。")}</div>`;
    }
    case "free_shipping": {
      return `<div>${escapeHtml(reason || "已为您开启免运费活动。")}</div>`;
    }
    case "cart_payment_reminder": {
      return `<div>${escapeHtml(reason || "您的购物车中有未完成订单。")}</div>`;
    }
    case "feedback_reward": {
      return `<div>${escapeHtml(reason || "感谢您的反馈，奖励已准备好。")}</div>`;
    }
    default: {
      return `<div>${escapeHtml(reason || "AI 已为您推荐一个操作。")}</div>`;
    }
  }
}

function getCardActions(actionType, parameters) {
  const actions = [];
  if (actionType === "coupon_card") {
    const code = parameters.discount_code || parameters.coupon_code || "";
    if (code) {
      actions.push(`<button class="sa-card-button" type="button" data-action="copy-coupon" data-code="${escapeAttribute(code)}">复制优惠码</button>`);
    }
  }
  if (actionType === "product_recommendation" && parameters.product_url) {
    actions.push(`<a class="sa-card-button sa-button-primary" href="${escapeAttribute(parameters.product_url)}">查看商品</a>`);
  }
  actions.push(`<button class="sa-card-button sa-button-secondary" type="button" data-action="close">关闭</button>`);
  return actions.join("");
}

function copyText(text) {
  if (!text) return;
  if (navigator && navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).catch((err) => {
      console.warn("[behavior-pixel] copy failed", err);
    });
  } else {
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.focus();
    textarea.select();
    try {
      document.execCommand("copy");
    } catch (err) {
      console.warn("[behavior-pixel] copy fallback failed", err);
    }
    document.body.removeChild(textarea);
  }
}

function injectStyles(doc) {
  if (!doc || !doc.head) return;
  if (styleElement) return;

  styleElement = doc.createElement("style");
  styleElement.textContent = `
    #sa-action-overlay {
      position: fixed;
      inset: 0;
      display: none;
      align-items: center;
      justify-content: center;
      background: rgba(0,0,0,.4);
      z-index: 2147483647;
      padding: 16px;
    }
    #sa-action-overlay.sa-visible {
      display: flex;
    }
    .sa-action-card {
      width: min(100%, 420px);
      background: #fff;
      border-radius: 18px;
      box-shadow: 0 24px 60px rgba(0,0,0,.18);
      padding: 20px;
      font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      color: #111;
    }
    .sa-card-header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      margin-bottom: 16px;
    }
    .sa-card-title {
      font-size: 18px;
      font-weight: 700;
    }
    .sa-card-close {
      border: none;
      background: transparent;
      color: #555;
      font-size: 24px;
      line-height: 1;
      cursor: pointer;
    }
    .sa-card-body {
      font-size: 14px;
      line-height: 1.6;
      color: #333;
      margin-bottom: 18px;
    }
    .sa-card-copy {
      margin-bottom: 12px;
      font-weight: 600;
    }
    .sa-card-actions {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
    }
    .sa-card-button {
      border: 1px solid #ddd;
      border-radius: 999px;
      background: #fff;
      color: #111;
      padding: 10px 16px;
      cursor: pointer;
      text-decoration: none;
      font-size: 13px;
      min-width: 90px;
      text-align: center;
    }
    .sa-button-primary {
      background: #0046be;
      color: #fff;
      border-color: transparent;
    }
    .sa-button-secondary {
      background: #f3f4f6;
      color: #111;
    }
  `;
  doc.head.appendChild(styleElement);
}

function parseSettings(settings) {
  if (!settings) return {};
  try {
    return typeof settings === "string" ? JSON.parse(settings) : settings;
  } catch {
    return {};
  }
}

function normalizeUrl(value) {
  if (!value) return "";
  return String(value).trim().replace(/\/$/, "");
}

function escapeHtml(value) {
  if (value == null) return "";
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function escapeAttribute(value) {
  if (value == null) return "";
  return escapeHtml(String(value)).replace(/"/g, "&quot;");
}

async function ensureVisitorId(browser) {
  const key = "_bt_visitor_id";
  try {
    const existing = await browser.cookie.get(key);
    if (existing) return existing;
  } catch {
    // ignore
  }
  const id = `v_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
  try {
    await browser.cookie.set(`${key}=${id}; path=/; max-age=${60 * 60 * 24 * 365}`);
  } catch {
    // cookie set may fail under strict privacy; fall back to in-memory id
  }
  return id;
}

async function ensureSessionId(browser) {
  const key = "_bt_session_id";
  try {
    const existing = await browser.cookie.get(key);
    if (existing) return existing;
  } catch {
    // ignore
  }
  const id = `s_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
  try {
    await browser.cookie.set(`${key}=${id}; path=/; max-age=1800`);
  } catch {
    // cookie set may fail under strict privacy
  }
  return id;
}

function toNumber(value) {
  if (value === undefined || value === null) return undefined;
  const n = Number(value);
  return Number.isFinite(n) ? n : undefined;
}
