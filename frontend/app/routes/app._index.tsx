import { useEffect, useState } from "react";
import type { LoaderFunctionArgs, MetaFunction } from "react-router";
import { useLoaderData, useRevalidator, useSearchParams } from "react-router";
import {
  Page,
  Card,
  Text,
  Grid,
  Badge,
  Box,
  BlockStack,
  InlineStack,
  Select,
  Pagination,
} from "@shopify/polaris";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { authenticate } from "../shopify.server";
import { GATEWAY_URL } from "../utils/gateway.server";

export const meta: MetaFunction = () => [
  { title: "AI 智能运营" },
];

const CORE_EVENT_TYPES = [
  "page_view",
  "product_view",
  "add_to_cart",
  "checkout_start",
  "purchase",
] as const;

const EVENT_LABELS: Record<string, string> = {
  page_view: "页面浏览",
  product_view: "商品浏览",
  add_to_cart: "加入购物车",
  checkout_start: "开始结账",
  purchase: "完成购买",
};

const INSIGHT_LABELS: Record<string, string> = {
  repeated_product_view: "重复浏览",
  comparison_shopping: "比价行为",
  search_no_results: "搜索无果",
  session_churn: "会话流失",
  checkout_abandoned: "弃购行为",
  cart_abandoned: "加购未购",
  batch_analysis: "批量分析",
};

export async function loader({ request }: LoaderFunctionArgs) {
  const { shop, sessionToken, authenticated } = await authenticate.admin(request);

  if (!authenticated || !shop) {
    return Response.json({ shop: null, rows: [], pixelStatus: { status: "pending" }, behaviorSignals: null, aiDecisions: null });
  }

  const url = new URL(request.url);
  const days = parseInt(url.searchParams.get("days") || "7", 10);
  const decisionPage = parseInt(url.searchParams.get("dp") || "1", 10);

  const authHeaders: Record<string, string> = sessionToken
    ? { Authorization: `Bearer ${sessionToken}` }
    : {};

  // Fetch pre-aggregated metrics from Gateway (no client-side aggregation)
  let metricsDashboard: {
    shop: string;
    days: number;
    totals: Record<string, { count: number; sum_value: number; currency: string }>;
    trend: Array<{ label: string; counts: Record<string, number> }>;
  } | null = null;
  if (GATEWAY_URL) {
    try {
      const resp = await fetch(`${GATEWAY_URL}/api/metrics/dashboard?shop=${encodeURIComponent(shop)}&source=pixel&days=${days}`, {
        headers: authHeaders,
      });
      if (resp.ok) metricsDashboard = await resp.json();
    } catch (e) {
      console.error("[Dashboard] Failed to fetch metrics dashboard from Gateway:", e);
    }
  }

  // Pixel activation
  const pixelStatus = GATEWAY_URL
    ? await fetch(`${GATEWAY_URL}/api/pixel/activate`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders },
        body: JSON.stringify({ shop_name: shop, app_url: GATEWAY_URL }),
      })
        .then((r) => r.json())
        .catch((err: unknown) => ({
          status: "error",
          message: err instanceof Error ? err.message : String(err),
        }))
    : { status: "skipped", message: "GATEWAY_URL not set" };

  // Fetch behavior signals + insights
  let behaviorSignals = null;
  if (GATEWAY_URL) {
    try {
      const resp = await fetch(`${GATEWAY_URL}/api/dashboard/behavior-signals?shop=${encodeURIComponent(shop)}&days=${days}`, {
        headers: authHeaders,
      });
      if (resp.ok) behaviorSignals = await resp.json();
    } catch (e) { console.error("[Dashboard] behavior-signals fetch failed:", e); }
  }

  // Fetch AI decisions
  let aiDecisions = null;
  if (GATEWAY_URL) {
    try {
      const resp = await fetch(`${GATEWAY_URL}/api/dashboard/ai-decisions?shop=${encodeURIComponent(shop)}&days=${days}&page=${decisionPage}&page_size=5`, {
        headers: authHeaders,
      });
      if (resp.ok) aiDecisions = await resp.json();
    } catch (e) { console.error("[Dashboard] ai-decisions fetch failed:", e); }
  }

  return Response.json({
    shop,
    appUrl: GATEWAY_URL || "(not set — set GATEWAY_URL env)",
    gatewayUrl: GATEWAY_URL,
    metricsDashboard,
    pixelStatus,
    days,
    behaviorSignals,
    aiDecisions,
  });
}

interface LoaderData {
  shop: string;
  appUrl: string;
  gatewayUrl: string;
  metricsDashboard: {
    shop: string;
    days: number;
    totals: Record<string, { count: number; sum_value: number; currency: string }>;
    trend: Array<{ label: string; counts: Record<string, number> }>;
  } | null;
  pixelStatus: { status: string; message?: string };
  days: number;
  behaviorSignals: {
    signals: {
      active_visitors: number;
      product_views: number;
      cart_abandoned: number;
      checkout_abandoned: number;
      searches: number;
      zero_result_searches: number;
    };
    insights: Array<{ pattern: string; count: number; description: string }>;
  } | null;
  aiDecisions: {
    decisions: Array<{
      stream_id: number;
      created_at: string;
      stream_trigger: string | null;
      analysis_summary: string | null;
      skipped_reason: string | null;
      action: {
        action_id: string;
        action_type: string;
        risk_level: string;
        status: string;
      } | null;
    }>;
    total: number;
    page: number;
    page_size: number;
  } | null;
}

interface LiveDelta {
  eventType: string;
  count: number;
  value: number;
}

export default function Dashboard() {
  const data = useLoaderData() as LoaderData;
  const revalidator = useRevalidator();
  const [, setSearchParams] = useSearchParams();
  const [live, setLive] = useState<LiveDelta[]>([]);
  const [connected, setConnected] = useState(false);
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);

  const days = data.days;
  const decisionPage = data.aiDecisions?.page || 1;
  const decisionTotal = data.aiDecisions?.total || 0;
  const decisionTotalPages = Math.ceil(decisionTotal / 5);

  // SSE — still drives live "connected" badge; live deltas overlay server totals
  useEffect(() => {
    const es = new EventSource(`${data.gatewayUrl}/api/metrics/stream?shop=${encodeURIComponent(data.shop)}`);
    es.onopen = () => setConnected(true);
    es.onerror = () => setConnected(false);
    es.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type !== "metric") return;
        setLive((prev) => [...prev, { eventType: msg.eventType, count: 1, value: typeof msg.value === "number" ? msg.value : 0 }]);
      } catch (e) { console.warn("[Dashboard] SSE message parse failed:", e); }
    };
    const resyncTimer = setInterval(() => { revalidator.revalidate(); setLive([]); }, 10_000);
    return () => { clearInterval(resyncTimer); es.close(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const aggregated = aggregate(data.metricsDashboard, live);
  const trend = trendFromDashboard(data.metricsDashboard);

  return (
    <Page title="AI 智能运营">
      <BlockStack gap="400">
        {/* Controls */}
        <InlineStack gap="200" align="start" blockAlign="center">
          <Text as="span" variant="bodyMd" tone="subdued">店铺: {data.shop} · </Text>
          <Badge tone={connected ? "success" : "critical"}>
            {connected ? "实时" : "离线"}
          </Badge>
          {data.pixelStatus.status !== "unchanged" && (
            <Text as="span" variant="bodyMd" tone="subdued">
              Pixel: {data.pixelStatus.status}
              {data.pixelStatus.message ? ` (${data.pixelStatus.message})` : ""}
            </Text>
          )}
          <div style={{ marginLeft: "auto", minWidth: 120 }}>
            <Select
              labelInline
              label="时间范围"
              options={[
                { label: "近 1 天", value: "1" },
                { label: "近 7 天", value: "7" },
                { label: "近 30 天", value: "30" },
              ]}
              value={String(days)}
              onChange={(v) => { setSearchParams((prev) => { prev.set("days", v); prev.delete("dp"); return prev; }); }}
            />
          </div>
        </InlineStack>

        {/* Behavior Signal Cards */}
        {data.behaviorSignals && (
          <Card>
            <Text variant="headingMd" as="h2">行为信号</Text>
            <Grid columns={{ xs: 2, sm: 3, md: 3, lg: 6 }}>
              <Grid.Cell columnSpan={{ xs: 1, sm: 1, md: 1, lg: 1 }}>
                <MetricCard label="活跃访客" count={data.behaviorSignals.signals.active_visitors} />
              </Grid.Cell>
              <Grid.Cell columnSpan={{ xs: 1, sm: 1, md: 1, lg: 1 }}>
                <MetricCard label="商品浏览" count={data.behaviorSignals.signals.product_views} />
              </Grid.Cell>
              <Grid.Cell columnSpan={{ xs: 1, sm: 1, md: 1, lg: 1 }}>
                <MetricCard label="加购未购" count={data.behaviorSignals.signals.cart_abandoned} />
              </Grid.Cell>
              <Grid.Cell columnSpan={{ xs: 1, sm: 1, md: 1, lg: 1 }}>
                <MetricCard label="弃购未付" count={data.behaviorSignals.signals.checkout_abandoned} />
              </Grid.Cell>
              <Grid.Cell columnSpan={{ xs: 1, sm: 1, md: 1, lg: 1 }}>
                <MetricCard label="搜索次数" count={data.behaviorSignals.signals.searches} />
              </Grid.Cell>
              <Grid.Cell columnSpan={{ xs: 1, sm: 1, md: 1, lg: 1 }}>
                <MetricCard label="搜索无果" count={data.behaviorSignals.signals.zero_result_searches} />
              </Grid.Cell>
            </Grid>
          </Card>
        )}

        {/* Behavior Insights */}
        {data.behaviorSignals?.insights && data.behaviorSignals.insights.length > 0 && (
          <Card>
            <Text variant="headingMd" as="h2">行为洞察</Text>
            <Grid columns={{ xs: 2, sm: 2, md: 4 }}>
              {data.behaviorSignals.insights.map((insight) => (
                <Grid.Cell key={insight.pattern} columnSpan={{ xs: 1, sm: 1, md: 1 }}>
                  <Card>
                    <BlockStack gap="100" inlineAlign="center">
                      <Text variant="heading2xl" as="p">{insight.count.toLocaleString()}</Text>
                      <Text variant="bodyMd" tone="subdued" as="p">{INSIGHT_LABELS[insight.pattern] || insight.pattern}</Text>
                      <Text variant="bodySm" tone="subdued" as="p">{insight.description}</Text>
                    </BlockStack>
                  </Card>
                </Grid.Cell>
              ))}
            </Grid>
          </Card>
        )}

        {/* AI Decisions Timeline */}
        {data.aiDecisions && (
          <Card>
            <Text variant="headingMd" as="h2">AI 决策时间线</Text>
            {data.aiDecisions.decisions.length === 0 ? (
              <Text variant="bodyMd" tone="subdued" as="p">暂无 AI 决策记录</Text>
            ) : (
              <BlockStack gap="300">
                {data.aiDecisions.decisions.map((d) => (
                  <Card key={d.stream_id} padding="300">
                    <InlineStack gap="200" blockAlign="center">
                      <Text variant="bodySm" as="p">{new Date(d.created_at).toLocaleString()}</Text>
                      {d.stream_trigger && <Badge>{d.stream_trigger}</Badge>}
                      {d.action && (
                        <>
                          <Badge tone={d.action.risk_level === "high" ? "warning" : undefined}>{d.action.action_type}</Badge>
                          <Badge tone={d.action.status === "pending_approval" ? "attention" : d.action.status === "sent" ? "success" : undefined}>
                            {d.action.status}
                          </Badge>
                        </>
                      )}
                      {d.skipped_reason && <Badge>{`跳过: ${d.skipped_reason}`}</Badge>}
                    </InlineStack>
                    {d.analysis_summary && (
                      <div style={{ marginTop: 4 }}>
                        <Text variant="bodyMd" as="p">{d.analysis_summary}</Text>
                      </div>
                    )}
                  </Card>
                ))}
                {decisionTotalPages > 1 && (
                  <Pagination
                    hasPrevious={decisionPage > 1}
                    hasNext={decisionPage < decisionTotalPages}
                    onPrevious={() => setSearchParams((prev) => { prev.set("dp", String(decisionPage - 1)); return prev; })}
                    onNext={() => setSearchParams((prev) => { prev.set("dp", String(decisionPage + 1)); return prev; })}
                  />
                )}
              </BlockStack>
            )}
          </Card>
        )}

        {/* Core Metrics (existing) */}
        <Card>
          <Text variant="headingMd" as="h2">近 {data.days} 天核心指标</Text>
          <Grid columns={{ xs: 2, sm: 3, md: 3, lg: 5 }}>
            {CORE_EVENT_TYPES.map((type) => (
              <Grid.Cell key={type} columnSpan={{ xs: 1, sm: 1, md: 1, lg: 1 }}>
                <MetricCard
                  label={EVENT_LABELS[type]}
                  count={aggregated[type]?.count ?? 0}
                  sumValue={type === "purchase" ? aggregated[type]?.sumValue : undefined}
                />
              </Grid.Cell>
            ))}
          </Grid>
        </Card>

        {/* Funnel */}
        <Card>
          <Text variant="headingMd" as="h2">转化漏斗</Text>
          <div style={{ width: "100%", height: 280 }}>
            {mounted ? (
              <ResponsiveContainer>
                <BarChart
                  data={CORE_EVENT_TYPES.map((type) => ({ name: EVENT_LABELS[type], count: aggregated[type]?.count ?? 0 }))}
                  margin={{ top: 8, right: 16, left: 0, bottom: 8 }}
                >
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis dataKey="name" />
                  <YAxis allowDecimals={false} />
                  <Tooltip />
                  <Bar dataKey="count" fill="#5b8def" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            ) : null}
          </div>
        </Card>

        {/* Trend */}
        <Card>
          <Text variant="headingMd" as="h2">近 {data.days} 天趋势</Text>
          <div style={{ width: "100%", height: 320 }}>
            {mounted ? (
              <ResponsiveContainer>
                <LineChart data={trend} margin={{ top: 8, right: 16, left: 0, bottom: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis dataKey="label" />
                  <YAxis allowDecimals={false} />
                  <Tooltip />
                  <Legend />
                  {CORE_EVENT_TYPES.map((type, i) => (
                    <Line key={type} type="monotone" dataKey={type} name={EVENT_LABELS[type]} stroke={CHART_COLORS[i % CHART_COLORS.length]} dot={false} strokeWidth={2} />
                  ))}
                </LineChart>
              </ResponsiveContainer>
            ) : null}
          </div>
        </Card>
      </BlockStack>
    </Page>
  );
}

const CHART_COLORS = ["#5b8def", "#7b1fa2", "#2e7d32", "#00838f", "#1b5e20"];

function MetricCard(props: { label: string; count: number; sumValue?: number }) {
  return (
    <Box
      padding="300"
      background="bg-surface-secondary"
      borderRadius="200"
      width="100%"
    >
      <BlockStack gap="100" inlineAlign="center">
        <Text variant="heading2xl" as="p">{props.count.toLocaleString()}</Text>
        <Text variant="bodyMd" tone="subdued" as="p">{props.label}</Text>
        {props.sumValue !== undefined && props.sumValue > 0 && (
          <Text variant="bodyMd" tone="success" as="p" fontWeight="bold">${props.sumValue.toFixed(2)}</Text>
        )}
      </BlockStack>
    </Box>
  );
}

function aggregate(
  dashboard: LoaderData["metricsDashboard"],
  live: LiveDelta[],
): Record<string, { count: number; sumValue: number }> {
  const acc: Record<string, { count: number; sumValue: number }> = {};
  if (dashboard?.totals) {
    for (const [eventType, v] of Object.entries(dashboard.totals)) {
      acc[eventType] = { count: v.count, sumValue: v.sum_value };
    }
  }
  for (const d of live) {
    if (!acc[d.eventType]) acc[d.eventType] = { count: 0, sumValue: 0 };
    acc[d.eventType].count += d.count;
    acc[d.eventType].sumValue += d.value;
  }
  return acc;
}

function trendFromDashboard(
  dashboard: LoaderData["metricsDashboard"],
): Array<Record<string, number | string>> {
  if (!dashboard?.trend) return [];
  return dashboard.trend.map((b) => ({
    label: b.label,
    ...Object.fromEntries(CORE_EVENT_TYPES.map((e) => [e, b.counts[e] ?? 0])),
  }));
}
