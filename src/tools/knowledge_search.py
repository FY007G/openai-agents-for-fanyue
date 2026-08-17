"""knowledge_search tool — search merchant-uploaded knowledge base via hybrid search."""
import logging

from agents import RunContextWrapper, function_tool
from src.agent_core.context import AgentContext
from src.clients import get_knowledge_base_manager

logger = logging.getLogger(__name__)


@function_tool
async def knowledge_search(
    context: RunContextWrapper[AgentContext],
    query: str,
    top_k: int = 5,
) -> str:
    """Search the merchant's knowledge base for product documentation OR business SOPs.

    Use this for:
    - Product specs, manuals, troubleshooting, warranty details
    - Merchant-defined business SOPs: return/refund procedures, damage handling,
      shipping exceptions, cancellation rules, exchange workflows
    - Any policy-like question — ALWAYS call this in parallel with policy_query
      (same turn). The merchant may have uploaded a more specific SOP than what's
      configured in Shopify, OR may not have configured Shopify policy at all.

    Args:
        query: Search query. For policy questions, include the policy type
               (e.g., "return refund damaged package procedure").
        top_k: Number of results to return (default 5).
    """
    manager = get_knowledge_base_manager()
    shop_name = context.context.shop_name or ""
    if not shop_name:
        logger.error("[knowledge_search] shop_name is empty — context not injected")
        return "Unable to search knowledge base: shop_name is required."

    try:
        results = await manager.bilingual_hybrid_search(
            shop_name=shop_name,
            query=query,
            top_k=top_k,
        )

        # Optional rerank for better relevance
        if manager.rerank_client and results:
            results = await manager.rerank_results(
                query=query,
                candidates=results,
                top_n=top_k,
            )

        if not results:
            return "No knowledge base results found for your question. I don't have that specific information — please contact the store directly."

        parts = []
        for r in results:
            content = r.get("content", "")
            parent = r.get("parent_chunk", "")
            file_name = r.get("file_name", "")
            score = r.get("score", 0)
            relevance = r.get("relevance_score")  # from rerank

            # Put file_name first — it's the key signal for Layer 2 (read_knowledge_document)
            part = ""
            if file_name:
                part += f"Source file: {file_name}"
            if relevance is not None:
                part += f" | Relevance: {relevance:.4f}"
            part += f"\nContent: {content}"
            if parent:
                part += f"\nParent context: {parent}"
            parts.append(part)

        return "Knowledge base results:\n\n" + "\n---\n".join(parts)
    except Exception as e:
        logger.error(f"[knowledge_search] Error: {e}")
        return f"Unable to search knowledge base at this time. Error: {str(e)[:200]}"
