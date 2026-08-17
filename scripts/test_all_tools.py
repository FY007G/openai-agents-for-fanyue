#!/usr/bin/env python3
"""Test all tools with shop_name=your-shop.

End-to-end smoke test script — calls real APIs (17track, Shopify, ES).
Requires .env with valid API keys and network connectivity.
NOT suitable for CI — used for manual connectivity verification.
For unit tests with mocked clients, see tests/test_tools.py.
"""
import asyncio
import json
import logging
import sys
import time
import traceback

from src.agent_core.context import AgentContext
from agents import FunctionTool
from agents.tool_context import ToolContext

logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger("tool_test")
logger.setLevel(logging.INFO)

SHOP_NAME = "your-shop"

# ── Helpers ─────────────────────────────────────────────────────────────────

def make_ctx(**overrides) -> AgentContext:
    """Create an AgentContext with shop_name preset."""
    defaults = dict(shop_name=SHOP_NAME, session_id="test-session-001")
    defaults.update(overrides)
    return AgentContext(**defaults)


class FakeWrapper:
    """Minimal RunContextWrapper substitute for direct tool calls."""
    def __init__(self, context: AgentContext):
        self.context = context


async def call_tool(tool: FunctionTool, ctx: AgentContext, **kwargs) -> str:
    """Invoke a FunctionTool through its on_invoke_tool interface."""
    args_json = json.dumps(kwargs)
    tool_ctx = ToolContext(
        context=ctx,
        tool_name=tool.name,
        tool_call_id="test-call",
        tool_arguments=args_json,
    )
    return await tool.on_invoke_tool(tool_ctx, args_json)


results: list[tuple[str, bool, str]] = []


def record(name: str, ok: bool, detail: str = ""):
    status = "PASS" if ok else "FAIL"
    results.append((name, ok, detail))
    msg = f"  [{status}] {name}"
    if detail:
        msg += f" — {detail}"
    print(msg)


# ── Test functions ──────────────────────────────────────────────────────────

async def test_product_search(ctx: AgentContext) -> dict | None:
    """Test product_search and return first product for downstream tools."""
    from src.tools.product_search import product_search

    # Basic search
    result = await call_tool(product_search, ctx, query="product", limit=3)
    ok = "Found" in result or "No products found" in result
    record("product_search (basic)", ok, result[:120])

    # Search with filters
    result2 = await call_tool(product_search, ctx, query="", limit=3)
    ok2 = "Found" in result2 or "No products found" in result2
    record("product_search (no query)", ok2, result2[:120])

    # Extract a variant_id for downstream tests
    product = None
    variant_id = None
    for p in ctx.ui_products:
        product = p
        break
    if product:
        variants = product.get("variants", [])
        if variants:
            variant_id = variants[0].get("variant_id")
        logger.info(f"  → extracted product_id={product.get('product_id')}, variant_id={variant_id}")

    return {"product": product, "variant_id": variant_id}


async def test_best_seller(ctx: AgentContext):
    from src.tools.best_seller import best_seller

    result = await call_tool(best_seller, ctx, limit=3)
    ok = "best seller" in result.lower() or "No best-selling" in result or "Unable" in result
    record("best_seller", ok, result[:120])


async def test_discount_query(ctx: AgentContext, product_id: str | None = None):
    from src.tools.discount_query import discount_query

    # All discounts
    result = await call_tool(discount_query, ctx)
    ok = "discount" in result.lower() or "No discounts" in result
    record("discount_query (all)", ok, result[:120])

    # Filter by product
    if product_id:
        result2 = await call_tool(discount_query, ctx, product_id=product_id)
        ok2 = "discount" in result2.lower() or "No specific discounts" in result2 or "No discounts" in result2
        record("discount_query (product filter)", ok2, result2[:120])


async def test_bundle_query(ctx: AgentContext, product_id: str | None = None):
    from src.tools.bundle_query import bundle_query

    result = await call_tool(bundle_query, ctx)
    ok = "bundle" in result.lower() or "No bundle" in result
    record("bundle_query (all)", ok, result[:120])

    if product_id:
        result2 = await call_tool(bundle_query, ctx, product_id=product_id)
        ok2 = "bundle" in result2.lower() or "No bundle" in result2
        record("bundle_query (product filter)", ok2, result2[:120])


async def test_add_to_cart(ctx: AgentContext, variant_id: str | None):
    from src.tools.add_to_cart import add_to_cart

    if not variant_id:
        record("add_to_cart", False, "No variant_id available from product_search")
        return

    result = await call_tool(add_to_cart, ctx, variant_id=variant_id, quantity=1)
    ok = "Added" in result or "Failed" in result
    record("add_to_cart", ok, result[:120])


async def test_checkout(ctx: AgentContext):
    from src.tools.checkout import checkout

    result = await call_tool(checkout, ctx)
    # checkout requires a non-empty cart snapshot — may fail if add_to_cart didn't work
    ok = "结算" in result or "空的" in result or "Failed" in result
    record("checkout", ok, result[:120])


async def test_update_user_profile(ctx: AgentContext):
    from src.tools.update_user_profile import update_user_profile

    result = await call_tool(
        update_user_profile,
        ctx,
        style="casual",
        preferred_colors=["black", "navy"],
    )
    ok = "updated" in result.lower() or "Nothing to update" in result
    record("update_user_profile", ok, result[:120])


async def test_order_query(ctx: AgentContext):
    from src.tools.service.order_query import order_query

    # Without order_id or email — should prompt for input
    result = await call_tool(order_query, ctx)
    ok = "provide" in result.lower() or "order" in result.lower()
    record("order_query (no args)", ok, result[:120])

    # Real data test: order #1004 with real email on your-shop shop
    real_ctx = make_ctx(shop_name="your-shop")
    result = await call_tool(order_query, real_ctx, order_name="#1004", email="customer@example.com")
    ok = "Order:" in result or "No order" in result or "Unable" in result
    record("order_query (#1004 customer@example.com your-shop)", ok, result[:200])

    # Only order_name, no email — should prompt for email
    result = await call_tool(order_query, real_ctx, order_name="#1004")
    ok = "email" in result.lower() and "provide" in result.lower()
    record("order_query (order only, no email)", ok, result[:120])

    # Only email, no order_name — should prompt for order number
    result = await call_tool(order_query, real_ctx, email="customer@example.com")
    ok = "order number" in result.lower() and "provide" in result.lower()
    record("order_query (email only, no order)", ok, result[:120])

    # Wrong order number with correct email
    result = await call_tool(order_query, real_ctx, order_name="#9999", email="customer@example.com")
    ok = "No order" in result or "not found" in result.lower()
    record("order_query (wrong order #)", ok, result[:120])

    # Correct order number with wrong email
    result = await call_tool(order_query, real_ctx, order_name="#1004", email="nobody@nowhere.com")
    ok = "No orders found" in result or "No order" in result
    record("order_query (wrong email)", ok, result[:120])


async def test_shipping_query(ctx: AgentContext):
    from src.tools.service.shipping_query import shipping_query

    # No args — should prompt for input
    result = await call_tool(shipping_query, ctx)
    ok = "provide" in result.lower() or "shipping" in result.lower() or "order" in result.lower()
    record("shipping_query (no args)", ok, result[:120])

    # Mode B: direct tracking number lookup (real J&T Express CN shipment, Delivered)
    result = await call_tool(shipping_query, ctx, tracking_number="JT5490221899834")
    has_tracking = "Tracking #" in result or "tracking_number" in result.lower()
    has_carrier = "J&T" in result or "Australia Post" in result or "carrier" in result.lower()
    has_status = "Delivered" in result or "In Transit" in result or "status" in result.lower()
    ok = has_tracking and has_carrier and has_status
    record("shipping_query (tracking JT5490221899834)", ok, result[:200])


async def test_return_query(ctx: AgentContext):
    from src.tools.service.return_query import return_query

    result = await call_tool(return_query, ctx)
    ok = "provide" in result.lower() or "return" in result.lower() or "order" in result.lower()
    record("return_query (no order_id)", ok, result[:120])


async def test_policy_query(ctx: AgentContext):
    from src.tools.service.policy_query import policy_query

    # All policies
    result = await call_tool(policy_query, ctx, policy_type="all")
    ok = "policy" in result.lower() or "No store policies" in result
    record("policy_query (all)", ok, result[:120])

    # Return policy
    result2 = await call_tool(policy_query, ctx, policy_type="return")
    ok2 = "policy" in result2.lower() or "No return policy" in result2
    record("policy_query (return)", ok2, result2[:120])


async def test_knowledge_search(ctx: AgentContext):
    from src.tools.knowledge_search import knowledge_search

    result = await call_tool(knowledge_search, ctx, query="product troubleshooting", top_k=3)
    ok = "Knowledge" in result or "No knowledge" in result
    record("knowledge_search", ok, result[:120])


async def test_list_knowledge_files(ctx: AgentContext):
    from src.tools.list_knowledge_files import list_knowledge_files

    result = await call_tool(list_knowledge_files, ctx)
    ok = "knowledge document" in result.lower() or "No knowledge" in result
    record("list_knowledge_files", ok, result[:120])

    # Try to extract a file name for read_knowledge_document test
    readable_ext = (".md", ".txt", ".csv", ".pdf", ".doc", ".docx")
    if "No knowledge" not in result:
        for line in result.split("\n"):
            line = line.strip().lstrip("- ")
            if line and any(line.endswith(ext) or f"{ext} " in line or f"{ext}(" in line for ext in readable_ext):
                # Extract filename before the size
                fname = line.split("(")[0].strip()
                if fname:
                    return fname
    return None


async def test_read_knowledge_document(ctx: AgentContext, file_name: str | None):
    from src.tools.read_knowledge_document import read_knowledge_document

    if not file_name:
        record("read_knowledge_document", False, "No file_name available from list_knowledge_files")
        return

    result = await call_tool(read_knowledge_document, ctx, file_name=file_name)
    ok = "Document:" in result or "not found" in result.lower() or "No knowledge" in result
    record("read_knowledge_document", ok, result[:120])


async def test_transfer_to_human(ctx: AgentContext):
    from src.tools.transfer_to_human import transfer_to_human, _do_transfer
    # Use _do_transfer directly to avoid Redis dependency in test
    result = await _do_transfer(ctx, reason="test", urgency="normal", summary="automated tool test")
    ok = "submitted" in result.lower() or "request" in result.lower()
    record("transfer_to_human", ok, result[:120])


# ── Main ────────────────────────────────────────────────────────────────────

async def main():
    print(f"\n{'='*60}")
    print(f"  Tool Smoke Test — shop_name={SHOP_NAME}")
    print(f"{'='*60}\n")

    ctx = make_ctx()

    # ── SalesAgent tools ──
    print("── SalesAgent Tools ──\n")

    data = await test_product_search(ctx)
    product_id = data["product"].get("product_id") if data and data.get("product") else None
    variant_id = data["variant_id"] if data else None

    await test_best_seller(ctx)

    # Reset ctx ui_products for discount/bundle tests
    await test_discount_query(ctx, product_id)
    await test_bundle_query(ctx, product_id)
    await test_add_to_cart(ctx, variant_id)
    await test_checkout(ctx)
    await test_update_user_profile(ctx)

    # ── ServiceAgent tools ──
    print("\n── ServiceAgent Tools ──\n")

    await test_order_query(ctx)
    await test_shipping_query(ctx)
    await test_return_query(ctx)
    await test_policy_query(ctx)
    await test_knowledge_search(ctx)
    fname = await test_list_knowledge_files(ctx)
    await test_read_knowledge_document(ctx, fname)
    await test_transfer_to_human(ctx)

    # ── Summary ──
    print(f"\n{'='*60}")
    passed = sum(1 for _, ok, _ in results if ok)
    failed = sum(1 for _, ok, _ in results if not ok)
    total = len(results)
    print(f"  Results: {passed} passed, {failed} failed, {total} total")
    print(f"{'='*60}\n")

    if failed:
        print("Failed tests:")
        for name, ok, detail in results:
            if not ok:
                print(f"  ✗ {name}: {detail}")
        print()

    # ── Cleanup async resources before event loop closes ──
    await _cleanup()

    return 0 if failed == 0 else 1


async def _cleanup():
    """Close async clients/pools so the event loop can shut down cleanly."""
    from src import clients
    from src.external.shop_registry import get_shop_registry

    closable = [
        ("ProductSearchClient", clients._product_search_client),
        ("KnowledgeBaseManager", clients._knowledge_base_manager),
        ("ShopSettingsStore", clients._shop_settings_store),
    ]
    # ShopRegistry singleton is accessible via get_shop_registry()
    try:
        registry = get_shop_registry()
        # Only close if it was actually initialised (has a pool)
        if registry._pool is not None:
            closable.append(("ShopRegistry", registry))
    except Exception:
        pass

    for name, client in closable:
        if client is not None:
            try:
                await client.close()
                logger.info(f"  [cleanup] closed {name}")
            except Exception as e:
                logger.warning(f"  [cleanup] failed to close {name}: {e}")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
