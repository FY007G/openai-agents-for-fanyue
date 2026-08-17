import { useEffect } from "react";
import type { LoaderFunctionArgs } from "react-router";
import { Outlet, useLoaderData, useLocation, useNavigate, useRevalidator } from "react-router";
import { AppProvider, Tabs } from "@shopify/polaris";
import "@shopify/polaris/build/esm/styles.css";
import { authenticate, callAuthBegin } from "../shopify.server";

export async function loader({ request }: LoaderFunctionArgs) {
  const { shop, sessionToken, authenticated } = await authenticate.admin(request);

  let needOAuth = false;
  if (authenticated && shop && sessionToken) {
    const result = await callAuthBegin(shop, sessionToken);
    needOAuth = result.status === "need_oauth";
  }

  return Response.json({
    apiKey: process.env.SHOPIFY_API_KEY || "",
    shop,
    authenticated,
    needOAuth,
    gatewayUrl: process.env.GATEWAY_URL || "",
  });
}

/** On client: poll for App Bridge session token, set cookie, then revalidate. */
function useSessionTokenCookie() {
  const revalidator = useRevalidator();
  const { authenticated } = useLoaderData<typeof loader>();

  useEffect(() => {
    if (authenticated) return;

    let cancelled = false;

    (async () => {
      for (let i = 0; i < 30; i++) {
        if (cancelled) return;
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        const shopify = (window as any).shopify;
        if (shopify?.idToken) {
          try {
            const token = await shopify.idToken();
            if (token) {
              document.cookie = `shopify_session_token=${token}; path=/; SameSite=Lax; max-age=3600`;
              revalidator.revalidate();
              return;
            }
          } catch {
            // not ready
          }
        }
        await new Promise((r) => setTimeout(r, 500));
      }
    })();

    return () => { cancelled = true; };
  }, [authenticated, revalidator]);
}

const DASHBOARD_TABS = [
  { id: "smart-ops", content: "AI 智能运营", path: "/app" },
  { id: "sales-value", content: "AI 销售价值", path: "/app/sales-value" },
  { id: "service-value", content: "AI 客服价值", path: "/app/service-value" },
];

export default function App() {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const data = useLoaderData() as any;
  const apiKey: string = data.apiKey || "";
  const shop: string = data.shop || "";
  const authenticated: boolean = !!data.authenticated;
  const needOAuth: boolean = !!data.needOAuth;
  const gatewayUrl: string = data.gatewayUrl || "";
  const navigate = useNavigate();

  useSessionTokenCookie();

  useEffect(() => {
    if (needOAuth && shop && gatewayUrl) {
      window.location.href = `${gatewayUrl}/api/auth/authorize?shop=${shop}`;
    }
  }, [needOAuth, shop, gatewayUrl]);

  if (!apiKey) {
    return (
      <div style={{ padding: 24, textAlign: "center", color: "#6d7175" }}>
        缺少 SHOPIFY_API_KEY 配置
      </div>
    );
  }

  const routerLocation = useLocation();
  const selectedTab = DASHBOARD_TABS.findIndex((t) => t.path === routerLocation.pathname) || 0;

  const handleTabChange = (selectedIndex: number) => {
    navigate(DASHBOARD_TABS[selectedIndex].path);
  };

  return (
    <AppProvider
      apiKey={apiKey}
      router={{ location: typeof window !== "undefined" ? window.location.href : "" }}
      i18n={{ Polaris: {} }}
    >
      {authenticated ? (
        <>
          <Tabs tabs={DASHBOARD_TABS.map((t) => ({ id: t.id, content: t.content }))} selected={selectedTab} onSelect={handleTabChange} />
          <Outlet />
        </>
      ) : (
        <div style={{ padding: 24, textAlign: "center", color: "#6d7175" }}>
          正在验证身份…
        </div>
      )}
    </AppProvider>
  );
}
