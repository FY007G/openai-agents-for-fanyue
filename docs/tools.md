# 工具清单

## 销售工具 (SalesAgent)

| 工具名 | 作用 | 需审批 |
|---|---|---|
| **product_search** | 搜索店铺商品，支持关键词、颜色、尺码、价格范围、排序等过滤 | |
| **best_seller** | 获取店铺热销商品（基于 Shopify GraphQL GMV 排行），可按分类筛选 | |
| **add_to_cart** | 将商品变体加入购物车（Shopify Storefront Cart API） | |
| **checkout** | 生成结账链接（依赖 add_to_cart 创建的 Storefront Cart） | |
| **discount_query** | 查询可用折扣和促销活动，可按商品或折扣类型筛选 | |
| **bundle_query** | 查询商品捆绑套餐和组合优惠 | |
| **update_user_profile** | 更新用户画像（姓名、地区、风格偏好、预算、颜色/品类偏好） | |
| **transfer_to_human** | 请求转接人工客服，设置 context.human_handoff 并通知前端 | |
| **query_service_info** | (Agent-as-Tool) 辅助查询售后信息，不离开购物流程 | |

## 客服工具 (ServiceAgent)

| 工具名 | 作用 | 需审批 |
|---|---|---|
| **order_query** | 查询订单状态（需订单号 + 邮箱验证） | |
| **shipping_query** | 查询物流/发货信息及追踪号（支持 Shopify 订单查询 + 17track 直接查询） | |
| **return_query** | 查询退货/退款状态 | |
| **return_tool** | 发起退货/退款操作（调用 Shopify Refund API） | 是 |
| **policy_query** | 查询店铺政策（退货、物流、隐私、服务条款） | |
| **knowledge_search** | 搜索商户上传的知识库文档（ES hybrid RAG） | |
| **list_knowledge_files** | 列出商户知识库中的可用文档 | |
| **read_knowledge_document** | 读取知识库文档的完整内容（支持 md/txt/csv/pdf/docx） | |
| **transfer_to_human** | 请求转接人工客服，设置 context.human_handoff 并通知前端 | |
| **query_shopping_options** | (Agent-as-Tool) 辅助查询购物信息，不离开售后流程 | |

共 19 个工具，其中 1 个标记为 `needs_approval=True`（return_tool），2 个为 Agent-as-Tool 模式（query_service_info, query_shopping_options）。
