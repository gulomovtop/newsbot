"""Aiogram router registration package."""

from bot.handlers import channels, menu, new_post, queue, sources

all_routers = (
    menu.router,
    channels.router,
    sources.router,
    queue.router,
    new_post.router,
)

__all__ = ["all_routers", "channels", "menu", "new_post", "queue", "sources"]
