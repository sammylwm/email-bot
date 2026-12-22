from aiogram import Router

from bot.handlers import (
    common,
    skip,
)

router = Router()

router.include_routers(
    skip.router,
    common.router,
)
