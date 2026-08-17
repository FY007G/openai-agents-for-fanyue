"""Tests for AgentContext — defaults, serialization, state management."""
from src.agent_core.context import AgentContext


class TestAgentContextDefaults:
    def test_default_values(self):
        ctx = AgentContext()
        assert ctx.customer_id is None
        assert ctx.customer_email is None
        assert ctx.customer_name is None
        assert ctx.shop_name is None
        assert ctx.shop_settings is None
        assert ctx.current_product_id is None
        assert ctx.current_variant_id is None
        assert ctx.collected_needs == {}
        assert ctx.conversation_stage == "greeting"
        assert ctx.saved_shopping_state is None
        assert ctx.order_id is None
        assert ctx.tracking_number is None
        assert ctx.user_profile == {}
        assert ctx.initial_intent is None
        assert ctx.session_id is None
        assert ctx.language == "en"
        assert ctx.ui_discounts == []
        assert ctx.ui_reviews == []
        assert ctx.ui_bundles == []
        assert ctx.ui_add_to_cart == []
        assert ctx.ui_checkout is None


class TestAgentContextSerialization:
    def test_roundtrip_with_defaults(self):
        ctx = AgentContext()
        data = ctx.model_dump()
        restored = AgentContext(**data)
        assert restored == ctx

    def test_roundtrip_with_all_fields(self):
        ctx = AgentContext(
            customer_id="cust_001",
            customer_email="test@example.com",
            shop_name="test.myshopify.com",
            current_product_id="gid://shopify/Product/100",
            current_variant_id="gid://shopify/ProductVariant/101",
            collected_needs={"budget": "mid", "color": "red"},
            conversation_stage="search",
            order_id="12345",
            tracking_number="1Z999",
            user_profile={"style": "casual", "budget": "mid"},
            initial_intent="shopping",
            session_id="sess_001",
            language="zh",
            ui_discounts=[{"title": "Sale"}],
            ui_add_to_cart=[{"product_id": "gid://shopify/Product/100", "selected_variant_id": None, "quantity": 1}],
            ui_checkout={"discount_code": None},
        )
        data = ctx.model_dump()
        restored = AgentContext(**data)
        assert restored.customer_id == ctx.customer_id
        assert restored.conversation_stage == ctx.conversation_stage
        assert restored.collected_needs == ctx.collected_needs
        assert restored.user_profile == ctx.user_profile


class TestSavedShoppingState:
    def test_saved_state_survives_serialization(self):
        ctx = AgentContext()
        ctx.saved_shopping_state = {
            "stage": "purchase",
            "product_id": "gid://shopify/Product/100",
            "variant_id": "gid://shopify/ProductVariant/101",
            "collected_needs": {"budget": "premium"},
        }
        data = ctx.model_dump()
        restored = AgentContext(**data)
        assert restored.saved_shopping_state is not None
        assert restored.saved_shopping_state["stage"] == "purchase"
        assert restored.saved_shopping_state["collected_needs"] == {"budget": "premium"}

    def test_saved_state_none_by_default(self):
        ctx = AgentContext()
        assert ctx.saved_shopping_state is None


class TestUIPayloads:
    def test_ui_discounts_set_and_clear(self):
        ctx = AgentContext()
        ctx.ui_discounts = [{"title": "Sale"}]
        assert len(ctx.ui_discounts) == 1
        ctx.ui_discounts = []
        assert ctx.ui_discounts == []

    def test_ui_checkout_set_and_clear(self):
        ctx = AgentContext()
        ctx.ui_checkout = {"discount_code": None}
        assert ctx.ui_checkout is not None
        ctx.ui_checkout = None
        assert ctx.ui_checkout is None
