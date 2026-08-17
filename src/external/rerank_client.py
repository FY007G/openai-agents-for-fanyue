"""
Rerank Client - SiliconFlow Rerank API 客户端
用于对 ES 召回的候选进行重排序
"""
import os
import logging
import time
import asyncio
import aiohttp
from typing import Dict, List, Optional, Any

logger = logging.getLogger(__name__)


class RerankClient:
    """
    SiliconFlow Rerank API 客户端
    
    使用 BAAI/bge-reranker-v2-m3 模型对文档进行相关性重排序
    """
    
    def __init__(
        self,
        api_key: str = None,
        base_url: str = "https://api.siliconflow.cn/v1/rerank",
        model: str = "BAAI/bge-reranker-v2-m3",
        timeout: int = 10
    ):
        """
        初始化 Rerank 客户端
        
        Args:
            api_key: SiliconFlow API Key
            base_url: Rerank API 地址
            model: 重排序模型名称
            timeout: API 请求超时时间（秒）
        """
        self.api_key = api_key or os.getenv("SILICONFLOW_API_KEY", "")
        self.base_url = base_url
        self.model = model
        self.timeout = timeout
        
        logger.info("[RerankClient.__init__] Initializing Rerank Client")
        logger.info(f"[RerankClient.__init__] Base URL: {self.base_url}")
        logger.info(f"[RerankClient.__init__] Model: {self.model}")
        logger.info(f"[RerankClient.__init__] Timeout: {self.timeout}s")
        logger.info(f"[RerankClient.__init__] API Key configured: {bool(self.api_key)}")
        
        if not self.api_key:
            logger.warning("[RerankClient.__init__] SILICONFLOW_API_KEY not set, rerank will fail")
    
    async def rerank(
        self,
        query: str,
        documents: List[str],
        top_n: int = None,
        return_documents: bool = True
    ) -> List[Dict[str, Any]]:
        """
        对文档列表按相关性重排序
        
        Args:
            query: 用户查询问题
            documents: 待排序的文档列表
            top_n: 返回 top N 结果，默认返回所有
            return_documents: 是否在结果中返回原文档内容
            
        Returns:
            重排序后的结果列表:
            [
                {
                    "index": int,           # 原始文档索引
                    "relevance_score": float,  # 相关性分数 (0-1)
                    "document": str         # 原文档内容（如果 return_documents=True）
                },
                ...
            ]
            
        Raises:
            RerankError: API 调用失败时抛出
        """
        if not documents:
            logger.warning("[RerankClient.rerank] Empty documents list, returning empty result")
            return []
        
        if not self.api_key:
            logger.error("[RerankClient.rerank] API key not configured")
            raise RerankError("SILICONFLOW_API_KEY not configured")
        
        logger.info(f"[RerankClient.rerank] Starting rerank request")
        logger.info(f"[RerankClient.rerank] Query: \"{query[:100]}{'...' if len(query) > 100 else ''}\"")
        logger.info(f"[RerankClient.rerank] Documents count: {len(documents)}")
        logger.debug(f"[RerankClient.rerank] Top N: {top_n or 'all'}")
        
        # 构建请求体
        request_body = {
            "model": self.model,
            "query": query,
            "documents": documents,
            "return_documents": return_documents
        }
        
        if top_n is not None:
            request_body["top_n"] = top_n
        
        logger.debug(f"[RerankClient.rerank] Request body: model={self.model}, docs_count={len(documents)}")
        
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        
        start_time = time.time()
        
        try:
            async with aiohttp.ClientSession() as session:
                logger.debug(f"[RerankClient.rerank] Sending POST request to {self.base_url}")
                
                async with session.post(
                    self.base_url,
                    json=request_body,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=self.timeout)
                ) as response:
                    elapsed = time.time() - start_time
                    
                    logger.info(f"[RerankClient.rerank] Response status: {response.status}, elapsed: {elapsed:.3f}s")
                    
                    if response.status != 200:
                        error_text = await response.text()
                        logger.error(f"[RerankClient.rerank] API error: status={response.status}, body={error_text[:500]}")
                        raise RerankError(f"Rerank API error: {response.status} - {error_text[:200]}")
                    
                    result = await response.json()
                    
                    # 解析结果
                    results = result.get("results", [])
                    logger.info(f"[RerankClient.rerank] Rerank completed, got {len(results)} results")
                    
                    # 记录详细的重排序结果
                    parsed_results = []
                    for i, item in enumerate(results):
                        parsed_item = {
                            "index": item.get("index"),
                            "relevance_score": item.get("relevance_score", 0.0),
                        }
                        if return_documents and "document" in item:
                            parsed_item["document"] = item["document"].get("text", "") if isinstance(item["document"], dict) else item["document"]
                        
                        parsed_results.append(parsed_item)
                        
                        # 记录每个结果的详情
                        doc_text = documents[parsed_item["index"]] if parsed_item["index"] < len(documents) else "N/A"
                        logger.debug(
                            f"[RerankClient.rerank] Result[{i}]: "
                            f"index={parsed_item['index']}, "
                            f"score={parsed_item['relevance_score']:.4f}, "
                            f"doc=\"{doc_text}\""
                        )
                    
                    if parsed_results:
                        best = parsed_results[0]
                        logger.info(
                            f"[RerankClient.rerank] Best match: "
                            f"index={best['index']}, score={best['relevance_score']:.4f}"
                        )
                    
                    return parsed_results
                    
        except asyncio.TimeoutError:
            elapsed = time.time() - start_time
            logger.error(f"[RerankClient.rerank] Request timeout after {elapsed:.3f}s (limit: {self.timeout}s)")
            raise RerankError(f"Rerank API timeout after {self.timeout}s")

        except aiohttp.ClientError as e:
            elapsed = time.time() - start_time
            logger.error(f"[RerankClient.rerank] Network error after {elapsed:.3f}s: {e}")
            raise RerankError(f"Rerank API network error: {e}")
            
        except Exception as e:
            elapsed = time.time() - start_time
            logger.error(f"[RerankClient.rerank] Unexpected error after {elapsed:.3f}s: {e}")
            raise RerankError(f"Rerank API error: {e}")
    
    async def rerank_with_metadata(
        self,
        query: str,
        candidates: List[Dict[str, Any]],
        text_field: str = "query",
        top_n: int = None,
        relevance_threshold: float = None
    ) -> List[Dict[str, Any]]:
        """
        对带有元数据的候选列表进行重排序
        
        Args:
            query: 用户查询问题
            candidates: 候选列表，每个候选需包含 text_field 指定的字段
            text_field: 用于重排序的文本字段名
            top_n: 返回 top N 结果
            relevance_threshold: 相关性分数阈值，低于此分数的结果将被过滤
            
        Returns:
            重排序后的候选列表，每个候选增加 relevance_score 字段
        """
        if not candidates:
            logger.warning("[RerankClient.rerank_with_metadata] Empty candidates list")
            return []

        logger.info(
            f"[RerankClient.rerank_with_metadata] "
            f"Reranking {len(candidates)} candidates, text_field='{text_field}', "
            f"top_n={top_n}, threshold={relevance_threshold}"
        )
        
        # 提取文本用于重排序
        documents = []
        for i, candidate in enumerate(candidates):
            text = candidate.get(text_field, "")
            if not text:
                logger.warning(f"[RerankClient.rerank_with_metadata] Candidate[{i}] missing {text_field} field")
            documents.append(text)
        
        # 调用重排序
        rerank_results = await self.rerank(query, documents, top_n=top_n)
        
        # 将重排序结果与原始候选合并
        merged_results = []
        filtered_count = 0
        for rerank_item in rerank_results:
            idx = rerank_item["index"]
            score = rerank_item["relevance_score"]

            # 过滤低分结果
            if relevance_threshold is not None and score < relevance_threshold:
                filtered_count += 1
                logger.debug(
                    f"[RerankClient.rerank_with_metadata] Filtered: "
                    f"index={idx}, score={score:.4f} < threshold={relevance_threshold}"
                )
                continue

            # 合并原始候选数据和重排序分数
            merged_item = candidates[idx].copy()
            merged_item["relevance_score"] = score
            merged_item["rerank_index"] = idx
            merged_results.append(merged_item)
            logger.debug(
                f"[RerankClient.rerank_with_metadata] Merged[{len(merged_results)-1}]: "
                f"idx={idx}, relevance={score:.4f}, "
                f"file={merged_item.get('file_name', '?')}, "
                f"source_lang={merged_item.get('_source_lang', 'n/a')}, "
                f"parent_idx={merged_item.get('parent_index', 'n/a')}, "
                f"content='{merged_item.get(text_field, '')}'"
            )

        logger.info(
            f"[RerankClient.rerank_with_metadata] "
            f"After filtering: {len(merged_results)}/{len(rerank_results)} results "
            f"({filtered_count} filtered by threshold)"
        )
        
        return merged_results

    async def bilingual_rerank(
        self,
        query: str,
        translated_query: str,
        candidates: List[Dict[str, Any]],
        text_field: str = "content",
        top_n: int = None,
        relevance_threshold: float = None,
        strategy: str = "weighted",
        original_weight: float = 0.3,
        translated_weight: float = 0.7,
    ) -> List[Dict[str, Any]]:
        """
        双语重排序：对非英文 query，并行用原文和译文各调一次 rerank，融合两路分数。

        Args:
            query: 原始语言 query
            translated_query: 翻译后的英文 query
            candidates: 候选列表
            text_field: 用于 rerank 的文本字段名
            top_n: 返回 top N 结果
            relevance_threshold: 相关性分数阈值（融合后）
            strategy: 融合策略 — avg / max / weighted
            original_weight: weighted 策略下原文路权重
            translated_weight: weighted 策略下译文路权重

        Returns:
            融合后的候选列表，每个候选的 relevance_score 为融合后的分数
        """
        if not candidates:
            return []

        logger.info(
            f"[RerankClient.bilingual_rerank] Bilingual rerank: "
            f"candidates={len(candidates)}, strategy={strategy}, "
            f"original_weight={original_weight}, translated_weight={translated_weight}, "
            f"query='{query[:60]}', translated_query='{translated_query[:60]}'"
        )

        # 并行调用两路 rerank
        import asyncio
        try:
            original_results, translated_results = await asyncio.gather(
                self.rerank_with_metadata(
                    query=query,
                    candidates=candidates,
                    text_field=text_field,
                    top_n=None,
                    relevance_threshold=None,
                ),
                self.rerank_with_metadata(
                    query=translated_query,
                    candidates=candidates,
                    text_field=text_field,
                    top_n=None,
                    relevance_threshold=None,
                ),
                return_exceptions=True,
            )
        except Exception as e:
            logger.warning(f"[RerankClient.bilingual_rerank] gather failed: {e}")
            return []

        if isinstance(original_results, BaseException):
            logger.warning(
                f"[RerankClient.bilingual_rerank] Original-lang rerank failed: {original_results}"
            )
            original_results = []
        else:
            logger.info(
                f"[RerankClient.bilingual_rerank] Original-lang rerank returned {len(original_results)} results"
            )
        if isinstance(translated_results, BaseException):
            logger.warning(
                f"[RerankClient.bilingual_rerank] Translated-lang rerank failed: {translated_results}"
            )
            translated_results = []
        else:
            logger.info(
                f"[RerankClient.bilingual_rerank] Translated-lang rerank returned {len(translated_results)} results"
            )

        # 按 index 构建分数映射
        original_scores: Dict[int, float] = {}
        for item in original_results:
            key = item.get("rerank_index", item.get("index", 0))
            original_scores[key] = item.get("relevance_score", 0.0)

        translated_scores: Dict[int, float] = {}
        for item in translated_results:
            key = item.get("rerank_index", item.get("index", 0))
            translated_scores[key] = item.get("relevance_score", 0.0)

        # 融合两路分数
        logger.info(
            f"[RerankClient.bilingual_rerank] Fusing scores: "
            f"original_scored={len(original_scores)}, translated_scored={len(translated_scores)}, "
            f"strategy={strategy}"
        )
        fused_results: List[Dict[str, Any]] = []
        skipped_count = 0
        for idx, candidate in enumerate(candidates):
            orig_score = original_scores.get(idx, 0.0)
            trans_score = translated_scores.get(idx, 0.0)

            if strategy == "avg":
                fused_score = (orig_score + trans_score) / 2
            elif strategy == "max":
                fused_score = max(orig_score, trans_score)
            else:  # weighted
                fused_score = orig_score * original_weight + trans_score * translated_weight

            # 跳过两路都没命中的候选
            if idx not in original_scores and idx not in translated_scores:
                skipped_count += 1
                continue

            fused_item = candidate.copy()
            fused_item["relevance_score"] = fused_score
            fused_item["original_relevance_score"] = orig_score
            fused_item["translated_relevance_score"] = trans_score
            fused_results.append(fused_item)
            logger.debug(
                f"[RerankClient.bilingual_rerank] fused[{idx}]: "
                f"orig={orig_score:.4f}, trans={trans_score:.4f}, fused={fused_score:.4f}, "
                f"file='{candidate.get('file_name', '')}', "
                f"source_lang={candidate.get('_source_lang', 'n/a')}, "
                f"parent_idx={candidate.get('parent_index', 'n/a')}, "
                f"content='{candidate.get(text_field, '')}'"
            )

        logger.info(
            f"[RerankClient.bilingual_rerank] Fused {len(fused_results)} results "
            f"({skipped_count} candidates had no score in either path)"
        )

        # 按 relevance_threshold 过滤
        if relevance_threshold is not None:
            before_count = len(fused_results)
            fused_results = [r for r in fused_results if r["relevance_score"] >= relevance_threshold]
            logger.info(
                f"[RerankClient.bilingual_rerank] "
                f"After threshold filter: {len(fused_results)}/{before_count} (threshold={relevance_threshold})"
            )

        # 按融合分数降序排序
        fused_results.sort(key=lambda x: x.get("relevance_score", 0), reverse=True)

        if top_n is not None:
            fused_results = fused_results[:top_n]

        for i, item in enumerate(fused_results):
            logger.debug(
                f"[RerankClient.bilingual_rerank] final[{i}]: "
                f"fused={item['relevance_score']:.4f}, "
                f"orig={item.get('original_relevance_score', 0):.4f}, "
                f"trans={item.get('translated_relevance_score', 0):.4f}, "
                f"file='{item.get('file_name', '')}', "
                f"source_lang={item.get('_source_lang', 'n/a')}, "
                f"parent_idx={item.get('parent_index', 'n/a')}, "
                f"content='{item.get(text_field, '')}'",
            )

        if fused_results:
            best = fused_results[0]
            logger.info(
                f"[RerankClient.bilingual_rerank] Best: "
                f"fused={best['relevance_score']:.4f}, "
                f"orig={best.get('original_relevance_score', 0):.4f}, "
                f"trans={best.get('translated_relevance_score', 0):.4f}"
            )

        return fused_results


class RerankError(Exception):
    """Rerank API 异常"""
    pass

