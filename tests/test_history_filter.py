"""Tests for _make_history_filter — the session_input_callback that strips
foreign (cross-agent) tool calls from conversation history."""

import pytest

# ── Fixtures: agent tool name sets ───────────────────────────────────────

SALES_TOOLS = {
    "product_search", "add_to_cart", "checkout", "best_seller",
    "discount_query",
    "transfer_to_human",
    "query_service_info", "transfer_to_service_agent",
}

SERVICE_TOOLS = {
    "order_query", "shipping_query", "return_query", "policy_query",
    "knowledge_search",
    "transfer_to_human", "query_shopping_options",
    "transfer_to_sales_agent",
}

AGENT_TOOL_NAMES = {
    "SalesAgent": SALES_TOOLS,
    "ServiceAgent": SERVICE_TOOLS,
}


def _make_history_filter(agent_name: str):
    """Mirror of src.api.app._make_history_filter for isolated testing."""
    allowed = AGENT_TOOL_NAMES.get(agent_name, set())

    def _filter(history, new_items):
        for i, item in enumerate(history):
            if item.get("role") == "user":
                history = history[i:]
                break
        else:
            history = []

        combined = history + new_items

        foreign_call_ids = set()
        for item in combined:
            if item.get("type") == "function_call":
                tool_name = item.get("name", "")
                call_id = item.get("call_id", "")
                if tool_name not in allowed:
                    foreign_call_ids.add(call_id)

        filtered = []
        for item in combined:
            if item.get("type") == "function_call" and item.get("call_id") in foreign_call_ids:
                continue
            if item.get("type") == "function_call_output" and item.get("call_id") in foreign_call_ids:
                continue
            filtered.append(item)

        def _flatten_assistant_content(content):
            if content is None:
                return ""
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                parts = []
                for c in content:
                    if isinstance(c, dict) and c.get("type") == "output_text":
                        parts.append(c.get("text", "") or "")
                    elif isinstance(c, str):
                        parts.append(c)
                return "\n".join(p for p in parts if p)
            return str(content)

        merged = []
        for item in filtered:
            if item.get("role") == "assistant":
                flat_text = _flatten_assistant_content(item.get("content"))
                if (
                    merged
                    and merged[-1].get("role") == "assistant"
                ):
                    prev_text = merged[-1].get("content", "")
                    new_content = f"{prev_text}\n{flat_text}" if flat_text else prev_text
                    merged[-1] = {"role": "assistant", "content": new_content}
                else:
                    merged.append({"role": "assistant", "content": flat_text})
            else:
                merged.append(item)

        return merged

    return _filter


# ── Test: orphan trim (original behavior preserved) ──────────────────────


class TestOrphanTrim:
    def test_trims_leading_non_user_items(self):
        f = _make_history_filter("ServiceAgent")
        history = [
            {"type": "function_call_output", "call_id": "x", "output": "orphan"},
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
        ]
        result = f(history, [{"role": "user", "content": "bye"}])
        # Leading non-user item is dropped
        assert result[0] == {"role": "user", "content": "hello"}

    def test_no_history_returns_new_items_only(self):
        f = _make_history_filter("ServiceAgent")
        result = f([], [{"role": "user", "content": "hi"}])
        assert result == [{"role": "user", "content": "hi"}]

    def test_all_user_history_preserved(self):
        f = _make_history_filter("ServiceAgent")
        history = [{"role": "user", "content": "a"}, {"role": "user", "content": "b"}]
        result = f(history, [{"role": "user", "content": "c"}])
        assert len(result) == 3


# ── Test: foreign tool call removal ──────────────────────────────────────


class TestForeignToolCallRemoval:
    def test_service_agent_removes_product_search(self):
        """ServiceAgent should not see product_search function_call in history."""
        f = _make_history_filter("ServiceAgent")
        history = [
            {"role": "user", "content": "dog clothes?"},
            {"type": "function_call", "name": "product_search", "call_id": "c1",
             "arguments": '{"query": "dog clothes", "limit": 10}'},
            {"type": "function_call_output", "call_id": "c1",
             "output": "found 3 products"},
            {"role": "assistant", "content": "Found 3 items!"},
        ]
        result = f(history, [{"role": "user", "content": "price range?"}])

        # No function_call with name=product_search should remain
        fc_items = [i for i in result if i.get("type") == "function_call" and i.get("name") == "product_search"]
        assert len(fc_items) == 0

        # No function_call_output for c1 should remain
        fco_items = [i for i in result if i.get("type") == "function_call_output" and i.get("call_id") == "c1"]
        assert len(fco_items) == 0

    def test_service_agent_preserves_own_tool_calls(self):
        """ServiceAgent's own tool calls (e.g. order_query) should be untouched."""
        f = _make_history_filter("ServiceAgent")
        history = [
            {"role": "user", "content": "check my order"},
            {"type": "function_call", "name": "order_query", "call_id": "c2",
             "arguments": '{"order_name": "#1001"}'},
            {"type": "function_call_output", "call_id": "c2",
             "output": "Order #1001 shipped"},
        ]
        result = f(history, [{"role": "user", "content": "thanks"}])

        fc = [i for i in result if i.get("type") == "function_call" and i.get("name") == "order_query"]
        assert len(fc) == 1
        fco = [i for i in result if i.get("type") == "function_call_output" and i.get("call_id") == "c2"]
        assert len(fco) == 1

    def test_sales_agent_removes_order_query(self):
        """SalesAgent should not see ServiceAgent's order_query in history."""
        f = _make_history_filter("SalesAgent")
        history = [
            {"role": "user", "content": "check order"},
            {"type": "function_call", "name": "order_query", "call_id": "c3",
             "arguments": '{"order_name": "#1001"}'},
            {"type": "function_call_output", "call_id": "c3",
             "output": "Order shipped"},
        ]
        result = f(history, [{"role": "user", "content": "show me products"}])

        fc = [i for i in result if i.get("type") == "function_call" and i.get("name") == "order_query"]
        assert len(fc) == 0

    def test_sales_agent_preserves_product_search(self):
        """SalesAgent's own product_search should remain untouched."""
        f = _make_history_filter("SalesAgent")
        history = [
            {"role": "user", "content": "dog clothes?"},
            {"type": "function_call", "name": "product_search", "call_id": "c4",
             "arguments": '{"query": "dog clothes"}'},
            {"type": "function_call_output", "call_id": "c4",
             "output": "3 results"},
        ]
        result = f(history, [{"role": "user", "content": "more?"}])

        fc = [i for i in result if i.get("type") == "function_call" and i.get("name") == "product_search"]
        assert len(fc) == 1


# ── Test: foreign tool call dropped without synthetic replacement ────────


class TestForeignToolCallDropped:
    def test_no_synthetic_bracket_summary(self):
        """Foreign tool calls should be dropped, NOT replaced with [Action: ...]
        synthetic messages. Synthetic messages get persisted by the SDK as new
        turn items and pollute future turns (see issue 3 in agent-debug report).
        The agent's own pre/post-tool text already carries the context.
        """
        f = _make_history_filter("ServiceAgent")
        history = [
            {"role": "user", "content": "dog clothes?"},
            {"type": "function_call", "name": "product_search", "call_id": "c1",
             "arguments": '{"query": "dog clothes", "limit": 10}'},
            {"type": "function_call_output", "call_id": "c1",
             "output": "found 3 products: Raincoat $59.99"},
            {"role": "assistant", "content": "Found 3 items!"},
        ]
        result = f(history, [{"role": "user", "content": "price?"}])

        # No [Action: ...] synthetic text should appear anywhere
        bracket_msgs = [i for i in result
                        if i.get("role") == "assistant" and "[Action:" in i.get("content", "")]
        assert len(bracket_msgs) == 0

        # The foreign function_call + output are gone
        fc = [i for i in result if i.get("type") == "function_call"]
        assert len(fc) == 0
        fco = [i for i in result if i.get("type") == "function_call_output"]
        assert len(fco) == 0

        # The original assistant reply is preserved
        assistant_msgs = [i for i in result if i.get("role") == "assistant"]
        assert any("Found 3 items!" in m.get("content", "") for m in assistant_msgs)


# ── Test: consecutive assistant message merge ────────────────────────────


class TestConsecutiveAssistantMerge:
    def test_dropped_tool_pair_merges_adjacent_assistants(self):
        """When a foreign function_call + output pair is dropped, the assistant
        messages before and after it should merge into one (no synthetic text).
        """
        f = _make_history_filter("ServiceAgent")
        history = [
            {"role": "user", "content": "dog clothes?"},
            {"type": "function_call", "name": "product_search", "call_id": "c1",
             "arguments": '{"query": "dog"}'},
            {"type": "function_call_output", "call_id": "c1",
             "output": "3 results"},
            {"role": "assistant", "content": "Found 3 items!"},
        ]
        result = f(history, [{"role": "user", "content": "price?"}])

        # Check no consecutive assistant messages
        for i in range(1, len(result)):
            if result[i].get("role") == "assistant" and result[i - 1].get("role") == "assistant":
                pytest.fail("Consecutive assistant messages not merged")

        merged_msgs = [i for i in result if i.get("role") == "assistant"]
        # The assistant reply is preserved with no bracket summary leakage
        assert len(merged_msgs) == 1
        assert "Found 3 items!" in merged_msgs[0]["content"]
        assert "[Action:" not in merged_msgs[0]["content"]

    def test_summary_merged_with_list_shaped_assistant_content(self):
        """SDK stores assistant content as a list of content parts
        ({"type": "output_text", "text": "...", "annotations": [], "logprobs": []}).
        Merging must extract text only — must NOT stringify the list, which would
        leak "logprobs"/"annotations" into the prompt and the model's reply.
        """
        f = _make_history_filter("ServiceAgent")
        history = [
            {"role": "user", "content": "track my order"},
            {"type": "function_call", "name": "product_search", "call_id": "c1",
             "arguments": '{"query": "leash"}'},
            {"type": "function_call_output", "call_id": "c1",
             "output": "3 results"},
            {
                "role": "assistant",
                "content": [{
                    "type": "output_text",
                    "text": "Here are the leashes!",
                    "annotations": [],
                    "logprobs": [],
                }],
            },
        ]
        result = f(history, [{"role": "user", "content": "buy first one"}])

        merged_msgs = [i for i in result if i.get("role") == "assistant"]
        assert len(merged_msgs) == 1
        content = merged_msgs[0]["content"]
        # Text must be extracted
        assert "Here are the leashes!" in content
        # No synthetic bracket summary (foreign tool pair is dropped, not replaced)
        assert "[Action:" not in content
        # No Python repr leakage
        assert "logprobs" not in content
        assert "annotations" not in content
        assert "output_text" not in content
        assert "[{" not in content


# ── Test: mixed foreign + own tool calls ─────────────────────────────────


class TestMixedToolCalls:
    def test_filters_foreign_but_keeps_own(self):
        """In a mixed history, only foreign tool calls are removed."""
        f = _make_history_filter("ServiceAgent")
        history = [
            {"role": "user", "content": "dog clothes?"},
            {"type": "function_call", "name": "product_search", "call_id": "c1",
             "arguments": '{"query": "dog"}'},
            {"type": "function_call_output", "call_id": "c1",
             "output": "3 results"},
            {"role": "assistant", "content": "Found items!"},
            {"role": "user", "content": "check order"},
            {"type": "function_call", "name": "order_query", "call_id": "c2",
             "arguments": '{"order_name": "#1001"}'},
            {"type": "function_call_output", "call_id": "c2",
             "output": "Order shipped"},
            {"role": "assistant", "content": "Order shipped!"},
        ]
        result = f(history, [{"role": "user", "content": "price range?"}])

        # product_search call removed
        ps_fc = [i for i in result if i.get("type") == "function_call" and i.get("name") == "product_search"]
        assert len(ps_fc) == 0

        # order_query call preserved
        oq_fc = [i for i in result if i.get("type") == "function_call" and i.get("name") == "order_query"]
        assert len(oq_fc) == 1

    def test_multiple_foreign_calls_all_removed(self):
        """Multiple foreign tool calls (product_search + add_to_cart) are all dropped
        without synthetic replacement. The assistant's own reply is preserved.
        """
        f = _make_history_filter("ServiceAgent")
        history = [
            {"role": "user", "content": "buy dog clothes"},
            {"type": "function_call", "name": "product_search", "call_id": "c1",
             "arguments": '{"query": "dog"}'},
            {"type": "function_call_output", "call_id": "c1",
             "output": "3 results"},
            {"type": "function_call", "name": "add_to_cart", "call_id": "c2",
             "arguments": '{"product_id": "100"}'},
            {"type": "function_call_output", "call_id": "c2",
             "output": "added to cart"},
            {"role": "assistant", "content": "Added!"},
        ]
        result = f(history, [{"role": "user", "content": "check order"}])

        remaining_fc = [i for i in result if i.get("type") == "function_call"]
        assert len(remaining_fc) == 0

        # No synthetic bracket summaries — foreign pairs are dropped, not replaced
        summaries = [i for i in result
                     if i.get("role") == "assistant" and "[Action:" in i.get("content", "")]
        assert len(summaries) == 0

        # The original assistant reply is preserved
        assistant_msgs = [i for i in result if i.get("role") == "assistant"]
        assert any("Added!" in m.get("content", "") for m in assistant_msgs)


# ── Test: no foreign tool calls (no-op case) ────────────────────────────


class TestNoForeignCalls:
    def test_no_foreign_calls_history_unchanged(self):
        """When all tool calls belong to the current agent, history is unchanged."""
        f = _make_history_filter("ServiceAgent")
        history = [
            {"role": "user", "content": "check order"},
            {"type": "function_call", "name": "order_query", "call_id": "c1",
             "arguments": '{"order_name": "#1001"}'},
            {"type": "function_call_output", "call_id": "c1",
             "output": "shipped"},
            {"role": "assistant", "content": "Done!"},
        ]
        new_items = [{"role": "user", "content": "thanks"}]
        result = f(history, new_items)

        # Structure should be: user, function_call, function_call_output, assistant, user
        assert len(result) == 5
        assert result[0]["role"] == "user"
        assert result[1]["type"] == "function_call"
        assert result[2]["type"] == "function_call_output"
        assert result[3]["role"] == "assistant"
        assert result[4]["role"] == "user"

    def test_empty_history(self):
        f = _make_history_filter("ServiceAgent")
        result = f([], [{"role": "user", "content": "hi"}])
        assert result == [{"role": "user", "content": "hi"}]


# ── Test: handoff tool names included ────────────────────────────────────


class TestHandoffToolNames:
    def test_transfer_to_sales_agent_not_filtered(self):
        """transfer_to_sales_agent is a ServiceAgent handoff tool, should be preserved."""
        f = _make_history_filter("ServiceAgent")
        history = [
            {"role": "user", "content": "I want to shop"},
            {"type": "function_call", "name": "transfer_to_sales_agent", "call_id": "h1",
             "arguments": '{"reason": "shopping intent"}'},
            {"type": "function_call_output", "call_id": "h1",
             "output": "Handoff complete"},
        ]
        result = f(history, [{"role": "user", "content": "show me stuff"}])

        fc = [i for i in result if i.get("type") == "function_call" and i.get("name") == "transfer_to_sales_agent"]
        assert len(fc) == 1

    def test_query_shopping_options_not_filtered(self):
        """query_shopping_options is a ServiceAgent as_tool, should be preserved."""
        f = _make_history_filter("ServiceAgent")
        history = [
            {"role": "user", "content": "price of red dress?"},
            {"type": "function_call", "name": "query_shopping_options", "call_id": "q1",
             "arguments": '{"input": "red dress price"}'},
            {"type": "function_call_output", "call_id": "q1",
             "output": "Red dress is $49.99"},
        ]
        result = f(history, [{"role": "user", "content": "ok"}])

        fc = [i for i in result if i.get("type") == "function_call" and i.get("name") == "query_shopping_options"]
        assert len(fc) == 1
