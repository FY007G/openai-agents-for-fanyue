import { useEffect, useState } from "react";
import type { LoaderFunctionArgs, MetaFunction } from "react-router";
import { useLoaderData, useSearchParams } from "react-router";
import {
  Page,
  Card,
  Text,
  Grid,
  Box,
  BlockStack,
  InlineStack,
  Select,
  DataTable,
} from "@shopify/polaris";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  Legend,
} from "recharts";
import { authenticate } from "../shopify.server";
import { GATEWAY_URL } from "../utils/gateway.server";

export const meta: MetaFunction = () => [{ title: "AI 客服价值" }];

const TOOL_LABELS: Record<string, string> = {
  order_query: "订单查询",
  shipping_query: "物流查询",
  return_query: "退换货",
  policy_query: "政策咨询",
  product_search: "商品搜索",
  knowledge_search: "知识搜索",
  discount_query: "优惠查询",
  best_seller: "热销推荐",
  add_to_cart: "加入购物车",
  checkout: "结账",
  transfer_to_human: "转人工",
};

export async function loader({ request }: LoaderFunctionArgs) {
  const { shop, sessionToken, authenticated } = await authenticate.admin(request);
  if (!authenticated || !shop) {
    return Response.json({ shop: null, serviceValue: null, chatSessions: [] });
  }

  const url = new URL(request.url);
  const days = parseInt(url.searchParams.get("days") || "7", 10);

  const authHeaders: Record<string, string> = sessionToken
    ? { Authorization: `Bearer ${sessionToken}` }
    : {};

  // Fetch service value
  let serviceValue = null;
  if (GATEWAY_URL) {
    try {
      const resp = await fetch(`${GATEWAY_URL}/api/dashboard/service-value?shop=${encodeURIComponent(shop)}&days=${days}`, { headers: authHeaders });
      if (resp.ok) serviceValue = await resp.json();
    } catch (e) { console.error("[ServiceValue] service-value fetch failed:", e); }
  }

  // Fetch chat sessions
  let chatSessions: Array<{ session_id: string; last_message_at: string; message_count: number }> = [];
  if (GATEWAY_URL) {
    try {
      const resp = await fetch(`${GATEWAY_URL}/api/chat/sessions?shop_name=${encodeURIComponent(shop)}&limit=20`, { headers: authHeaders });
      if (resp.ok) {
        const data = await resp.json();
        chatSessions = data.sessions || [];
      }
    } catch (e) { console.error("[ServiceValue] chat sessions fetch failed:", e); }
  }

  return Response.json({ shop, days, serviceValue, chatSessions });
}

interface LoaderData {
  shop: string;
  days: number;
  serviceValue: {
    summary: {
      total_sessions: number;
      total_messages: number;
      ai_messages: number;
      user_messages: number;
      handoffs: number;
      tool_calls: number;
      self_service_rate: number;
    };
    tool_breakdown: Array<{ tool_name: string; count: number }>;
    daily_breakdown: Array<{ date: string; sessions: number; messages: number; handoffs: number }>;
  } | null;
  chatSessions: Array<{ session_id: string; last_message_at: string; message_count: number }>;
}

export default function ServiceValuePage() {
  const data = useLoaderData() as LoaderData;
  const [, setSearchParams] = useSearchParams();
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);

  const days = data.days;
  const summary = data.serviceValue?.summary;

  return (
    <Page title="AI 客服价值">
      <BlockStack gap="400">
        {/* Controls */}
        <InlineStack gap="200" align="start" blockAlign="center">
          <Select
            labelInline
            label="时间范围"
            options={[
              { label: "近 1 天", value: "1" },
              { label: "近 7 天", value: "7" },
              { label: "近 30 天", value: "30" },
            ]}
            value={String(days)}
            onChange={(v) => setSearchParams((prev) => { prev.set("days", v); return prev; })}
          />
        </InlineStack>

        {/* Summary Cards */}
        {summary && (
          <Card>
            <Text variant="headingMd" as="h2">客服价值摘要</Text>
            <Grid columns={{ xs: 2, sm: 2, md: 4, lg: 4 }}>
              <Grid.Cell columnSpan={{ xs: 1, sm: 1, md: 1, lg: 1 }}>
                <MetricCard label="AI 会话数" count={summary.total_sessions} />
              </Grid.Cell>
              <Grid.Cell columnSpan={{ xs: 1, sm: 1, md: 1, lg: 1 }}>
                <MetricCard label="AI 消息数" count={summary.ai_messages} />
              </Grid.Cell>
              <Grid.Cell columnSpan={{ xs: 1, sm: 1, md: 1, lg: 1 }}>
                <MetricCard label="人工转接" count={summary.handoffs} />
              </Grid.Cell>
              <Grid.Cell columnSpan={{ xs: 1, sm: 1, md: 1, lg: 1 }}>
                <MetricCard label="自助解决率" count={0} displayValue={`${summary.self_service_rate}%`} />
              </Grid.Cell>
            </Grid>
          </Card>
        )}

        {/* Tool Usage Breakdown */}
        {data.serviceValue?.tool_breakdown && data.serviceValue.tool_breakdown.length > 0 && (
          <Card>
            <Text variant="headingMd" as="h2">工具调用分布</Text>
            <div style={{ width: "100%", height: 300 }}>
              {mounted ? (
                <ResponsiveContainer>
                  <BarChart
                    data={data.serviceValue.tool_breakdown.map((t) => ({
                      name: TOOL_LABELS[t.tool_name] || t.tool_name,
                      count: t.count,
                    }))}
                    layout="vertical"
                    margin={{ top: 8, right: 16, left: 80, bottom: 8 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" />
                    <XAxis type="number" allowDecimals={false} />
                    <YAxis type="category" dataKey="name" width={80} />
                    <Tooltip />
                    <Bar dataKey="count" name="调用次数" fill="#2e7d32" radius={[0, 4, 4, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              ) : null}
            </div>
          </Card>
        )}

        {/* Daily Trend */}
        {data.serviceValue?.daily_breakdown && data.serviceValue.daily_breakdown.length > 0 && (
          <Card>
            <Text variant="headingMd" as="h2">会话量趋势</Text>
            <div style={{ width: "100%", height: 300 }}>
              {mounted ? (
                <ResponsiveContainer>
                  <LineChart data={data.serviceValue.daily_breakdown} margin={{ top: 8, right: 16, left: 0, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" />
                    <XAxis dataKey="date" />
                    <YAxis allowDecimals={false} />
                    <Tooltip />
                    <Legend />
                    <Line type="monotone" dataKey="sessions" name="会话数" stroke="#5b8def" strokeWidth={2} dot={false} />
                    <Line type="monotone" dataKey="messages" name="消息数" stroke="#7b1fa2" strokeWidth={2} dot={false} />
                    <Line type="monotone" dataKey="handoffs" name="转接数" stroke="#d32f2f" strokeWidth={2} dot={false} />
                  </LineChart>
                </ResponsiveContainer>
              ) : null}
            </div>
          </Card>
        )}

        {/* Recent Chat Sessions */}
        <Card>
          <Text variant="headingMd" as="h2">近期会话</Text>
          {data.chatSessions.length > 0 ? (
            <DataTable
              columnContentTypes={["text", "text", "numeric"]}
              headings={["会话 ID", "最后消息时间", "消息数"]}
              rows={data.chatSessions.map((s) => [
                s.session_id.substring(0, 8) + "...",
                new Date(s.last_message_at).toLocaleString(),
                s.message_count,
              ])}
            />
          ) : (
            <Text variant="bodyMd" tone="subdued" as="p">暂无会话记录</Text>
          )}
        </Card>
      </BlockStack>
    </Page>
  );
}

function MetricCard(props: { label: string; count: number; displayValue?: string }) {
  return (
    <Box
      padding="300"
      background="bg-surface-secondary"
      borderRadius="200"
      width="100%"
    >
      <BlockStack gap="100" inlineAlign="center">
        <Text variant="heading2xl" as="p">{props.displayValue || props.count.toLocaleString()}</Text>
        <Text variant="bodyMd" tone="subdued" as="p">{props.label}</Text>
      </BlockStack>
    </Box>
  );
}
