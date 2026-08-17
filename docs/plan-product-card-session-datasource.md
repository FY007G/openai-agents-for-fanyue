# Plan: 商品卡片数据源从 context.ui_products 切换为 SDK session tool_result

## Context

当前 `product_search` / `best_seller` 工具将结构化商品数据写入 `context.ui_products`，流式层从中读取渲染卡片。`context` 依赖 Redis 持久化，但 Redis 会因 TTL 过期、进程重启、反序列化失败等原因丢失数据，导致 `ui_products` 为空。

新方案：让 tool 直接返回结构化 JSON 存入 SDK session，流式层从 session 的 `function_call_output` 中按 GID 提取商品数据组装卡片。数据不依赖 context 持久化，不会丢失。

## 修改方案

### 1. `product_search` 工具返回结构化 JSON

**文件**: `src/tools/product_search.py`

- 将 return 值从多行缩进文本改为结构化 JSON（list of product dict）
- 删除 `context.context.merge_ui_products(...)` 调用（第 93 行）
- 删除 `context.context.ui_products = []`（第 87 行）
- 删除 `_product_to_card` 函数（不再需要，因为 tool_result 本身就是结构化数据）
- JSON 格式包含前端卡片所需的全部字段：product_id, title, currency, image_url, vendor, handle, product_type, description, variants[{variant_id, title, price, sku, inventoryQuantity, in_stock}], variant_colors, variant_sizes
- 同时保留 LLM 推理所需的关键信息（价格、库存状态等），LLM 对 JSON 和文本的理解能力基本等价

返回格式示例：
```python
return json.dumps({
    "found": True,
    "total_count": len(products),
    "products": [{
        "product_id": p.get("product_id", ""),
        "title": p.get("title", ""),
        "currency": p.get("currency", "USD"),
        "description": p.get("description"),
        "product_type": p.get("product_type"),
        "vendor": p.get("vendor"),
        "handle": p.get("handle"),
        "image_url": p.get("image_url"),
        "variant_colors": p.get("variant_colors", []),
        "variant_sizes": p.get("variant_sizes", []),
        "variants": [{
            "variant_id": v.get("variant_id") or v.get("id"),
            "title": v.get("title"),
            "price": v.get("price"),
            "sku": v.get("sku"),
            "inventoryQuantity": v.get("inventoryQuantity", 0),
            "in_stock": v.get("in_stock", False),
        } for v in p.get("variants", [])],
    } for p in products],
}, ensure_ascii=False)
```

### 2. `best_seller` 工具返回结构化 JSON

**文件**: `src/tools/best_seller.py`

- 同样改为返回结构化 JSON，格式与 `product_search` 对齐
- 删除 `context.context.merge_ui_products(...)` 调用（第 70-80 行）
- 字段与 product_search 一致，确保卡片提取逻辑统一

### 3. 流式层从 SDK session 提取商品数据

**文件**: `src/api/streaming.py`

修改 `_extract_product_cards(text, context)` → `_extract_product_cards(text, context, session)`:

- 新增 `session` 参数（`SQLiteSession` 实例，从 `stream_to_sse` 传入）
- 从 LLM 回复文本中提取 product GID
- 调用 `session.get_items()` 获取历史 items
- 遍历找到 `type == "function_call"` 且 `name` 为 `product_search` 或 `best_seller` 的 item，记录其 `call_id`
- 在对应的 `type == "function_call_output"` 且 `call_id` 匹配的 item 中，解析 JSON
- 从 JSON 中按 GID 匹配商品，返回卡片列表
- 函数改为 `async`（`session.get_items()` 是 async）
- JSON 解析失败或找不到匹配 GID 时静默返回空列表

调用处 `stream_to_sse` 需同步修改：
- 签名增加 `session` 参数
- `cards = await _extract_product_cards(text, context, session)`

调用链 `app.py` 中的 `stream_to_sse(result.stream_events(), context=ctx)` 改为 `stream_to_sse(result.stream_events(), context=ctx, session=session)`。

### 4. 移除 context 中的 `ui_products`

**文件**: `src/agents/context.py`
- 删除 `ui_products` 字段
- 删除 `merge_ui_products` 方法

### 5. 更新测试

**文件**: `tests/test_streaming.py`
- `TestExtractProductCards` 重写：mock session.get_items() 返回包含 function_call + function_call_output 的历史
- 函数变为 async，用 `pytest-asyncio`

**文件**: `tests/test_context.py`
- 删除 `ui_products` / `merge_ui_products` 相关测试

**文件**: `tests/test_integration.py`
- 更新 `test_product_search_stores_ui_products_and_variant_selector`

### 6. 保留不变

- `ui_variant_selector` 仍走 context（交互式 UI 状态，合理）
- `ui_discounts`、`ui_reviews`、`ui_bundles`、`pending_checkout`、`human_handoff` 仍走 context
- SSE 事件格式不变（`event: product_cards`）
- `_ProductIDFilter` 和 `_strip_product_ids` 逻辑不变

## Token 成本影响

单次 10 商品搜索：JSON 比文本多 ~575 tokens/轮（1.7x），10 轮累计多 ~5750 tokens，成本增量 < $0.02。LLM 对 JSON 和文本的推理能力等价，不影响推荐质量。

## 验证

1. `pytest tests/ -x`
2. 手动测试：搜索商品 → 验证卡片渲染 → 清除 Redis → 新消息提到之前商品 → 验证卡片仍能渲染
3. 验证 session history 截断场景：超长对话中旧 tool_result 被截断 → LLM 引用旧 GID → 预期：无卡片（可接受的降级）
4. 验证 JSON 解析失败的降级：返回空列表，文本正常流式输出
