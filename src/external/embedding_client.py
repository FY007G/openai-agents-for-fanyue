"""
SiliconFlow Embedding Client - 基于 SiliconFlow API 的 Embedding 客户端
用于商品检索和知识库检索的语义向量生成
"""
import os
import logging
import time
import asyncio
import aiohttp
from typing import List, Optional

logger = logging.getLogger(__name__)


class SiliconFlowEmbeddingClient:
    """
    SiliconFlow Embedding API 客户端
    
    使用 BAAI/bge-large-zh-v1.5 模型生成文本向量
    """
    
    def __init__(
        self,
        api_key: str = None,
        base_url: str = "https://api.siliconflow.cn/v1/embeddings",
        model: str = "BAAI/bge-large-zh-v1.5",
        dimensions: int = 1024,
        timeout: int = 10
    ):
        """
        初始化 SiliconFlow Embedding 客户端
        
        Args:
            api_key: SiliconFlow API Key
            base_url: Embedding API 地址
            model: 模型名称
            dimensions: 向量维度
            timeout: API 请求超时时间（秒）
        """
        self.api_key = api_key or os.getenv("SILICONFLOW_API_KEY", "")
        self.base_url = base_url
        self.model = model
        self.dimensions = dimensions
        self.timeout = timeout
        #日志输出 api_key
        logger.info(f"[SiliconFlowEmbeddingClient.__init__] API Key: {self.api_key}")
        logger.info("[SiliconFlowEmbeddingClient.__init__] Initializing SiliconFlow Embedding Client")
        logger.info(f"[SiliconFlowEmbeddingClient.__init__] Base URL: {self.base_url}")
        logger.info(f"[SiliconFlowEmbeddingClient.__init__] Model: {self.model}")
        logger.info(f"[SiliconFlowEmbeddingClient.__init__] Dimensions: {self.dimensions}")
        logger.info(f"[SiliconFlowEmbeddingClient.__init__] Timeout: {self.timeout}s")
        logger.info(f"[SiliconFlowEmbeddingClient.__init__] API Key configured: {bool(self.api_key)}")
        
        if not self.api_key:
            logger.warning("[SiliconFlowEmbeddingClient.__init__] SILICONFLOW_API_KEY not set, embedding will fail")
    
    async def embed(self, text: str) -> List[float]:
        """
        生成单个文本的 embedding 向量
        
        Args:
            text: 输入文本
            
        Returns:
            embedding 向量 (List[float])
            
        Raises:
            EmbeddingError: API 调用失败时抛出
        """
        if not text:
            logger.warning("[SiliconFlowEmbeddingClient.embed] Empty text provided, returning empty embedding")
            return []
        
        if not self.api_key:
            logger.error("[SiliconFlowEmbeddingClient.embed] API key not configured")
            raise EmbeddingError("SILICONFLOW_API_KEY not configured")
        
        logger.info(f"[SiliconFlowEmbeddingClient.embed] Generating embedding for text (length: {len(text)} chars)")
        logger.debug(f"[SiliconFlowEmbeddingClient.embed] Text preview: \"{text[:100]}{'...' if len(text) > 100 else ''}\"")
        
        # 构建请求体
        # bge-large-zh-v1.5 不支持 dimensions 参数（仅 MRL 模型支持），移除以避免 400 错误
        request_body = {
            "model": self.model,
            "input": text,
            "encoding_format": "float",
        }
        
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        
        start_time = time.time()
        
        try:
            async with aiohttp.ClientSession() as session:
                logger.debug(f"[SiliconFlowEmbeddingClient.embed] Sending POST request to {self.base_url}")
                
                async with session.post(
                    self.base_url,
                    json=request_body,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=self.timeout)
                ) as response:
                    elapsed = time.time() - start_time
                    
                    logger.info(f"[SiliconFlowEmbeddingClient.embed] Response status: {response.status}, elapsed: {elapsed:.3f}s")
                    
                    if response.status != 200:
                        error_text = await response.text()
                        logger.error(f"[SiliconFlowEmbeddingClient.embed] API error: status={response.status}, body={error_text[:500]}")
                        raise EmbeddingError(f"Embedding API error: {response.status} - {error_text[:200]}")
                    
                    result = await response.json()
                    
                    # 解析结果
                    data = result.get("data", [])
                    if not data:
                        logger.error("[SiliconFlowEmbeddingClient.embed] API returned empty data")
                        raise EmbeddingError("Embedding API returned empty data")
                    
                    embedding = data[0].get("embedding", [])
                    
                    logger.info(f"[SiliconFlowEmbeddingClient.embed] Embedding generated successfully, dimension: {len(embedding)}")
                    logger.debug(f"[SiliconFlowEmbeddingClient.embed] Embedding preview: [{embedding[0]:.6f}, {embedding[1]:.6f}, ..., {embedding[-1]:.6f}]" if len(embedding) > 2 else f"[SiliconFlowEmbeddingClient.embed] Embedding: {embedding}")
                    
                    return embedding
                    
        except asyncio.TimeoutError:
            elapsed = time.time() - start_time
            logger.error(f"[SiliconFlowEmbeddingClient.embed] Request timeout after {elapsed:.3f}s (limit: {self.timeout}s)")
            raise EmbeddingError(f"Embedding API timeout after {self.timeout}s")
            
        except aiohttp.ClientError as e:
            elapsed = time.time() - start_time
            logger.error(f"[SiliconFlowEmbeddingClient.embed] Network error after {elapsed:.3f}s: {e}")
            raise EmbeddingError(f"Embedding API network error: {e}")
            
        except EmbeddingError:
            raise
            
        except Exception as e:
            elapsed = time.time() - start_time
            logger.error(f"[SiliconFlowEmbeddingClient.embed] Unexpected error after {elapsed:.3f}s: {e}")
            raise EmbeddingError(f"Embedding API error: {e}")
    
    async def embed_batch(self, texts: List[str], batch_size: int = 10) -> List[List[float]]:
        """
        批量生成文本的 embedding 向量
        
        Args:
            texts: 输入文本列表
            batch_size: 每批次处理的文本数量
            
        Returns:
            embedding 向量列表 (List[List[float]])
            
        Raises:
            EmbeddingError: API 调用失败时抛出
        """
        if not texts:
            logger.warning("[SiliconFlowEmbeddingClient.embed_batch] Empty texts list provided")
            return []
        
        if not self.api_key:
            logger.error("[SiliconFlowEmbeddingClient.embed_batch] API key not configured")
            raise EmbeddingError("SILICONFLOW_API_KEY not configured")
        
        logger.info(f"[SiliconFlowEmbeddingClient.embed_batch] Generating embeddings for {len(texts)} texts")
        logger.debug(f"[SiliconFlowEmbeddingClient.embed_batch] Batch size: {batch_size}")
        
        all_embeddings = []
        total_batches = (len(texts) + batch_size - 1) // batch_size
        
        start_time = time.time()
        
        for batch_idx in range(0, len(texts), batch_size):
            batch_texts = texts[batch_idx:batch_idx + batch_size]
            current_batch = batch_idx // batch_size + 1
            
            logger.debug(f"[SiliconFlowEmbeddingClient.embed_batch] Processing batch {current_batch}/{total_batches}, size: {len(batch_texts)}")
            
            # 构建请求体
            request_body = {
                "model": self.model,
                "input": batch_texts,
                "encoding_format": "float",
            }
            
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"
            }
            
            batch_start_time = time.time()
            
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.post(
                        self.base_url,
                        json=request_body,
                        headers=headers,
                        timeout=aiohttp.ClientTimeout(total=self.timeout)
                    ) as response:
                        batch_elapsed = time.time() - batch_start_time
                        
                        logger.debug(f"[SiliconFlowEmbeddingClient.embed_batch] Batch {current_batch} response status: {response.status}, elapsed: {batch_elapsed:.3f}s")
                        
                        if response.status != 200:
                            error_text = await response.text()
                            logger.error(f"[SiliconFlowEmbeddingClient.embed_batch] Batch {current_batch} API error: status={response.status}, body={error_text[:500]}")
                            raise EmbeddingError(f"Embedding API error: {response.status} - {error_text[:200]}")
                        
                        result = await response.json()
                        
                        # 解析结果
                        data = result.get("data", [])
                        if not data:
                            logger.error(f"[SiliconFlowEmbeddingClient.embed_batch] Batch {current_batch} API returned empty data")
                            raise EmbeddingError("Embedding API returned empty data")
                        
                        # 按 index 排序确保顺序正确
                        sorted_data = sorted(data, key=lambda x: x.get("index", 0))
                        batch_embeddings = [item.get("embedding", []) for item in sorted_data]
                        
                        all_embeddings.extend(batch_embeddings)
                        
                        logger.debug(f"[SiliconFlowEmbeddingClient.embed_batch] Batch {current_batch} generated {len(batch_embeddings)} embeddings")
                        
            except asyncio.TimeoutError:
                batch_elapsed = time.time() - batch_start_time
                logger.error(f"[SiliconFlowEmbeddingClient.embed_batch] Batch {current_batch} timeout after {batch_elapsed:.3f}s")
                raise EmbeddingError(f"Embedding API timeout at batch {current_batch}")
                
            except aiohttp.ClientError as e:
                batch_elapsed = time.time() - batch_start_time
                logger.error(f"[SiliconFlowEmbeddingClient.embed_batch] Batch {current_batch} network error after {batch_elapsed:.3f}s: {e}")
                raise EmbeddingError(f"Embedding API network error at batch {current_batch}: {e}")
                
            except EmbeddingError:
                raise
                
            except Exception as e:
                batch_elapsed = time.time() - batch_start_time
                logger.error(f"[SiliconFlowEmbeddingClient.embed_batch] Batch {current_batch} unexpected error after {batch_elapsed:.3f}s: {e}")
                raise EmbeddingError(f"Embedding API error at batch {current_batch}: {e}")
        
        total_elapsed = time.time() - start_time
        logger.info(f"[SiliconFlowEmbeddingClient.embed_batch] Generated {len(all_embeddings)} embeddings in {total_elapsed:.3f}s")
        
        return all_embeddings


class EmbeddingError(Exception):
    """Embedding API 异常"""
    pass

