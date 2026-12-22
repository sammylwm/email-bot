from aiogram import Router

from bot.handlers import (
    common,
    mail,
    mail_actions,
    mail_add,
    skip,
)

router = Router()

router.include_routers(
    skip.router,
    common.router,
    mail.router,
    mail_add.router,
    mail_actions.router,
)
