"""Pydantic schemas for auth routes."""

from pydantic import BaseModel


class AuthBeginRequest(BaseModel):
    session_token: str


class AuthBeginResponse(BaseModel):
    status: str
    shop_name: str
    is_new_install: bool = False


class UninstallRequest(BaseModel):
    shop_name: str


class SaveTokenRequest(BaseModel):
    shop_name: str
    access_token: str
    scope: str = ""


class RefreshTokenRequest(BaseModel):
    shop_name: str


class RefreshTokenResponse(BaseModel):
    status: str        # "ok" | "need_oauth" | "permanent" | "error"
    shop_name: str
    access_token: str = ""
    expire_at: int | None = None
