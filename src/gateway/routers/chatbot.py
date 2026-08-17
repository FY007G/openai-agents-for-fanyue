"""Chatbot setting routes — read/write chatbot_settings table."""
import logging

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from src.gateway.database import get_db
from src.gateway.schemas.chatbot import ChatbotSettingIn, ChatbotSettingOut
from src.gateway.services import chatbot_service

logger = logging.getLogger(__name__)
router = APIRouter(tags=["chatbot"])


@router.get("/setting", response_model=ChatbotSettingOut)
async def get_setting(request: Request, db: AsyncSession = Depends(get_db)):
    shop_name = request.state.shop_name
    setting = await chatbot_service.get_setting(db, shop_name)
    if not setting:
        return ChatbotSettingOut()
    return chatbot_service.setting_to_out(setting)


@router.post("/setting", response_model=ChatbotSettingOut)
async def save_setting(
    data: ChatbotSettingIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    shop_name = request.state.shop_name
    setting = await chatbot_service.upsert_setting(db, shop_name, data.model_dump(exclude_none=True))
    return chatbot_service.setting_to_out(setting)
