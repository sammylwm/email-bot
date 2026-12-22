from aiogram import Router

from bot.handlers import (
    commom,
    skip,
)

router = Router()

router.include_routers(
    skip.router,
    commom.router,
)
