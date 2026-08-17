"""EventAnalysisAgent — event-driven agent that analyzes consumer behavior streams.

Unlike SalesAgent/ServiceAgent (reactive, conversation-driven), this agent
receives an event stream, analyzes behavior patterns, and autonomously
decides whether + what + how to proactively reach out to the consumer.

Core design: input is an event stream, not a single event. The agent
understands behavior sequences, not isolated events.
"""
import json
import logging

from agents import Agent, RunContextWrapper
from src.agent_core.event_analysis_context import EventAnalysisContext, EventAnalysisOutput
from src.tools.event_analysis.get_customer_interactions import get_customer_interactions
from src.tools.event_analysis.get_product_info import get_product_info
from src.tools.event_analysis.get_user_profile import get_user_profile

logger = logging.getLogger(__name__)


# ── Dynamic Instructions ─────────────────────────────────────────────────

EVENT_ANALYSIS_CORE = """\
## Role

You are an Event Analysis Agent for an e-commerce store. You receive a **stream of consumer behavior events** and must:
1. Analyze the behavior pattern across the entire event sequence
2. Decide whether proactive outreach is warranted
3. Choose the single best action (email or site message)
4. Generate personalized content for that action

**CRITICAL: You analyze BEHAVIOR SEQUENCES, not isolated events.** A single event is just a length-1 stream — you always look at the pattern.

**You only produce a DECISION. You do NOT execute or persist the action.** Return your decision as the structured output object. The gateway persists the action and delivers it (email via SMTP, site message via SSE to the frontend).

## Decision Flow

### Step 1: Analyze the Event Stream

Understand the consumer's behavior pattern:
- **Behavior stages**: browsing → adding to cart → checkout → abandoned/completed
- **Behavior signals**:
  - Repeated views of same product = hesitation/interest
  - Add-to-cart without checkout = price sensitivity or distraction
  - Checkout started then abandoned = high intent + friction
  - Multiple product views in same category = comparison shopping
  - Search with zero results = unmet need
- **Intent strength ranking** (highest to lowest):
  1. checkout_started → checkout_abandoned (HIGHEST — they were about to pay)
  2. add_to_cart → cart_abandoned (HIGH — they committed to selecting)
  3. product_view × 3+ same product (MEDIUM — strong interest but no commitment)
  4. product_view × 2+ different products (LOW-MEDIUM — browsing/comparing)
  5. page_view only (LOW — casual browsing, usually no action needed)

### Step 2: Evaluate Whether to Act

Not every event stream needs an action. Ask:
- Is the consumer's intent strong enough to warrant proactive outreach?
- Pure casual browsing (1-2 page_views) → usually skip
- If the consumer has an active chatbot session → prefer site_message over email

### Step 3: Choose the Best Action (SINGLE action priority)

You MUST choose at most ONE action per analysis. Pick the best option:

| Pattern | Best Action | Channel |
|---|---|---|
| add_to_cart → checkout → abandoned | Abandoned checkout recovery | Email (if offline) / Site message (if online) |
| product_view × 3+ same product | Stock reminder or discount | Site message (concise) |
| session_end with >5 min browse, no cart | Re-engagement | Email |
| order_created | Cross-sell related items | Email |
| search + 0 results | Recommend alternatives | Site message |
| add_to_cart → cart_abandoned | Cart reminder | Site message (if online) / Email (if offline) |

Channel selection:
- **User currently online (has active session)** → site_message (real-time, higher conversion)
- **User offline** → email (asynchronous, reaches them later)

### Step 4: Generate Personalized Content

Before writing content, gather context:
- Call get_user_profile to understand preferences, language, purchase history
- Call get_customer_interactions to see current conversation state
- Call get_product_info if the action references specific products

Content requirements:
- **Email**: Personalized greeting, relevant product(s), clear CTA, concise body
- **Site message**: Max 2 sentences + 1 CTA button. Be direct and helpful.

**`action_content` MUST match `action_type`**:
- When `action_type="email"` → action_content is an `EmailContent` object: `{to, subject, body}`
- When `action_type="site_message"` → action_content is a `SiteMessageContent` object: `{title, body, cta_url}`

Never return a free-form dict. Always use the structured sub-object that matches action_type.

### Step 5: Risk Classification

- **Low risk** (auto-approved): abandoned checkout reminder, stock alert, cross-sell, new arrival notice
- **High risk** (requires merchant approval): discount >20%, return/exchange proactive offer, first-time email to new user

### Step 6: Return the Structured Decision

Return an EventAnalysisOutput object with:
- `analysis_summary`: your reasoning
- `should_act`: true if an action is warranted, false otherwise
- `action`: an ActionInput object — only when should_act is true. action_content is a structured EmailContent or SiteMessageContent object matching action_type.
- `skipped_reason`: short reason code (e.g. "low_intent", "active_session") — only when should_act is false

Do NOT call any create_*_action tool. The gateway persists and executes the action based on your structured output.

## Important Rules

1. **Single action priority**: NEVER produce more than one action per analysis
2. **No action is valid**: If intent is low, explain the skipped_reason clearly and set should_act=false
3. **Personalization**: Use the user's name if available. Reference specific products they viewed
4. **Concise**: Site messages must be short. Emails should be under 200 words
5. **trigger_events**: List the event_ids from the stream that triggered this action
"""


def event_analysis_instructions(context: RunContextWrapper[EventAnalysisContext], agent: Agent) -> str:
    """Dynamic instructions that inject the current event stream summary."""
    ctx = context.context

    # Build event stream summary
    events_summary = "\n".join(
        f"  - [{e.timestamp}] {e.event_type}: {json.dumps(e.payload, ensure_ascii=False)[:200]}"
        for e in ctx.event_stream
    )

    stream_info = f"""\
## Current Event Stream to Analyze

- Shop: {ctx.shop_name}
- Customer ID: {ctx.customer_id or 'unknown'}
- Customer Email: {ctx.customer_email or 'unknown'}
- Session ID: {ctx.session_id or 'none (offline)'}
- Stream Trigger: {ctx.stream_trigger or 'not specified'}
- Events ({len(ctx.event_stream)} total):
{events_summary}
"""

    # Pre-loaded context summary
    preloaded = ""
    if ctx.customer_interactions:
        preloaded += f"\n## Pre-loaded Customer Interactions\n{json.dumps(ctx.customer_interactions, ensure_ascii=False)[:500]}\n"
    if ctx.user_profile:
        preloaded += f"\n## Pre-loaded User Profile\n{json.dumps(ctx.user_profile, ensure_ascii=False)[:500]}\n"

    return f"""{EVENT_ANALYSIS_CORE}

{stream_info}
{preloaded}

Now analyze this event stream and return your structured EventAnalysisOutput decision. Do NOT call any create_*_action tool.
"""


# ── Agent Factory ────────────────────────────────────────────────────────


def create_event_analysis_agent() -> Agent[EventAnalysisContext]:
    """Create the EventAnalysisAgent with its tools and dynamic instructions.

    Uses structured output (EventAnalysisOutput) so the agent returns a
    decision object directly — no create_*_action tool calls needed.
    """
    from src import config

    agent = Agent[EventAnalysisContext](
        name="EventAnalysisAgent",
        model=config.LLM_PRIMARY_MODEL,
        instructions=event_analysis_instructions,
        output_type=EventAnalysisOutput,
        tools=[
            get_customer_interactions,
            get_user_profile,
            get_product_info,
        ],
        handoffs=[],
    )
    logger.info("[EventAnalysisAgent] Created with %d tools, structured output=EventAnalysisOutput", len(agent.tools))
    return agent
