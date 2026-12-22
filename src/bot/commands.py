import re
from collections import deque

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import BotCommand

_COMMAND_RE = re.compile(r"^[a-z0-9_]{1,32}$")
_MAX_COMMANDS = 100


def _description(handler) -> str:
    lines = (handler.callback.__doc__ or "").strip().splitlines()
    text = lines[0].strip() if lines else ""
    if len(text) < 3:
        return "Без описания"
    return text[:256]


def collect_commands(root: Router) -> list[BotCommand]:
    commands: list[BotCommand] = []
    seen: set[str] = set()

    queue = deque([root])
    while queue:
        current = queue.popleft()
        queue.extend(current.sub_routers)

        for handler in current.message.handlers:
            description = _description(handler)
            for filter_obj in handler.filters or []:
                callback = filter_obj.callback
                if not isinstance(callback, Command):
                    continue
                for cmd in callback.commands:
                    if not isinstance(cmd, str):
                        continue
                    name = cmd.lower()
                    if name in seen or not _COMMAND_RE.match(name):
                        continue
                    seen.add(name)
                    commands.append(BotCommand(command=name, description=description))

    return commands[:_MAX_COMMANDS]
