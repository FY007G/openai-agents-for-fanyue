"""Shared test fixtures — mock clients and AgentContext helpers."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.agent_core.context import AgentContext


# ── AgentContext fixtures ────────────────────────────────────────────────


@pytest.fixture
def mock_context() -> AgentContext:
    """Create an AgentContext with sensible test defaults."""
    return AgentContext(
        shop_name="test-store.myshopify.com",
        customer_id="cust_001",
        customer_email="test@example.com",
        session_id="sess_001",
        language="en",
    )


@pytest.fixture
def mock_run_context(mock_context):
    """Create a RunContextWrapper wrapping mock_context.

    The SDK's RunContextWrapper is a simple container — we construct
    it manually to avoid depending on the full agent runner.
    """
    from agents import RunContextWrapper

    wrapper = MagicMock(spec=RunContextWrapper)
    wrapper.context = mock_context
    return wrapper


# ── Mocked external clients ─────────────────────────────────────────────


@pytest.fixture
def mock_shopify_client():
    """AsyncMock of ShopifyClient with stubbed methods."""
    client = AsyncMock()

    # Order methods
    client.get_order = AsyncMock(return_value={
        "order": {
            "name": "#1001",
            "order_number": 1001,
            "financial_status": "paid",
            "fulfillment_status": "fulfilled",
            "total_price": "49.99",
            "currency": "USD",
            "created_at": "2025-01-15T10:00:00Z",
            "email": "test@example.com",
            "line_items": [
                {"title": "Test Product", "quantity": 1, "price": "49.99"},
            ],
        }
    })
    client.list_orders = AsyncMock(return_value={
        "orders": [
            {
                "name": "#1001",
                "order_number": 1001,
                "financial_status": "paid",
                "fulfillment_status": "fulfilled",
                "total_price": "49.99",
                "currency": "USD",
                "created_at": "2025-01-15T10:00:00Z",
                "email": "test@example.com",
                "line_items": [{"title": "Test Product", "quantity": 1, "price": "49.99"}],
            },
        ]
    })

    # Fulfillment methods
    client.get_fulfillments = AsyncMock(return_value={
        "fulfillments": [
            {
                "status": "shipped",
                "created_at": "2025-01-16T08:00:00Z",
                "updated_at": "2025-01-17T12:00:00Z",
                "tracking_numbers": ["1Z999AA1234567890"],
                "tracking_urls": ["https://tracking.example.com/1Z999AA1234567890"],
                "tracking_company": "UPS",
                "line_items": [{"title": "Test Product"}],
            },
        ]
    })

    # Refund methods
    client.get_refunds = AsyncMock(return_value={
        "refunds": [
            {
                "created_at": "2025-01-18T10:00:00Z",
                "processed_at": "2025-01-18T10:05:00Z",
                "note": "Customer-initiated",
                "refund_line_items": [
                    {
                        "line_item": {"title": "Test Product"},
                        "quantity": 1,
                        "subtotal": "49.99",
                        "restock_type": "return",
                    },
                ],
            },
        ]
    })
    client.create_refund = AsyncMock(return_value={
        "refund": {
            "id": 999,
            "processed_at": "2025-01-18T10:05:00Z",
        }
    })

    # Policy methods
    client.get_policies = AsyncMock(return_value={
        "policies": [
            {"title": "Refund Policy", "body": "Refunds within 30 days", "url": "https://example.com/refund", "handle": "refund"},
            {"title": "Shipping Policy", "body": "Free shipping over $50", "url": "https://example.com/shipping", "handle": "shipping"},
            {"title": "Privacy Policy", "body": "We respect your privacy", "url": "https://example.com/privacy", "handle": "privacy"},
        ]
    })

    # Discount methods
    client.get_discounts = AsyncMock(return_value=[
        {
            "id": "discount_1",
            "title": "Summer Sale",
            "summary": "20% off all items",
            "discount_type": "Percentage Discount",
            "discount_value": "20%",
            "applies_to": "all",
            "codes": ["SUMMER20"],
            "ends_at": "2025-08-31T23:59:59Z",
        },
        {
            "id": "discount_2",
            "title": "Free Shipping",
            "summary": "Free shipping on orders over $50",
            "discount_type": "Fixed Amount Discount",
            "discount_value": "5 USD",
            "applies_to": "all",
            "codes": [],
            "ends_at": None,
        },
    ])

    # Cart methods
    client.cart_create = AsyncMock(return_value={
        "cart_id": "gid://shopify/Cart/test_cart_1",
        "checkout_url": "https://test-store.myshopify.com/checkout/abc",
        "total_quantity": 1,
        "lines": [
            {
                "line_id": "line_1",
                "quantity": 1,
                "variant_id": "gid://shopify/ProductVariant/111",
                "variant_title": "Red / M",
                "price": "49.99",
                "currency": "USD",
            },
        ],
    })
    client.cart_lines_add = AsyncMock(return_value={
        "cart_id": "gid://shopify/Cart/test_cart_1",
        "checkout_url": "https://test-store.myshopify.com/checkout/abc",
        "total_quantity": 2,
        "lines": [
            {
                "line_id": "line_1",
                "quantity": 1,
                "variant_id": "gid://shopify/ProductVariant/111",
                "variant_title": "Red / M",
                "price": "49.99",
                "currency": "USD",
            },
            {
                "line_id": "line_2",
                "quantity": 1,
                "variant_id": "gid://shopify/ProductVariant/222",
                "variant_title": "Blue / L",
                "price": "59.99",
                "currency": "USD",
            },
        ],
    })
    client.cart_query = AsyncMock(return_value={
        "cart_id": "gid://shopify/Cart/test_cart_1",
        "checkout_url": "https://test-store.myshopify.com/checkout/abc",
        "total_quantity": 1,
        "total_price": "49.99",
        "currency": "USD",
        "lines": [
            {
                "line_id": "line_1",
                "quantity": 1,
                "variant_id": "gid://shopify/ProductVariant/111",
                "variant_title": "Red / M",
                "price": "49.99",
                "currency": "USD",
            },
        ],
    })

    return client


@pytest.fixture
def mock_product_search_client():
    """AsyncMock of ProductSearchClient with stubbed search()."""
    client = AsyncMock()
    client.search = AsyncMock(return_value={
        "found": True,
        "products": [
            {
                "product_id": "gid://shopify/Product/100",
                "title": "Red Dress",
                "vendor": "TestBrand",
                "product_type": "Dresses",
                "currency": "USD",
                "image_url": "https://cdn.example.com/red-dress.jpg",
                "handle": "red-dress",
                "variant_colors": ["red"],
                "variant_sizes": ["S", "M", "L"],
                "variants": [
                    {"variant_id": "gid://shopify/ProductVariant/101", "title": "Red / S", "price": "49.99", "sku": "RD-S", "inventoryQuantity": 5, "in_stock": True},
                    {"variant_id": "gid://shopify/ProductVariant/102", "title": "Red / M", "price": "49.99", "sku": "RD-M", "inventoryQuantity": 0, "in_stock": False},
                ],
            },
            {
                "product_id": "gid://shopify/Product/200",
                "title": "Blue Shirt",
                "vendor": "TestBrand",
                "product_type": "Shirts",
                "currency": "USD",
                "image_url": None,
                "handle": "blue-shirt",
                "variant_colors": ["blue"],
                "variant_sizes": ["M", "L", "XL"],
                "variants": [
                    {"variant_id": "gid://shopify/ProductVariant/201", "title": "Blue / M", "price": "39.99", "sku": "BS-M", "inventoryQuantity": 10, "in_stock": True},
                ],
            },
        ],
        "total_count": 2,
        "message": "Found 2 products",
    })
    return client


@pytest.fixture
def mock_knowledge_base_manager():
    """AsyncMock of KnowledgeBaseManager with stubbed bilingual_hybrid_search()."""
    manager = AsyncMock()
    manager.rerank_client = AsyncMock()
    manager.bilingual_hybrid_search = AsyncMock(return_value=[
        {
            "content": "To adjust keystone, press the keystone button on the remote.",
            "parent_chunk": "Keystone Adjustment: To adjust keystone, press the keystone button on the remote. Use the arrow keys to correct the image distortion.",
            "score": 0.85,
            "file_name": "K3_user_manual.pdf",
            "doc_type": "spec",
            "parent_index": 3,
            "chunk_index": 0,
        },
        {
            "content": "The projector supports vertical keystone correction of ±40 degrees.",
            "parent_chunk": "Specifications: The projector supports vertical keystone correction of ±40 degrees and horizontal keystone of ±40 degrees.",
            "score": 0.72,
            "file_name": "K3_spec_sheet.pdf",
            "doc_type": "spec",
            "parent_index": 1,
            "chunk_index": 2,
        },
    ])
    manager.rerank_results = AsyncMock(return_value=[
        {
            "content": "To adjust keystone, press the keystone button on the remote.",
            "parent_chunk": "Keystone Adjustment: To adjust keystone, press the keystone button on the remote. Use the arrow keys to correct the image distortion.",
            "score": 0.85,
            "file_name": "K3_user_manual.pdf",
            "doc_type": "spec",
            "parent_index": 3,
            "chunk_index": 0,
            "relevance_score": 0.95,
        },
    ])
    return manager


@pytest.fixture
def mock_user_profile_store():
    """AsyncMock of UserProfileStore with stubbed methods."""
    store = AsyncMock()
    _profiles: dict[str, dict] = {}

    async def _get_profile(customer_id: str):
        return _profiles.get(customer_id)

    async def _update_profile(customer_id: str, updates: dict):
        from src.external.user_profile_store import _deep_merge
        existing = _profiles.get(customer_id, {})
        merged = _deep_merge(existing, updates)
        _profiles[customer_id] = merged
        return merged

    async def _upsert_profile(customer_id: str, profile: dict):
        _profiles[customer_id] = profile
        return profile

    store.get_profile = AsyncMock(side_effect=_get_profile)
    store.update_profile = AsyncMock(side_effect=_update_profile)
    store.upsert_profile = AsyncMock(side_effect=_upsert_profile)

    return store


# ── 17track API sample responses ─────────────────────────────────────────


@pytest.fixture
def sample_new_format_response():
    """Real 17track v2.2 response for JT5490221899834 (J&T Express CN, Delivered).

    Uses the new `track_info` format with `tracking.providers` structure.
    """
    return {
        "code": 0,
        "data": {
            "accepted": [
                {
                    "number": "JT5490221899834",
                    "carrier": 2016,
                    "track_info": {
                        "latest_status": {
                            "status": "Delivered",
                            "sub_status": "Delivered_SignedByRecipient",
                        },
                        "latest_event": None,
                        "tracking": {
                            "providers": [
                                {
                                    "provider": {
                                        "key": 2016,
                                        "name": "J&T Express (CN)",
                                    },
                                    "events": [
                                        {
                                            "time": "2025-06-10T14:30:00+08:00",
                                            "location": "武汉市, 湖北省",
                                            "description": "包裹已签收！（凭取件码）",
                                        },
                                        {
                                            "time": "2025-06-10T08:00:00+08:00",
                                            "location": "武汉市, 湖北省",
                                            "description": "快件已送达菜鸟驿站暂存",
                                        },
                                        {
                                            "time": "2025-06-09T10:00:00+08:00",
                                            "location": "武汉市, 湖北省",
                                            "description": "正在为您派件",
                                        },
                                    ],
                                },
                            ],
                        },
                    },
                },
            ],
            "rejected": [],
        },
    }


@pytest.fixture
def sample_new_format_notfound_response():
    """Real 17track v2.2 response for a number with NotFound status (new format)."""
    return {
        "code": 0,
        "data": {
            "accepted": [
                {
                    "number": "JT54902218998834",
                    "carrier": 1151,
                    "track_info": {
                        "latest_status": {
                            "status": "NotFound",
                            "sub_status": "NotFound_Other",
                        },
                        "tracking": {
                            "providers": [
                                {
                                    "provider": {
                                        "key": 1151,
                                        "name": "Australia Post",
                                    },
                                    "events": [],
                                },
                            ],
                        },
                    },
                },
            ],
            "rejected": [],
        },
    }


@pytest.fixture
def sample_legacy_format_response():
    """17track v2.2 response in the legacy z-fields format."""
    return {
        "code": 0,
        "data": {
            "accepted": [
                {
                    "number": "1Z999AA1234567890",
                    "track": {
                        "z1": "Delivered",
                        "z2": "2025-01-20T10:00:00Z",
                        "z3": 1,
                        "z4": "UPS",
                        "z8": 4,
                        "z0": [
                            ["2025-01-20T10:00:00Z", "New York", "Delivered — signed by front door"],
                            ["2025-01-19T18:00:00Z", "New York", "Out for delivery"],
                            ["2025-01-18T06:00:00Z", "Chicago", "In transit"],
                        ],
                    },
                },
            ],
            "rejected": [],
        },
    }


@pytest.fixture
def sample_fulfillment_data():
    """Sample Shopify fulfillment data for testing _format_fulfillments."""
    return [
        {
            "status": "shipped",
            "created_at": "2025-01-16T08:00:00Z",
            "updated_at": "2025-01-17T12:00:00Z",
            "tracking_numbers": ["1Z999AA1234567890"],
            "tracking_urls": ["https://ups.com/track?id=1Z999AA1234567890"],
            "tracking_company": "UPS",
            "line_items": [
                {"title": "Widget Pro"},
                {"title": "Cable Adapter"},
            ],
        },
    ]


# ── Sample data helpers ─────────────────────────────────────────────────


@pytest.fixture
def sample_products():
    """Sample product data matching ProductSearchClient output format."""
    return [
        {
            "product_id": "gid://shopify/Product/100",
            "title": "Red Dress",
            "vendor": "TestBrand",
            "product_type": "Dresses",
            "currency": "USD",
            "image_url": "https://cdn.example.com/red-dress.jpg",
            "handle": "red-dress",
            "description": "A beautiful red dress",
            "variant_colors": ["red"],
            "variant_sizes": ["S", "M", "L"],
            "variants": [
                {"variant_id": "gid://shopify/ProductVariant/101", "title": "Red / S", "price": "49.99", "sku": "RD-S", "inventoryQuantity": 5, "in_stock": True},
                {"variant_id": "gid://shopify/ProductVariant/102", "title": "Red / M", "price": "49.99", "sku": "RD-M", "inventoryQuantity": 0, "in_stock": False},
            ],
        },
    ]
