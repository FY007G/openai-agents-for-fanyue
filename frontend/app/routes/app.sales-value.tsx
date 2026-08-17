import { useEffect, useState } from "react";
import type { LoaderFunctionArgs, MetaFunction } from "react-router";
import { useLoaderData, useSearchParams } from "react-router";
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
  DataTable,
  Pagination,
} from "@shopify/polaris";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { authenticate } from "../shopify.server";
import { GATEWAY_URL } from "../utils/gateway.server";

export const meta: MetaFunction = () => [{ title: "AI 销售价值" }];

const ACTION_TYPE_LABELS: Record<string, string> = {
  email: "邮件",
  site_message: "站内消息",
};
const STATUS_LABELS: Record<string, { label: string; tone: "success" | "attention" | "warning" | "critical" | undefined }> = {
  pending_approval: { label: "待审批", tone: "attention" },
  approved: { label: "已审批", tone: undefined },
  sent: { label: "已发送", tone: "success" },
  rejected: { label: "已拒绝", tone: "critical" },
};
const RISK_LABELS: Record<string, { label: string; tone: "warning" | undefined }> = {
  low: { label: "低风险", tone: undefined },
  high: { label: "高风险", tone: "warning" },
};

export async function loader({ request }: LoaderFunctionArgs) {
  const { shop, sessionToken, authenticated } = await authenticate.admin(request);
  if (!authenticated || !shop) {
    return Response.json({ shop: null, salesValue: null, outreachActions: null, productCardsStats: null, pendingActions: [] });
  }

  const url = new URL(request.url);
  const days = parseInt(url.searchParams.get("days") || "7", 10);
  const actionType = url.searchParams.get("action_type") || "";
  const actionStatus = url.searchParams.get("status") || "";
  const page = parseInt(url.searchParams.get("page") || "1", 10);

  const authHeaders: Record<string, string> = sessionToken
    ? { Authorization: `Bearer ${sessionToken}` }
    : {};

  // Fetch sales value summary
  let salesValue = null;
  if (GATEWAY_URL) {
    try {
      const resp = await fetch(`${GATEWAY_URL}/api/dashboard/sales-value?shop=${encodeURIComponent(shop)}&days=${days}`, { headers: authHeaders });
      if (resp.ok) salesValue = await resp.json();
    } catch (e) { console.error("[SalesValue] sales-value fetch failed:", e); }
  }

  // Fetch outreach actions
  let outreachActions = null;
  if (GATEWAY_URL) {
    const params = new URLSearchParams({ shop, days: String(days), page: String(page), page_size: "10" });
    if (actionType) params.set("action_type", actionType);
    if (actionStatus) params.set("status", actionStatus);
    try {
      const resp = await fetch(`${GATEWAY_URL}/api/dashboard/outreach-actions?${params}`, { headers: authHeaders });
      if (resp.ok) outreachActions = await resp.json();
    } catch (e) { console.error("[SalesValue] outreach-actions fetch failed:", e); }
  }

  // Fetch product cards stats
  let productCardsStats = null;
  if (GATEWAY_URL) {
    try {
      const resp = await fetch(`${GATEWAY_URL}/api/dashboard/product-cards-stats?shop=${encodeURIComponent(shop)}&days=${days}`, { headers: authHeaders });
      if (resp.ok) productCardsStats = await resp.json();
    } catch (e) { console.error("[SalesValue] product-cards-stats fetch failed:", e); }
  }

  // Fetch pending actions
  let pendingActions: Array<Record<string, unknown>> = [];
  if (GATEWAY_URL) {
    try {
      const resp = await fetch(`${GATEWAY_URL}/api/events/actions/pending?shop_name=${encodeURIComponent(shop)}`, { headers: authHeaders });
      if (resp.ok) {
        const data = await resp.json();
        pendingActions = data.actions || [];
      }
    } catch (e) { console.error("[SalesValue] pending actions fetch failed:", e); }
  }

  return Response.json({ shop, days, salesValue, outreachActions, productCardsStats, pendingActions });
}

interface LoaderData {
  shop: string;
  days: number;
  salesValue: {
    summary: {
      total_actions: number;
      emails_sent: number;
      site_messages_sent: number;
      pending_approval: number;
      rejected: number;
      attributed_revenue: number;
      conversion_rate: number;
    };
    daily_breakdown: Array<{ date: string; emails: number; site_messages: number; sent: number; converted: number }>;
  } | null;
  outreachActions: {
    actions: Array<{
      action_id: string;
      action_type: string;
      action_content: Record<string, unknown>;
      risk_level: string;
      status: string;
      customer_email: string | null;
      trigger_event_types: string[];
      created_at: string;
      approved_at: string | null;
      sent_at: string | null;
    }>;
    total: number;
    page: number;
    page_size: number;
  } | null;
  productCardsStats: {
    total_cards_shown: number;
    top_products: Array<{ product_title: string; product_id: string | null; count: number }>;
  } | null;
  pendingActions: Array<Record<string, unknown>>;
}

export default function SalesValuePage() {
  const data = useLoaderData() as LoaderData;
  const [searchParams, setSearchParams] = useSearchParams();
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);

  const days = data.days;
  const page = data.outreachActions?.page || 1;
  const totalPages = Math.ceil((data.outreachActions?.total || 0) / 10);

  const updateParam = (key: string, value: string) => {
    setSearchParams((prev) => {
      if (value) prev.set(key, value);
      else prev.delete(key);
      prev.delete("page"); // reset page on filter change
      return prev;
    });
  };

  const summary = data.salesValue?.summary;

  return (
    <Page title="AI 销售价值">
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
            onChange={(v) => { setSearchParams((prev) => { prev.set("days", v); prev.delete("page"); return prev; }); }}
          />
        </InlineStack>

        {/* Summary Cards */}
        {summary && (
          <Card>
            <Text variant="headingMd" as="h2">销售价值摘要</Text>
            <Grid columns={{ xs: 2, sm: 2, md: 4, lg: 4 }}>
              <Grid.Cell columnSpan={{ xs: 1, sm: 1, md: 1, lg: 1 }}>
                <MetricCard label="主动触达" count={summary.total_actions} />
              </Grid.Cell>
              <Grid.Cell columnSpan={{ xs: 1, sm: 1, md: 1, lg: 1 }}>
                <MetricCard label="邮件发出" count={summary.emails_sent} />
              </Grid.Cell>
              <Grid.Cell columnSpan={{ xs: 1, sm: 1, md: 1, lg: 1 }}>
                <MetricCard label="站内消息" count={summary.site_messages_sent} />
              </Grid.Cell>
              <Grid.Cell columnSpan={{ xs: 1, sm: 1, md: 1, lg: 1 }}>
                <MetricCard label="挽回金额" count={0} sumValue={summary.attributed_revenue} />
              </Grid.Cell>
            </Grid>
          </Card>
        )}

        {/* Daily Breakdown Chart */}
        {data.salesValue?.daily_breakdown && data.salesValue.daily_breakdown.length > 0 && (
          <Card>
            <Text variant="headingMd" as="h2">每日触达趋势</Text>
            <div style={{ width: "100%", height: 280 }}>
              {mounted ? (
                <ResponsiveContainer>
                  <BarChart data={data.salesValue.daily_breakdown} margin={{ top: 8, right: 16, left: 0, bottom: 8 }}>
                    <CartesianGrid strokeDasharray="3 3" />
                    <XAxis dataKey="date" />
                    <YAxis allowDecimals={false} />
                    <Tooltip />
                    <Bar dataKey="emails" name="邮件" fill="#5b8def" radius={[4, 4, 0, 0]} />
                    <Bar dataKey="site_messages" name="站内消息" fill="#7b1fa2" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              ) : null}
            </div>
          </Card>
        )}

        {/* Outreach Actions Table */}
        <Card>
          <Text variant="headingMd" as="h2">触达行动</Text>
          <div style={{ marginBottom: 12 }}>
          <InlineStack gap="200" blockAlign="center">
            <Select
              labelInline
              label="类型"
              options={[
                { label: "全部", value: "" },
                { label: "邮件", value: "email" },
                { label: "站内消息", value: "site_message" },
              ]}
              value={searchParams.get("action_type") || ""}
              onChange={(v) => updateParam("action_type", v)}
            />
            <Select
              labelInline
              label="状态"
              options={[
                { label: "全部", value: "" },
                { label: "待审批", value: "pending_approval" },
                { label: "已发送", value: "sent" },
                { label: "已拒绝", value: "rejected" },
              ]}
              value={searchParams.get("status") || ""}
              onChange={(v) => updateParam("status", v)}
            />
          </InlineStack>
          </div>
          {data.outreachActions && data.outreachActions.actions.length > 0 ? (
            <>
              <DataTable
                columnContentTypes={["text", "text", "text", "text", "text", "text"]}
                headings={["时间", "客户", "类型", "风险", "状态", "触发事件"]}
                rows={data.outreachActions.actions.map((a) => [
                  new Date(a.created_at).toLocaleDateString(),
                  a.customer_email || "-",
                  ACTION_TYPE_LABELS[a.action_type] || a.action_type,
                  RISK_LABELS[a.risk_level]?.label || a.risk_level,
                  STATUS_LABELS[a.status]?.label || a.status,
                  a.trigger_event_types.join(", ") || "-",
                ])}
              />
              {totalPages > 1 && (
                <div style={{ marginTop: 12 }}>
                  <Pagination
                    hasPrevious={page > 1}
                    hasNext={page < totalPages}
                    onPrevious={() => setSearchParams((prev) => { prev.set("page", String(page - 1)); return prev; })}
                    onNext={() => setSearchParams((prev) => { prev.set("page", String(page + 1)); return prev; })}
                  />
                </div>
              )}
            </>
          ) : (
            <Text variant="bodyMd" tone="subdued" as="p">暂无触达行动</Text>
          )}
        </Card>

        {/* Product Cards Stats */}
        {data.productCardsStats && (
          <Card>
            <Text variant="headingMd" as="h2">商品卡展示统计</Text>
            <div style={{ marginBottom: 12 }}>
            <InlineStack gap="200" blockAlign="center">
              <MetricCard label="商品卡展示次数" count={data.productCardsStats.total_cards_shown} />
            </InlineStack>
            </div>
            {data.productCardsStats.top_products.length > 0 ? (
              <DataTable
                columnContentTypes={["text", "numeric"]}
                headings={["商品名称", "展示次数"]}
                rows={data.productCardsStats.top_products.map((p) => [p.product_title, p.count])}
              />
            ) : (
              <Text variant="bodyMd" tone="subdued" as="p">暂无商品卡展示数据</Text>
            )}
          </Card>
        )}

        {/* Pending Approval Queue */}
        {data.pendingActions.length > 0 && (
          <Card>
            <Text variant="headingMd" as="h2">待审批队列</Text>
            <BlockStack gap="200">
              {data.pendingActions.map((action, i) => (
                <Card key={i} padding="300">
                  <InlineStack gap="200" blockAlign="center">
                    <Badge tone="attention">待审批</Badge>
                    <Text variant="bodyMd" as="span">{(action as Record<string, unknown>).action_type as string}</Text>
                    <Text variant="bodySm" tone="subdued" as="span">{(action as Record<string, unknown>).customer_email as string || "-"}</Text>
                  </InlineStack>
                </Card>
              ))}
            </BlockStack>
          </Card>
        )}
      </BlockStack>
    </Page>
  );
}

function MetricCard(props: { label: string; count: number; sumValue?: number }) {
  return (
    <Box
      padding="300"
      background="bg-surface-secondary"
      borderRadius="200"
      width="100%"
    >
      <BlockStack gap="100" inlineAlign="center">
        <Text variant="heading2xl" as="p">
          {props.sumValue !== undefined ? `$${props.sumValue.toFixed(2)}` : props.count.toLocaleString()}
        </Text>
        <Text variant="bodyMd" tone="subdued" as="p">{props.label}</Text>
      </BlockStack>
    </Box>
  );
}
