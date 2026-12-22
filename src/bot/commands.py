import re
from collections import deque
from collections.abc import Iterator
from inspect import cleandoc

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import BotCommand

_COMMAND_RE = re.compile(r"^[a-z0-9_]{1,32}$")
_MAX_COMMANDS = 100


def _command_docs(root: Router) -> Iterator[tuple[tuple[str, ...], str, str]]:
    queue = deque([root])
    while queue:
        current = queue.popleft()
        queue.extend(current.sub_routers)

        for handler in current.message.handlers:
            for filter_obj in handler.filters or []:
                callback = filter_obj.callback
                if not isinstance(callback, Command):
                    continue
                names = tuple(
                    cmd.lower()
                    for cmd in callback.commands
                    if isinstance(cmd, str) and _COMMAND_RE.fullmatch(cmd.lower())
                )
                if names:
                    doc = cleandoc(handler.callback.__doc__ or "")
                    summary, _, details = doc.partition("\n")
                    if len(summary) < 3:
                        summary = "Без описания"
                    yield names, summary[:256], details.strip() or summary


def collect_commands(root: Router) -> list[BotCommand]:
    commands: dict[str, BotCommand] = {}
    for names, summary, _ in _command_docs(root):
        for name in names:
            if name not in commands:
                commands[name] = BotCommand(command=name, description=summary)
    return list(commands.values())[:_MAX_COMMANDS]


def render_help(root: Router) -> str:
    sections: dict[str, list[str]] = {}
    for names, _, details in _command_docs(root):
        title = ", ".join(f"/{name}" for name in names)
        descriptions = sections.setdefault(title, [])
        if details not in descriptions:
            descriptions.append(details)

    return "# Команды бота\n\n" + "\n\n".join(
        f"{title}\n{' '.join(descriptions)}" for title, descriptions in sections.items()
    )
