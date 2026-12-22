from aiogram import Dispatcher, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import InputRichMessage, Message

from bot.commands import render_help

router = Router()


@router.message(CommandStart())
async def start(message: Message) -> None:
    """start
    Начать работу с ботом
    """
    await message.answer("Бот запущен.")


@router.message(Command("help"))
async def show_help(ms: Message, dispatcher: Dispatcher) -> None:
    """Справка по командам
    Показывает все команды бота с описаниями и примерами.
    """
    await ms.answer_rich(InputRichMessage(markdown=render_help(dispatcher)))
