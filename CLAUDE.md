# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

AI Sales Chatbot — a multi-agent e-commerce system built on the OpenAI Agents SDK (vendored at `openai-agents-python/`). Two FastAPI services (agent + gateway), a React/Shopify frontend, and Elasticsearch/Redis infrastructure.

## Build & Run Commands

### Python Backend

```bash
# Start agent service (port 9876)
./scripts/start_app.sh                # production mode
./scripts/start_app.sh --dev          # auto-reload
./scripts/start_app.sh --dev --local  # auto-reload + agent.env

# Start gateway service (port 8001)
ENV_FILE=gateway.env uvicorn src.gateway.app:app --port 8001 > gateway.log

# Start infrastructure (ES + Redis via Docker)
./scripts/start_services.sh --detach

# Run tests
./scripts/run_tests.sh                # all tests (excludes e2e by default)
./scripts/run_tests.sh --unit         # unit tests only
./scripts/run_tests.sh --integration  # integration tests only
python -m pytest tests/test_foo.py    # single test file
python -m pytest tests/test_foo.py::test_name  # single test

# Run e2e tests (requires running server)
python -m pytest tests/ -m e2e

# Lint
ruff check src/ tests/

# Database migrations (gateway)
alembic -c alembic.ini upgrade head
alembic -c alembic.ini revision --autogenerate -m "description"
```

### Frontend

```bash
cd frontend
npm install
npm run dev            # React Router dev server (port 5173)
npm run dev:shopify    # Shopify CLI tunnel mode
npm run build          # production build → frontend/build/
```

### Deploy

```bash
./deploy.sh test   # deploy to test environment
./deploy.sh prod   # deploy to production
```

## Architecture

### Two FastAPI Services

1. **Agent Service** (`src/api/app.py`, port 9876): Direct agent interaction with SSE streaming, HITL approval, Shopify webhooks
2. **Gateway** (`src/gateway/app.py`, port 8001): JWT auth, Shopify OAuth, chat persistence, SSE forwarding, shop/chatbot management

### Agent System (4 agents)

- **Intent Router** (`src/agent_core/router.py`): Two-stage classifier — regex first (zero-cost), then LLM 3-class (shopping/service/off_topic). Default: shopping.
- **SalesAgent** (`src/agent_core/sales_agent.py`): 6-stage shopping flow (greeting → need_discovery → search → recommend → compare → purchase). Tools: product_search, best_seller, add_to_cart, discount_query, checkout, transfer_to_human
- **ServiceAgent** (`src/agent_core/service_agent.py`): Post-purchase queries. Tools: order_query, shipping_query, return_query, policy_query, knowledge_search, transfer_to_human
- **EventAnalysisAgent** (`src/agent_core/event_analysis_agent.py`): Event-driven analysis that produces a structured action decision (`EventAnalysisOutput`: `should_act`, `action`, `skipped_reason`). **Only decides, never executes.** Tools: `get_customer_interactions`, `get_user_profile`, `get_product_info`, `get_customer_outreach_history` (calls gateway HTTP). Action execution (email via SMTP, site_message via SSE) lives in the gateway.

### Key Patterns

- **Dual inter-agent collaboration**: Handoff (full control transfer for intent switch) + Agent-as-Tool (auxiliary query, caller stays in control)
- **AgentContext** (`src/agent_core/context.py`): Shared Pydantic model flowing through all agents — customer identity, shopping state, order context, shop settings, UI payloads
- **Dynamic instructions**: Agent prompts are function-based, injecting current context (stage, profile, shop settings) at runtime
- **SSE streaming**: 15 event types (text, message, tool_call, tool_result, product_cards, discount_card, review_card, bundle_card, variant_selector, checkout_card, handoff, human_handoff, approval_required, error, done)
- **Guardrails** (`src/agent_core/guardrails.py`): 2 input (prompt injection, PII) + 3 output (no sensitive data, no hallucinated policies, no raw sales numbers)
- **Multi-tenant**: Per-shop ShopifyClient caching, per-shop Elasticsearch indices, shop registry in MySQL

### Important: Package Naming

The project's agent system lives in `src/agent_core/` (renamed from `src/agents/` to avoid shadowing the OpenAI Agents SDK's `agents` package, which is installed in the Python environment). When importing project code, use `src.agent_core.xxx`. The SDK is imported as `agents` directly (e.g., `from agents import Agent, Runner`).

### External Clients (`src/external/`)

- **ShopifyClient**: Storefront API + Admin API (products, cart, checkout, orders)
- **ProductSearchClient**: Elasticsearch hybrid search (BM25 + knn vector + reranking)
- **KnowledgeBaseManager**: Elasticsearch knowledge base with embedding (SiliconFlow BAAI/bge-large-zh-v1.5)
- **Redis**: Session persistence with in-memory fallback
- **SQLite**: Conversation history, user profiles

### Gateway Stack (`src/gateway/`)

- **Routers**: auth (Shopify OAuth), chat (SSE forwarding + persistence), chatbot (settings CRUD), event (event analysis + action execution + SSE push), metrics (real-time SSE + pre-aggregated dashboard)
- **Event analysis flow**: gateway persists event stream → calls agent `/events/analyze` → agent returns `EventAnalysisOutput` → gateway saves action (single source of truth) → low-risk auto-executes (email via SMTP, site_message via `action_broadcaster` SSE) → high-risk stays `pending_approval` for merchant HITL at `/api/events/actions/{id}/approve|reject`
- **Action delivery**: site_message actions push through `action_broadcaster` (per shop + visitor_id) to the visitor's browser SSE at `/api/events/actions/stream`. Email actions deliver via `src/gateway/external/email_sender.py`. Action history exposed at `/api/events/actions/history` (called by the agent's `get_customer_outreach_history` tool via `src/external/gateway_client.py`).
- **Dashboard aggregation**: `/api/metrics/dashboard?shop=...&days=N` returns pre-aggregated `totals` (per event_type) + `trend` (hourly when days==1, daily otherwise). Frontend renders without client-side aggregation.
- **Models** (SQLAlchemy): ChatMessage, Shop, TrackingEvent, EventAnalysis, ActionFeedback
- **Services**: chat_service, chatbot_service, shop_service, agent_client (forwards to agent service)
- **Migrations**: Alembic at `src/gateway/alembic/versions/`

### Frontend (`frontend/`)

React Router v7 + Shopify App Bridge. Routes in `frontend/app/routes/`. Extensions (Shopify app blocks) in `frontend/extensions/`. Shop-specific frontend settings managed through gateway chatbot API.

## Environment

Env files loaded in order: `--local` flag → `agent.env`; otherwise `ENV_FILE` var → `develop.env` → `.env`. Production uses `production.env`. Key variables: `ELASTICSEARCH_URL`, `SILICONFLOW_API_KEY`, `GEMINI_API_KEY`, `SHOPIFY_*`, `REDIS_URL`, `MYSQL_URL`.

Local machine secrets (real API keys / app secrets) belong in `local_secrets.env` at the repo root. It is gitignored and overrides the placeholder values in `agent.env` / `gateway.env.local`; never commit or zip-share it.

## Test Conventions

- pytest with `asyncio_mode = "auto"` — async tests need no markers
- `@pytest.mark.e2e` — requires running server, excluded by default
- `@pytest.mark.integration` — mocked external clients
- Test directory: `tests/`, gateway tests in `tests/gateway/`
- Excluded from test discovery: `openai-agents-python/`, `scripts/`

## Linting

Ruff: target py310, line-length 120, rules E/F/I/W.
