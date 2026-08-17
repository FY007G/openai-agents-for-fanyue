"""Knowledge Base Elasticsearch Manager — async version.

Adapted from /path/to/your/repos/sales_agent/src/es/knowledge_base_manager.py.
Supports BM25 + vector hybrid search on merchant-uploaded document chunks.

Index: shop_{shop_name}_knowledge_index
Schema: content (child_chunk), content_embedding, parent_chunk, file_name,
        file_type, doc_type, primary_models, parent_index, chunk_index
"""
import asyncio
import logging
from typing import Any, Callable, Awaitable, List, Optional

from elasticsearch import AsyncElasticsearch

from src import config
from src.external.lang import detect_language, is_english

logger = logging.getLogger(__name__)

KNOWLEDGE_INDEX_SUFFIX = "_knowledge_index"


class KnowledgeBaseManager:
    """Async knowledge base manager — BM25 + vector hybrid search."""

    def __init__(
        self,
        hosts: list[str] | None = None,
        username: str | None = None,
        password: str | None = None,
        timeout: int = 10,
        embedding_dims: int = 1024,
        embedding_client=None,
        rerank_client=None,
        translate_fn: Callable | None = None,
    ):
        self.hosts = hosts or [config.ES_HOST]
        self.username = username or config.ES_USERNAME
        self.password = password or config.ES_PASSWORD
        self.timeout = timeout
        self.embedding_dims = embedding_dims
        self._client: AsyncElasticsearch | None = None

        # Injected capabilities
        self.embedding_client = embedding_client
        self.rerank_client = rerank_client
        self.translate_fn = translate_fn

        # Multi-tenant shared index migration (see docs/es-index-migration-plan.md)
        self._multi_tenant = config.ES_MULTI_TENANT_INDEX_ENABLED
        self._shop_whitelist: set[str] | None = config.ES_MULTI_TENANT_SHOP_WHITELIST_SET

    async def _get_client(self) -> AsyncElasticsearch:
        if self._client is None:
            self._client = AsyncElasticsearch(
                hosts=self.hosts,
                basic_auth=(self.username, self.password),
                request_timeout=self.timeout,
            )
        return self._client

    def _uses_multi_tenant(self, shop_name: str) -> bool:
        """True if this shop should read from the shared multi-tenant index."""
        if not self._multi_tenant or not shop_name:
            return False
        return self._shop_whitelist is None or shop_name in self._shop_whitelist

    def _index_name(self, shop_name: str) -> str:
        if self._uses_multi_tenant(shop_name):
            return config.ES_KNOWLEDGE_READ_ALIAS
        return f"shop_{shop_name}{KNOWLEDGE_INDEX_SUFFIX}"

    # ── Core: hybrid_search ──────────────────────────────────────────────

    async def hybrid_search(
        self,
        shop_name: str,
        query: str,
        query_embedding: List[float],
        top_k: int = 5,
        bm25_weight: float = 0.3,
        vector_weight: float = 0.7,
        min_score: float = 0.5,
        return_parent_chunk: bool = True,
        doc_type_filter: str | None = None,
    ) -> list[dict[str, Any]]:
        """BM25 + knn vector hybrid search.

        Uses ES top-level knn (always recalls vector candidates) plus
        BM25 should clauses (optional boost). When BM25 misses,
        vector results still enter the result set.
        """
        client = await self._get_client()
        index = self._index_name(shop_name)
        routing = shop_name if self._uses_multi_tenant(shop_name) else None

        exists = await client.indices.exists(index=index)
        if not exists:
            logger.warning(f"[KnowledgeBaseManager] Index {index} does not exist")
            return []

        # Build tenant isolation filters — must be applied to BOTH knn and query
        # because top-level knn + query are in a should (union) relationship.
        tenant_filter = [{"term": {"shop_name": shop_name}}] if self._uses_multi_tenant(shop_name) else []

        num_candidates = max(top_k * 20, 100)

        # Source fields to return
        source_fields = [
            "content", "file_name", "file_type", "doc_type",
            "primary_models", "parent_index", "chunk_index",
        ]
        if return_parent_chunk:
            source_fields.append("parent_chunk")

        # BM25 field: use content_clean for spec docs, content otherwise
        bm25_field = "content_clean" if doc_type_filter == "spec" else "content"

        # Build BM25 should clauses
        should_clauses = [
            {"match": {bm25_field: {"query": query, "boost": float(bm25_weight) * 1.0}}},
            {"match_phrase": {bm25_field: {"query": query, "boost": float(bm25_weight) * 1.5}}},
        ]

        # For spec docs, also add a content clause at lower weight for backwards compat
        if doc_type_filter == "spec":
            should_clauses.append(
                {"match": {"content": {"query": query, "boost": float(bm25_weight) * 0.3}}},
            )

        # Parent-chunk BM25 boost: child chunks are short (~200 chars),
        # parent_chunk (~3000 chars) contains richer keyword signals.
        should_clauses.append(
            {"match": {"parent_chunk": {"query": query, "boost": float(bm25_weight) * 0.8}}},
        )
        should_clauses.append(
            {"match_phrase": {"parent_chunk": {"query": query, "boost": float(bm25_weight) * 0.8 * 1.5}}},
        )

        knn_clause: dict[str, Any] = {
            "field": "content_embedding",
            "query_vector": query_embedding,
            "k": top_k,
            "num_candidates": num_candidates,
            "boost": float(vector_weight),
        }
        if tenant_filter:
            knn_clause["filter"] = tenant_filter

        search_body: dict[str, Any] = {
            "size": top_k,
            "knn": knn_clause,
            "query": {
                "bool": {
                    "should": should_clauses,
                    # No minimum_should_match — let BM25 miss not block vector results
                },
            },
            "_source": source_fields,
        }

        # routing is passed as a URL query param via the routing= kwarg below;
        # it must NOT be a body key — ES rejects "Unknown key for a VALUE_STRING in [routing]".

        # Build query.bool.filter: tenant filter + optional doc_type filter
        query_filters = list(tenant_filter)
        if doc_type_filter:
            query_filters.append({"term": {"doc_type": doc_type_filter}})
        if query_filters:
            search_body["query"]["bool"]["filter"] = query_filters

        if min_score > 0:
            search_body["min_score"] = min_score

        try:
            result = await client.search(index=index, body=search_body, routing=routing)
            hits = result.get("hits", {}).get("hits", [])
            logger.info(f"[KnowledgeBaseManager.hybrid_search] ES returned {len(hits)} raw hits")

            knowledge_results = []
            for hit in hits:
                source = hit.get("_source", {})
                item = {
                    "content": source.get("content", ""),
                    "score": hit.get("_score", 0),
                    "file_name": source.get("file_name"),
                    "file_type": source.get("file_type"),
                    "doc_type": source.get("doc_type"),
                    "primary_models": source.get("primary_models"),
                    "parent_index": source.get("parent_index"),
                    "chunk_index": source.get("chunk_index"),
                }
                if return_parent_chunk:
                    item["parent_chunk"] = source.get("parent_chunk", "")
                knowledge_results.append(item)

            # Deduplicate by (parent_index, file_name)
            seen = set()
            deduplicated = []
            for item in knowledge_results:
                key = (item.get("parent_index"), item.get("file_name"))
                if key not in seen:
                    deduplicated.append(item)
                    seen.add(key)

            logger.info(
                f"[KnowledgeBaseManager.hybrid_search] After dedup: "
                f"{len(deduplicated)} results (from {len(knowledge_results)} raw)"
            )
            return deduplicated

        except Exception as e:
            logger.error(f"[KnowledgeBaseManager] hybrid_search failed: {e}", exc_info=True)
            return []

    # ── Bilingual search ─────────────────────────────────────────────────

    async def bilingual_hybrid_search(
        self,
        shop_name: str,
        query: str,
        top_k: int = 5,
        bm25_weight: float = 0.3,
        vector_weight: float = 0.7,
        min_score: float = 0.5,
        return_parent_chunk: bool = True,
        doc_type_filter: str | None = None,
    ) -> list[dict[str, Any]]:
        """Bilingual hybrid search: run original + translated query in parallel, merge & dedup.

        For English queries, falls back to single-pass hybrid_search.
        For non-English: translate to English, embed translated query,
        run parallel searches, merge by (parent_index, file_name) keeping higher score.
        """
        # Fast path: English query doesn't need translation
        if is_english(query):
            query_embedding = await self.embedding_client.embed(query)
            return await self.hybrid_search(
                shop_name=shop_name, query=query, query_embedding=query_embedding,
                top_k=top_k, bm25_weight=bm25_weight, vector_weight=vector_weight,
                min_score=min_score, return_parent_chunk=return_parent_chunk,
                doc_type_filter=doc_type_filter,
            )

        source_lang, _ = detect_language(query)

        # Step 1: Run original-lang search + translation in parallel
        original_embedding = await self.embedding_client.embed(query)
        original_task = self.hybrid_search(
            shop_name=shop_name, query=query, query_embedding=original_embedding,
            top_k=top_k, bm25_weight=bm25_weight, vector_weight=vector_weight,
            min_score=min_score, return_parent_chunk=return_parent_chunk,
            doc_type_filter=doc_type_filter,
        )

        # Translate to English
        translated_query: str | None = None
        if self.translate_fn:
            try:
                translated_query = await self.translate_fn(query, source_lang)
                translated_query = (translated_query or "").strip().strip('"\'') or None
            except Exception as e:
                logger.warning(f"[KnowledgeBaseManager] translation failed: {e}")

        # Run original search
        original_results: list[dict[str, Any]] = []
        try:
            original_results = await original_task
        except Exception as e:
            logger.warning(f"[KnowledgeBaseManager] original-lang search failed: {e}")

        # Step 2: Translated-lang search (if translation available and different)
        translated_results: list[dict[str, Any]] = []
        if (
            translated_query
            and translated_query.lower() != query.strip().lower()
            and self.embedding_client
        ):
            try:
                translated_embedding = await self.embedding_client.embed(translated_query)
                translated_results = await self.hybrid_search(
                    shop_name=shop_name, query=translated_query,
                    query_embedding=translated_embedding,
                    top_k=top_k, bm25_weight=bm25_weight, vector_weight=vector_weight,
                    min_score=min_score, return_parent_chunk=return_parent_chunk,
                    doc_type_filter=doc_type_filter,
                )
            except Exception as e:
                logger.warning(f"[KnowledgeBaseManager] translated-lang search failed: {e}")
        else:
            logger.info("[KnowledgeBaseManager] Skipped translated path (unavailable or identical)")

        # Step 3: Merge and cross-path deduplicate
        logger.info(
            f"[KnowledgeBaseManager] Merging: original={len(original_results)}, "
            f"translated={len(translated_results)}"
        )

        merged: dict[tuple, dict[str, Any]] = {}
        for item in original_results + translated_results:
            key = (item.get("parent_index"), item.get("file_name"))
            existing = merged.get(key)
            if existing is None:
                merged[key] = item
            elif item.get("score", 0) > existing.get("score", 0):
                merged[key] = item

        merged_list = sorted(merged.values(), key=lambda x: x.get("score", 0), reverse=True)[:top_k]

        logger.info(
            f"[KnowledgeBaseManager] Final: {len(merged_list)} results "
            f"(from {len(original_results)} + {len(translated_results)})"
        )
        return merged_list

    # ── Rerank ───────────────────────────────────────────────────────────

    async def rerank_results(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        top_n: int | None = None,
        relevance_threshold: float = 0.01,
    ) -> list[dict[str, Any]]:
        """Rerank knowledge search results using bge-reranker-v2-m3."""
        if not self.rerank_client or not candidates:
            return candidates

        # Build documents from content + parent_chunk for richer reranking signal
        documents = []
        for c in candidates:
            parts = [c.get("content", "")]
            parent = c.get("parent_chunk", "")
            if parent:
                parts.append(parent)
            documents.append(" ".join(parts))

        try:
            reranked = await self.rerank_client.rerank_with_metadata(
                query=query,
                candidates=candidates,
                text_field="content",
                top_n=top_n,
                relevance_threshold=relevance_threshold,
            )
            return reranked
        except Exception as e:
            logger.error(f"[KnowledgeBaseManager] rerank failed: {e}")
            return candidates

    async def close(self):
        if self._client:
            await self._client.close()
            self._client = None
