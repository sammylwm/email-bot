import os
from unittest import TestCase
from unittest.mock import patch

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommandScopeChat

from bot.__main__ import main
from bot.commands import collect_commands
from bot.handlers import router
from bot.settings.config import Settings


class BotTests(TestCase):
    def test_command_menu(self) -> None:
        commands = collect_commands(router)
        names = [command.command for command in commands]
        self.assertIn("start", names)
        self.assertEqual(len(names), len(set(names)))
        for command in commands:
            self.assertTrue(command.description.strip())

    def test_owner_menu_on_startup(self) -> None:
        with (
            patch("sys.argv", ["email-bot"]),
            patch.dict(
                os.environ,
                APP__APP__TOKEN="123:test",
                APP__APP__OWNER_ID="42",
                APP__DATABASE__URL="postgresql+asyncpg://localhost/test",
            ),
            patch("bot.__main__.settings", new_callable=Settings),
            patch.object(Bot, "set_my_commands") as menu,
            patch.object(Dispatcher, "start_polling") as polling,
        ):
            main()

        menu.assert_awaited_once_with(
            collect_commands(router), scope=BotCommandScopeChat(chat_id=42)
        )
        polling.assert_awaited_once()

    def test_mail_mode(self) -> None:
        with (
            patch("sys.argv", ["email-bot", "--mail"]),
            patch("bot.__main__.MailClient", autospec=True) as client,
        ):
            mail = client.return_value
            mail.__aenter__.return_value = mail
            mail.unseen.return_value = []
            with patch("builtins.print"):
                main()

        mail.select.assert_awaited_once_with()
        mail.unseen.assert_awaited_once_with()
        mail.listen.assert_called_once_with()
