from aiogram import F, Router

from bot.settings.config import settings

router = Router()


@router.message(~F.from_user.id.in_([settings.app.owner_id]))
async def skip():
    pass
