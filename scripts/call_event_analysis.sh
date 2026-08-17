#!/bin/bash
# Quick call to /events/analyze with checkout_abandoned scenario
curl -X POST "http://your-test-server:9876/events/analyze" \
  -H "Content-Type: application/json" \
  -d '{
    "shop_name": "your-shop",
    "customer_id": "test_cust_001",
    "customer_email": "test_001@example.com",
    "stream_trigger": "checkout_abandoned",
    "events": [
      {
        "event_id": "evt_001",
        "event_type": "product_view",
        "shop_name": "your-shop",
        "customer_id": "test_cust_001",
        "customer_email": "test_001@example.com",
        "timestamp": "2026-06-14T10:00:00Z",
        "payload": {"product_id": "gid://shopify/Product/88888", "title": "Wireless Headphones", "price": 89.99}
      },
      {
        "event_id": "evt_002",
        "event_type": "add_to_cart",
        "shop_name": "your-shop",
        "customer_id": "test_cust_001",
        "customer_email": "test_001@example.com",
        "timestamp": "2026-06-14T10:01:00Z",
        "payload": {"product_id": "gid://shopify/Product/88888", "quantity": 1, "price": 89.99}
      },
      {
        "event_id": "evt_003",
        "event_type": "checkout_started",
        "shop_name": "your-shop",
        "customer_id": "test_cust_001",
        "customer_email": "test_001@example.com",
        "timestamp": "2026-06-14T10:02:00Z",
        "payload": {"cart_id": "cart_1", "total": 89.99}
      },
      {
        "event_id": "evt_004",
        "event_type": "checkout_abandoned",
        "shop_name": "your-shop",
        "customer_id": "test_cust_001",
        "customer_email": "test_001@example.com",
        "timestamp": "2026-06-14T10:12:00Z",
        "payload": {"cart_id": "cart_1", "total": 89.99, "abandon_duration": 600}
      }
    ]
  }' | python -m json.tool
