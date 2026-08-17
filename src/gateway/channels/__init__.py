"""Merchant channel adapter registry.

Add a new channel (Instagram / Messenger / WeChat) by implementing
ChannelAdapter and registering it here — the bridge service and webhooks
only ever talk to the registry, never to a concrete adapter.
"""
from src.gateway.channels.base import ChannelAdapter, InboundMessage
from src.gateway.channels.whatsapp import WhatsAppChannelAdapter
from src.gateway.channels.messenger import MessengerChannelAdapter
from src.gateway.channels.wechat import WeChatChannelAdapter
from src.gateway.channels.wecom import WeComChannelAdapter

REGISTRY: dict[str, ChannelAdapter] = {}


def register(adapter: ChannelAdapter) -> None:
    REGISTRY[adapter.channel] = adapter


def get_adapter(channel: str) -> ChannelAdapter | None:
    return REGISTRY.get(channel)


register(WhatsAppChannelAdapter())
register(MessengerChannelAdapter())
register(WeChatChannelAdapter())
register(WeComChannelAdapter())

__all__ = ["ChannelAdapter", "InboundMessage", "REGISTRY", "get_adapter", "register"]
