"""Product Search Client — ElasticSearch product search.

Adapted from sales_agent/src/product_search_client.py.

Supports three search modes (controlled by constructor flags):
1. BM25 text search
2. Hybrid search (BM25 + knn vector)
3. Hybrid search + Rerank

Bilingual search is handled by the LLM: the agent translates the query
into the store's catalog language before calling this client, so no
explicit translation is done here.
"""
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from elasticsearch import AsyncElasticsearch

from src import config
from src.api.perf import t, mark

logger = logging.getLogger(__name__)

# Legacy per-shop index name pattern
_PRODUCTS_INDEX_PATTERN = "shop_{shop_name}_products_index"


@dataclass
class HybridSearchConfig:
    """Configuration for hybrid search behavior."""
    product_hybrid_enabled: bool = True
    product_rerank_enabled: bool = True
    product_bm25_weight: float = 1.0
    product_vector_weight: float = 1.0
    product_rerank_top_k: int = 30
    product_rerank_threshold: float = 0.01
    hybrid_min_score: float = 0.5
    min_score: float = 1.0


class ProductSearchClient:
    """Product search client — wraps ElasticSearch calls.

    Constructor takes explicit config instead of depending on a global config module.
    """

    def __init__(
        self,
        hosts: List[str],
        username: str,
        password: str,
        embedding_client=None,
        rerank_client=None,
        hybrid_config: HybridSearchConfig | None = None,
    ):
        self.hosts = self._normalize_hosts(hosts)
        self.username = username
        self.password = password
        self._client: Optional[AsyncElasticsearch] = None

        self.embedding_client = embedding_client
        self.rerank_client = rerank_client

        self.hybrid_config = hybrid_config or HybridSearchConfig()
        self._multi_tenant = config.ES_MULTI_TENANT_INDEX_ENABLED
        self._shop_whitelist: set[str] | None = config.ES_MULTI_TENANT_SHOP_WHITELIST_SET

        logger.info(
            f"[ProductSearchClient] hosts={self.hosts}, "
            f"hybrid={self.hybrid_config.product_hybrid_enabled}, "
            f"rerank={self.hybrid_config.product_rerank_enabled}, "
            f"multi_tenant={self._multi_tenant}, "
            f"whitelist={self._shop_whitelist}"
        )

    def _uses_multi_tenant(self, shop_name: str) -> bool:
        """True if this shop should read from the shared multi-tenant index."""
        if not self._multi_tenant or not shop_name:
            return False
        return self._shop_whitelist is None or shop_name in self._shop_whitelist

    def _get_index(self, shop_name: str) -> str:
        """Return the ES index/alias to query based on multi-tenant mode and whitelist."""
        if self._uses_multi_tenant(shop_name):
            return config.ES_PRODUCTS_READ_ALIAS
        return _PRODUCTS_INDEX_PATTERN.format(shop_name=shop_name)

    @staticmethod
    def _normalize_hosts(hosts: List[str]) -> List[str]:
        """Ensure every host URL has a scheme; raise on empty/invalid values."""
        normalized = []
        for h in hosts:
            h = (h or "").strip()
            if not h:
                raise ValueError("ES host must not be empty — check ES_HOST env var")
            if not h.startswith(("http://", "https://")):
                h = f"http://{h}"
            normalized.append(h)
        return normalized or ["http://localhost:9200"]

    async def _get_client(self) -> AsyncElasticsearch:
        if self._client is None:
            self._client = AsyncElasticsearch(
                hosts=self.hosts,
                basic_auth=(self.username, self.password),
            )
        return self._client

    # ── Public search ─────────────────────────────────────────────────────

    async def search(
        self,
        shop_name: str,
        query: str = None,
        sku: str = None,
        product_id: str = None,
        color: str = None,
        size: str = None,
        price_min: float = None,
        price_max: float = None,
        limit: int = 10,
        min_score: float = None,
        sort_by: str = None,
        user_query: str = None,
        on_sale: bool = None,
    ) -> Dict[str, Any]:
        """Search products. Returns {found, products, total_count, message}."""
        start_time = time.time()

        if min_score is None:
            min_score = self.hybrid_config.min_score

        # Coerce price strings to float
        if price_min is not None:
            try:
                price_min = float(price_min)
            except (ValueError, TypeError):
                price_min = None
        if price_max is not None:
            try:
                price_max = float(price_max)
            except (ValueError, TypeError):
                price_max = None

        logger.info(
            f"[ProductSearchClient.search] shop={shop_name}, query={query}, sku={sku}, "
            f"sort_by={sort_by}, on_sale={on_sale}"
        )

        if product_id or sku or not query:
            result = await self._bm25_search(
                shop_name, query, sku, product_id, color, size, price_min, price_max, limit, min_score, on_sale
            )
        else:
            result = await self._single_language_search(shop_name, query, color, size, price_min, price_max, limit, min_score, user_query, on_sale)

        if sort_by and result.get("products"):
            result = self._sort_products_by_price(result, sort_by)

        elapsed = time.time() - start_time
        logger.info(f"[ProductSearchClient.search] completed in {elapsed:.3f}s, found {len(result.get('products', []))} products")
        return result

    # ── Single language search ────────────────────────────────────────────

    async def _single_language_search(self, shop_name, query, color, size, price_min, price_max, limit, min_score, user_query, on_sale=None):
        if self.hybrid_config.product_hybrid_enabled and self.embedding_client:
            hybrid_min_score = self.hybrid_config.hybrid_min_score
            if self.hybrid_config.product_rerank_enabled and self.rerank_client:
                return await self._hybrid_search_with_rerank(shop_name, query, color, size, price_min, price_max, limit, hybrid_min_score, user_query, on_sale)
            else:
                return await self._hybrid_search(shop_name, query, color, size, price_min, price_max, limit, hybrid_min_score, on_sale)
        else:
            return await self._bm25_search(shop_name, query, None, None, color, size, price_min, price_max, limit, min_score, on_sale)

    # ── BM25 search ───────────────────────────────────────────────────────

    async def _bm25_search(
        self,
        shop_name,
        query=None,
        sku=None,
        product_id=None,
        color=None,
        size=None,
        price_min=None,
        price_max=None,
        limit=10,
        min_score=None,
        on_sale=None,
    ):
        client = await self._get_client()
        index = self._get_index(shop_name)
        routing = shop_name if self._uses_multi_tenant(shop_name) else None

        es_query = self._build_query(query, sku, product_id, color, size, price_min, price_max, on_sale, shop_name)

        # Pure filter scans (no text query, no product_id) produce _score=0 for all
        # matches, so applying min_score would filter everything out. Skip it then.
        effective_min_score = min_score if (query or sku or product_id) else None

        try:
            resp = await client.search(index=index, query=es_query, size=limit, min_score=effective_min_score, routing=routing)
            result = self._format_response(resp)
            return result
        except Exception as e:
            logger.error(f"[ProductSearchClient._bm25_search] Error: {e}")
            return {"found": False, "error": str(e), "products": [], "total_count": 0}

    # ── Hybrid search ─────────────────────────────────────────────────────

    async def _hybrid_search(self, shop_name, query, color, size, price_min, price_max, limit, min_score, on_sale=None):
        client = await self._get_client()
        index = self._get_index(shop_name)
        routing = shop_name if self._uses_multi_tenant(shop_name) else None

        _pt = t()
        try:
            query_embedding = await self.embedding_client.embed(query)
        except Exception as e:
            logger.error(f"[ProductSearchClient] embedding failed: {e}, falling back to BM25")
            return await self._bm25_search(shop_name, query, None, None, color, size, price_min, price_max, limit, min_score, on_sale)
        _pt = mark("product_search.embedding", _pt)

        bm25_weight = self.hybrid_config.product_bm25_weight
        vector_weight = self.hybrid_config.product_vector_weight

        filter_clauses = self._build_filter_clauses(color, size, price_min, price_max, on_sale, shop_name)
        should_clauses = self._build_bm25_should_clauses(query, bm25_weight)
        num_candidates = max(limit * 20, 100)

        bool_query = {"should": should_clauses}
        if filter_clauses:
            bool_query["filter"] = filter_clauses

        # Build knn clause — apply same filter to knn so vector results
        # also respect color/size/price constraints (ES 8.x supports knn.filter)
        knn_clause = {
            "field": "content_vector",
            "query_vector": query_embedding,
            "k": limit,
            "num_candidates": num_candidates,
            "boost": float(vector_weight),
        }
        if filter_clauses:
            knn_clause["filter"] = filter_clauses

        search_body = {
            "size": limit,
            "knn": knn_clause,
            "query": {"bool": bool_query},
            "_source": True,
        }
        if min_score and min_score > 0:
            search_body["min_score"] = min_score

        # routing is passed as a URL query param via the routing= kwarg below;
        # it must NOT be a body key — ES rejects "Unknown key for a VALUE_STRING in [routing]".

        try:
            resp = await client.search(index=index, body=search_body, routing=routing)
            result = self._format_response(resp)
            mark("product_search.es_hybrid", _pt, hits=len(result.get("products", [])))
            return result
        except Exception as e:
            logger.error(f"[ProductSearchClient._hybrid_search] failed: {e}, falling back to BM25")
            return await self._bm25_search(shop_name, query, None, None, color, size, price_min, price_max, limit, min_score)

    async def _hybrid_search_with_rerank(self, shop_name, query, color, size, price_min, price_max, limit, min_score, user_query, on_sale=None):
        _pt = t()
        recall_limit = self.hybrid_config.product_rerank_top_k
        recall_result = await self._hybrid_search(shop_name, query, color, size, price_min, price_max, recall_limit, min_score, on_sale)
        products = recall_result.get("products", [])
        _pt = mark("product_search.recall", _pt, candidates=len(products))

        if not products:
            return recall_result

        product_descriptions = [self._build_product_description_for_rerank(p) for p in products]

        try:
            rerank_query = user_query or query
            rerank_results = await self.rerank_client.rerank(query=rerank_query, documents=product_descriptions, top_n=limit, return_documents=False)
            mark("product_search.rerank", _pt)

            if not rerank_results:
                recall_result["products"] = products[:limit]
                return recall_result

            # Check if rerank quality is sufficient.
            # If the best rerank score is very low, the reranker has low confidence
            # and its ordering is unreliable — fall back to raw hybrid recall order.
            best_rerank_score = max(item.get("relevance_score", 0) for item in rerank_results)
            RERANK_CONFIDENCE_FLOOR = 0.05
            if best_rerank_score < RERANK_CONFIDENCE_FLOOR:
                logger.info(
                    f"[ProductSearchClient] Rerank confidence too low "
                    f"(best={best_rerank_score:.4f} < {RERANK_CONFIDENCE_FLOOR}), "
                    f"falling back to hybrid recall order"
                )
                recall_result["products"] = products[:limit]
                recall_result["search_mode"] = "hybrid_rerank_low_confidence"
                return recall_result

            threshold = self.hybrid_config.product_rerank_threshold
            reranked = []
            for item in rerank_results:
                idx = item["index"]
                score = item["relevance_score"]
                if score < threshold:
                    continue
                if idx < len(products):
                    p = products[idx].copy()
                    p["rerank_score"] = score
                    reranked.append(p)

            if not reranked:
                recall_result["products"] = products[:limit]
                return recall_result

            return {"found": True, "products": reranked[:limit], "total_count": len(reranked), "message": "", "search_mode": "hybrid_rerank"}
        except Exception as e:
            logger.error(f"[ProductSearchClient._hybrid_search_with_rerank] rerank failed: {e}")
            recall_result["products"] = products[:limit]
            return recall_result

    # ── Query building helpers ────────────────────────────────────────────

    def _build_bm25_should_clauses(self, query, bm25_weight):
        return [
            {"match": {"searchable_text": {"query": query, "boost": float(bm25_weight) * 1.0}}},
            {"match_phrase": {"searchable_text": {"query": query, "boost": float(bm25_weight) * 1.5}}},
            {"match": {"searchable_text.synonym": {"query": query, "boost": float(bm25_weight) * 0.8}}},
            {"match": {"title": {"query": query, "boost": float(bm25_weight) * 2.0}}},
            {"match": {"title.synonym": {"query": query, "boost": float(bm25_weight) * 1.5}}},
            {"match": {"variant_colors.text": {"query": query, "boost": float(bm25_weight) * 1.5}}},
            {"match": {"variant_sizes.text": {"query": query, "boost": float(bm25_weight) * 1.0}}},
        ]

    def _build_sku_should_clauses(self, sku):
        return [
            {
                "nested": {
                    "path": "variants",
                    "query": {
                        "term": {
                            "variants.sku": {
                                "value": sku,
                                "boost": 1000.0,
                            }
                        }
                    },
                    "score_mode": "max",
                }
            },
            {
                "nested": {
                    "path": "variants",
                    "query": {
                        "match": {
                            "variants.sku.text": {
                                "query": sku,
                                "boost": 50.0,
                            }
                        }
                    },
                    "score_mode": "max",
                }
            },
        ]

    def _build_filter_clauses(self, color=None, size=None, price_min=None, price_max=None, on_sale=None, shop_name=None):
        filters = []
        if color:
            filters.append({"nested": {"path": "variants", "query": {"bool": {"should": [{"match": {"variants.sku": color}}, {"match": {"variants.title": color}}], "minimum_should_match": 1}}}})
        if size:
            filters.append({"nested": {"path": "variants", "query": {"bool": {"should": [{"match": {"variants.sku": size}}, {"match": {"variants.title": size}}, {"match": {"variants.displayingName": size}}], "minimum_should_match": 1}}}})
        if price_min is not None or price_max is not None:
            price_range = {}
            if price_min is not None:
                price_range["gte"] = price_min
            if price_max is not None:
                price_range["lte"] = price_max
            filters.append({"nested": {"path": "variants", "query": {"range": {"variants.price": price_range}}, "score_mode": "avg"}})
        if on_sale:
            filters.append({"nested": {"path": "variants", "query": {"range": {"variants.compareAtPrice": {"gt": 0}}}, "score_mode": "avg"}})
        # Multi-tenant safety filter — ensures tenant isolation even if routing miscalculates
        if self._uses_multi_tenant(shop_name):
            filters.append({"term": {"shop_name": shop_name}})
        return filters

    def _build_query(self, query=None, sku=None, product_id=None, color=None, size=None, price_min=None, price_max=None, on_sale=None, shop_name=None):
        should = []
        filter_clauses = []

        if query:
            should.extend(self._build_bm25_should_clauses(query, 1.0))
            should.extend([{"match": {"description": query}}, {"term": {"productType": {"value": query, "boost": 3.0}}}])
        if sku:
            should.extend(self._build_sku_should_clauses(sku))

        if product_id:
            filter_clauses.append({"term": {"id": product_id}})

        filter_clauses.extend(self._build_filter_clauses(color, size, price_min, price_max, on_sale, shop_name))

        bool_query = {}
        if should:
            bool_query["should"] = should
            bool_query["minimum_should_match"] = 1
        if filter_clauses:
            bool_query["filter"] = filter_clauses

        if not bool_query:
            return {"match_all": {}}
        return {"bool": bool_query}

    # ── Response formatting ───────────────────────────────────────────────

    def _build_product_description_for_rerank(self, product):
        parts = [
            product.get("title", ""),
            f"by {product.get('vendor', '')}" if product.get("vendor") else "",
            product.get("searchable_text", ""),
            product.get("content", ""),
            product.get("product_type", ""),
            product.get("description", ""),
        ]
        handle = product.get("handle", "")
        if handle:
            parts.append(handle.replace("-", " ").replace("_", " "))

        variants = product.get("variants", [])
        if variants:
            v_parts = []
            for v in variants[:5]:
                v_desc = v.get("title", "")
                price = v.get("price", "")
                if price:
                    v_desc = f"{v_desc}, ${price}" if v_desc else f"${price}"
                if v_desc:
                    v_parts.append(v_desc)
            if v_parts:
                parts.append("Variants: " + ", ".join(v_parts))

        variant_colors = product.get("variant_colors", [])
        if variant_colors:
            parts.append("Colors: " + ", ".join(variant_colors))
        variant_sizes = product.get("variant_sizes", [])
        if variant_sizes:
            parts.append("Sizes: " + ", ".join(variant_sizes))

        return " ".join(p.strip() for p in parts if p and p.strip())

    def _format_response(self, es_response):
        hits = es_response.get("hits", {})
        products = []

        for hit in hits.get("hits", []):
            source = hit.get("_source", {})
            score = hit.get("_score", 0)

            variants = source.get("variants", [])
            formatted_variants = []
            for v in variants:
                inventory_quantity = v.get("inventoryQuantity", 0)
                inventory_policy = v.get("inventoryPolicy", "")
                in_stock = inventory_quantity > 0 or inventory_policy != "DENY"
                formatted_variants.append({
                    "variant_id": v.get("id"),
                    "title": v.get("title"),
                    "price": v.get("price"),
                    "compareAtPrice": v.get("compareAtPrice") or 0,
                    "sku": v.get("sku"),
                    "inventoryQuantity": v.get("inventoryQuantity", "0"),
                    "inventoryPolicy": v.get("inventoryPolicy", ""),
                    "in_stock": in_stock,
                })

            out_of_stock = [v.get("title", "") for v in formatted_variants if not v.get("in_stock", True)]
            stock_summary = f"OUT OF STOCK: {', '.join(out_of_stock)}" if out_of_stock else ""

            products.append({
                "product_id": str(source.get("id", "")),
                "score": score,
                "title": source.get("title", ""),
                "currency": source.get("currency", "USD"),
                "content": source.get("content", ""),
                "searchable_text": source.get("searchable_text", ""),
                "description": source.get("description") or source.get("descriptionPlainSummary", ""),
                "product_type": source.get("productType", ""),
                "vendor": source.get("vendor", ""),
                "handle": source.get("handle", ""),
                "image_url": source.get("image_url", ""),
                "variants": formatted_variants,
                "variant_colors": source.get("variant_colors", []),
                "variant_sizes": source.get("variant_sizes", []),
                "tags": source.get("tags", ""),
                "stock_summary": stock_summary,
                "created_at": source.get("createdAt"),
                "updated_at": source.get("updatedAt"),
            })

        # Drop products with no in-stock variant (all variants sold out)
        products = [p for p in products if any(v.get("in_stock", False) for v in p.get("variants", []))]

        total_value = hits.get("total", {})
        total_count = total_value.get("value", 0) if isinstance(total_value, dict) else total_value

        message = ""
        if not products:
            message = "No products found matching your search criteria. Please try adjusting your search keywords or filters."

        return {"found": len(products) > 0, "products": products, "total_count": total_count, "message": message}

    def _sort_products_by_price(self, result, sort_by):
        products = result.get("products", [])
        if not products:
            return result

        def get_min_price(p):
            prices = [float(v["price"]) for v in p.get("variants", []) if v.get("in_stock") and v.get("price")]
            return min(prices) if prices else float("inf")

        def get_max_price(p):
            prices = [float(v["price"]) for v in p.get("variants", []) if v.get("in_stock") and v.get("price")]
            return max(prices) if prices else float("-inf")

        if sort_by == "price_asc":
            result["products"] = sorted(products, key=get_min_price)
        elif sort_by == "price_desc":
            result["products"] = sorted(products, key=get_max_price, reverse=True)
        result["sort_by"] = sort_by
        return result

    async def close(self):
        if self._client:
            await self._client.close()
            self._client = None
