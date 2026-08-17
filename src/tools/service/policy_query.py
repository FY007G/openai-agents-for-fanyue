"""policy_query tool — query store policies from Shopify REST API.

Returns cleaned plain text (HTML tags stripped, entities unescaped) so the LLM
can cite specific sections (e.g., "§6 Damages, Defective, or Incorrect Items").
Distinguishes "not configured" from tool errors via explicit signal prefixes.
"""
import html
import logging
import re

from agents import RunContextWrapper, function_tool
from src.agent_core.context import AgentContext
from src.clients import get_shopify_client_async

logger = logging.getLogger(__name__)

POLICY_MAP = {
    "return": "refund-policy",
    "refund": "refund-policy",
    "shipping": "shipping-policy",
    "privacy": "privacy-policy",
    "terms": "terms-of-service",
    "terms_of_service": "terms-of-service",
    "contact": "contact-information",
    "legal": "contact-information",
    "cancellation": "subscription-policy",
    "subscription": "subscription-policy",
    "subscriber": "subscription-policy",
    "purchase_options": "subscription-policy",
    "all": None,
}
# Verified via prod traces: Shopify REST /policies.json returns purchase options
# cancellation policy under handle `subscription-policy` (title often "Cancellations"
# or "Subscription policy"). No GraphQL migration needed.

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t]+")


def _html_to_text(body: str) -> str:
    """Shopify policy body HTML → readable plain text preserving section structure.

    - Strip HTML tags
    - Unescape HTML entities (&amp;, &nbsp;, etc.)
    - Convert <br>, </p>, </h1-6>, </li> to newlines so section headings and
      list items remain on their own lines (lets LLM cite "§6 ...")
    - Collapse runs of spaces/tabs but preserve newlines
    """
    if not body:
        return ""
    # Block-level closing tags → newline
    with_newlines = re.sub(
        r"</(p|div|br|h[1-6]|li|tr|ul|ol)>",
        "\n",
        body,
        flags=re.IGNORECASE,
    )
    # <br> self-closing variants
    with_newlines = re.sub(r"<br\s*/?>", "\n", with_newlines, flags=re.IGNORECASE)
    # Strip remaining tags
    stripped = _TAG_RE.sub("", with_newlines)
    # Unescape entities
    unescaped = html.unescape(stripped)
    # Collapse spaces/tabs (preserve newlines), trim trailing whitespace per line
    lines = [_WS_RE.sub(" ", line).rstrip() for line in unescaped.split("\n")]
    text = "\n".join(lines)
    # Collapse 3+ newlines to 2
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


@function_tool
async def policy_query(
    context: RunContextWrapper[AgentContext],
    policy_type: str = "all",
) -> str:
    """Query store policies (return, shipping, privacy, terms).

    Use this when the user asks about return policies, shipping policies,
    privacy policy, or terms of service. Returns plain text with section
    headings preserved so specific clauses can be cited.

    If the requested policy_type is not configured by the merchant, returns
    a clear "not configured" signal. If the Shopify API call fails, returns
    a message prefixed with "ERROR:" so the caller can distinguish tool
    failure from "not configured".

    Args:
        policy_type: Type of policy — "return", "shipping", "privacy", "terms", or "all".
    """
    client = await get_shopify_client_async(context.context.shop_name)

    try:
        result = await client.get_policies()
    except Exception as e:
        logger.error(f"[policy_query] Shopify API error: {e}")
        return f"ERROR: Unable to query Shopify policies at this time. Detail: {str(e)[:200]}"

    policies = result.get("policies", [])

    if not policies:
        # Shop has no policies configured at all
        return f"Shopify {policy_type} policy is not configured."

    # Filter by requested type
    handle = POLICY_MAP.get(policy_type.lower())
    if handle:
        policies = [p for p in policies if p.get("handle") == handle]

    if not policies:
        # Requested type not configured, but other policies exist
        available = ", ".join(p.get("title", p.get("handle", "?")) for p in result.get("policies", []))
        return f"Shopify {policy_type} policy is not configured. Available policies: {available}"

    parts = []
    for p in policies:
        title = p.get("title", "Policy")
        body = _html_to_text(p.get("body", ""))
        url = p.get("url", "")
        part = f"## {title}\n{body}"
        if url:
            part += f"\n\nFull policy: {url}"
        parts.append(part)

    return "\n\n---\n\n".join(parts)
