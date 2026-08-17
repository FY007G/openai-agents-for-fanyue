"""Gateway FastAPI app — SSE chat forwarding + persistence, Shopify OAuth."""
import asyncio
import logging

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware

from src import config
from src.gateway.middleware.jwt_session import JwtSessionMiddleware
from src.gateway.routers import auth, bridge, chat, chatbot, dashboard, event, human_handoff, metrics, webhook_messenger, webhook_wechat, webhook_wecom, webhook_whatsapp

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - [%(filename)s:%(lineno)d] - %(message)s",
    force=True,
)
logger = logging.getLogger(__name__)

app = FastAPI(title="Gateway v1", version="1.0.0")

# CORS middleware (added before JWT so it runs AFTER JWT in LIFO order —
# OPTIONS preflight gets CORS headers even if JWT would reject the request)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=False,
)

# JWT middleware (whitelist paths skip verification)
app.add_middleware(JwtSessionMiddleware)

# Routers
app.include_router(chat.router, prefix="/api")
app.include_router(auth.router, prefix="/api/auth")
app.include_router(chatbot.router, prefix="/api/chatbot")
app.include_router(dashboard.router, prefix="/api/dashboard")
app.include_router(event.router, prefix="/api/events")
app.include_router(metrics.router, prefix="/api")
app.include_router(human_handoff.router, prefix="/api")
app.include_router(bridge.router)
app.include_router(webhook_messenger.router)
app.include_router(webhook_wechat.router)
app.include_router(webhook_wecom.router)
app.include_router(webhook_whatsapp.router)


@app.get("/health")
async def health():
    return {"status": "ok"}


_gateway_checker_task: asyncio.Task | None = None


async def _run_token_checker() -> None:
    """Periodically check active shops for expiring tokens and refresh them."""
    from src.gateway.database import async_session
    from src.gateway.services import shop_service

    check_interval = getattr(config, "TOKEN_CHECK_INTERVAL", 1800)
    refresh_margin = getattr(config, "TOKEN_REFRESH_MARGIN", 3600)

    while True:
        try:
            await asyncio.sleep(check_interval)
            async with async_session() as db:
                shops = await shop_service.get_active_shops_expiring_soon(db, refresh_margin)
                if not shops:
                    continue
                logger.info("[Gateway] Token checker: %d shop(s) need refresh", len(shops))
                for shop in shops:
                    try:
                        if not shop.refresh_token:
                            logger.warning("[Gateway] Token checker: shop=%s has no refresh_token", shop.name)
                            continue
                        resp = await shop_service.refresh_access_token(shop.name, shop.refresh_token)
                        if resp:
                            access_token = resp.get("access_token", "")
                            scope = resp.get("scope", "")
                            now = int(__import__("time").time())
                            expires_in = resp.get("expires_in")
                            expire_at = (now + expires_in) if expires_in else -1
                            new_refresh = resp.get("refresh_token")
                            await shop_service.upsert_shop(
                                db, name=shop.name,
                                access_token=access_token, scope=scope,
                                refresh_token=new_refresh, expire_at=expire_at,
                            )
                            logger.info("[Gateway] Token checker: refreshed shop=%s", shop.name)
                        else:
                            logger.warning("[Gateway] Token checker: refresh failed for shop=%s", shop.name)
                    except Exception as e:
                        logger.error("[Gateway] Token checker: error for shop=%s: %s", shop.name, e)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error("[Gateway] Token checker loop error: %s", e)


@app.on_event("startup")
async def startup():
    global _gateway_checker_task
    _gateway_checker_task = asyncio.create_task(_run_token_checker(), name="gateway-token-checker")
    interval = getattr(config, "TOKEN_CHECK_INTERVAL", 1800)
    logger.info("[Gateway] Starting up — token checker started (interval=%ds)", interval)


@app.on_event("shutdown")
async def shutdown():
    global _gateway_checker_task
    if _gateway_checker_task is not None:
        _gateway_checker_task.cancel()
        try:
            await _gateway_checker_task
        except asyncio.CancelledError:
            pass
        _gateway_checker_task = None

    from src.gateway.database import engine
    from src.gateway.services.agent_client import close_shared_client
    from src.gateway.services.event_buffer import buffer_manager

    await buffer_manager.flush_all()
    await close_shared_client()
    await engine.dispose()
    logger.info("[Gateway] Shutdown complete")
