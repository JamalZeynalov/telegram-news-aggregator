"""Admin UI through your own bot: command menu + inline buttons.

The bot only talks to the owner (the account the aggregator runs on).
Channel lists come from the user account, so the bot can show every channel
you are subscribed to, even though the bot itself is not a member.
"""

from dataclasses import dataclass
from typing import Awaitable, Callable

from telethon import Button, TelegramClient, events, functions, utils
from telethon.tl.functions.channels import JoinChannelRequest
from telethon.tl.types import BotCommand, BotCommandScopeDefault, Channel, PeerChannel

from storage import Storage, Topic

PAGE = 8
LABEL_MAX = 40

MENU_TEXT = (
    "Що робимо?\n\n"
    "Порада: перешли сюди будь-який пост з каналу, і я запропоную, в яку тему його додати."
)

BOT_COMMANDS = [
    ("menu", "Головне меню"),
    ("add", "Додати канал у тему"),
    ("remove", "Прибрати канал з агрегатора"),
    ("topics", "Теми та їхні канали"),
    ("new", "Нова тема: /new Назва"),
    ("delete", "Видалити тему"),
]


@dataclass
class Deps:
    client: TelegramClient          # user account
    store: Storage
    owner_id: int
    archive_and_mute: Callable[[Channel], Awaitable[None]]
    create_group: Callable[[str, str], Awaitable[int]]


def short(text: str) -> str:
    return text if len(text) <= LABEL_MAX else text[: LABEL_MAX - 1] + "…"


def nav_row(prefix: str, page: int, total: int) -> list:
    row = []
    if page > 0:
        row.append(Button.inline("◀️", f"{prefix}:{page - 1}"))
    if (page + 1) * PAGE < total:
        row.append(Button.inline("▶️", f"{prefix}:{page + 1}"))
    return row


def register(bot: TelegramClient, d: Deps) -> None:
    def is_owner(event) -> bool:
        return event.sender_id == d.owner_id

    def own_chat_ids() -> set[int]:
        """Topic groups and the old control chat: never offered as sources."""
        ids = {t.chat_id for t, _ in d.store.topics()}
        control = d.store.get_setting("control_chat")
        return ids | ({int(control)} if control else set())

    async def channels(routed: bool) -> list:
        """Your channels and groups, routed or unrouted, sorted by title."""
        ids, own = d.store.routed_ids(), own_chat_ids() | d.store.hidden_ids() | d.store.muted_ids()
        result = [
            dlg.entity async for dlg in d.client.iter_dialogs()
            if (dlg.is_channel or dlg.is_group) and dlg.id not in own
            and (dlg.id in ids) == routed
        ]
        return sorted(result, key=lambda c: c.title.casefold())

    def label(chat) -> str:
        is_group = not (isinstance(chat, Channel) and chat.broadcast)
        return short(("💬 " if is_group else "") + chat.title)

    def main_menu():
        return [
            [Button.inline("➕ Додати канал", "add"), Button.inline("➖ Прибрати", "rm:0")],
            [Button.inline("📋 Теми", "topics"), Button.inline("🆕 Нова тема", "new")],
        ]

    def topic_buttons(prefix: str, back: str = "menu"):
        rows = [[Button.inline(f"{t.name} ({n})", f"{prefix}:{t.id}")]
                for t, n in d.store.topics()]
        return rows + [[Button.inline("⬅️ Назад", back)]]

    async def add_channel(topic: Topic, channel_id: int) -> str:
        channel = await d.client.get_entity(channel_id)
        if isinstance(channel, Channel) and channel.left:
            await d.client(JoinChannelRequest(channel))
        d.store.set_route(channel_id, channel.title, topic)
        await d.archive_and_mute(channel)
        return f"✅ {channel.title} → {topic.name}"

    # ---------- screens ----------

    async def show_add_pick_channel(event, topic_id: int, page: int, note: str = ""):
        topic = d.store.topic_by_id(topic_id)
        free = await channels(routed=False)
        chunk = free[page * PAGE:(page + 1) * PAGE]
        rows = [[Button.inline(label(c), f"ac:{topic_id}:{utils.get_peer_id(c)}")]
                for c in chunk]
        nav = nav_row(f"at:{topic_id}", page, len(free))
        if nav:
            rows.append(nav)
        rows.append([Button.inline("⬅️ Теми", "add"), Button.inline("🏠 Меню", "menu")])
        head = f"{note}\n\n" if note else ""
        if not free:
            text = head + "Усі твої канали й чати вже розподілені."
        else:
            text = head + f"Тема «{topic.name}». Обери канал або чат 💬 ({len(free)} нерозподілених):"
        await event.edit(text, buttons=rows)

    async def show_remove(event, page: int, note: str = ""):
        routed = d.store.channel_rows()
        chunk = routed[page * PAGE:(page + 1) * PAGE]
        rows = [[Button.inline(short(f"{title} · {topic}"), f"rc:{cid}")]
                for cid, title, topic in chunk]
        nav = nav_row("rm", page, len(routed))
        if nav:
            rows.append(nav)
        rows.append([Button.inline("🏠 Меню", "menu")])
        head = f"{note}\n\n" if note else ""
        text = head + ("Що прибрати з агрегатора?" if routed else "В агрегаторі ще немає каналів.")
        await event.edit(text, buttons=rows)

    async def show_topic(event, topic_id: int):
        topic = d.store.topic_by_id(topic_id)
        rows = d.store.channels(topic)
        body = "\n".join(f"• {title}" for title, _ in rows) or "Каналів ще немає."
        await event.edit(
            f"Тема «{topic.name}»:\n{body}",
            buttons=[
                [Button.inline("➕ Додати сюди", f"at:{topic_id}:0")],
                [Button.inline("🗑 Видалити тему", f"del:{topic_id}")],
                [Button.inline("⬅️ Теми", "topics")],
            ],
        )

    # ---------- callbacks ----------

    @bot.on(events.CallbackQuery(func=is_owner))
    async def on_button(event):
        await event.answer()
        data = event.data.decode()
        parts = data.split(":")
        kind = parts[0]

        if kind == "menu":
            await event.edit(MENU_TEXT, buttons=main_menu())
        elif kind == "add":
            if not d.store.topics():
                return await event.edit("Спершу створи тему: /new Назва", buttons=main_menu())
            await event.edit("В яку тему додати канал?", buttons=topic_buttons("at"))
        elif kind == "at":                                   # at:<topic>[:<page>]
            await show_add_pick_channel(event, int(parts[1]), int(parts[2]) if len(parts) > 2 else 0)
        elif kind == "ac":                                   # ac:<topic>:<channel>
            topic = d.store.topic_by_id(int(parts[1]))
            note = await add_channel(topic, int(parts[2]))
            await show_add_pick_channel(event, topic.id, 0, note)
        elif kind == "fw":                                   # fw:<topic>:<channel>, from a forward
            topic = d.store.topic_by_id(int(parts[1]))
            await event.edit(await add_channel(topic, int(parts[2])), buttons=main_menu())
        elif kind == "rm":                                   # rm:<page>
            await show_remove(event, int(parts[1]))
        elif kind == "rc":                                   # rc:<channel>
            d.store.remove_route(int(parts[1]))
            await show_remove(event, 0, "🗑 Прибрано. Канал лишився в архіві, просто не пересилається.")
        elif kind == "topics":
            if not d.store.topics():
                return await event.edit("Тем ще немає. Створи: /new Назва", buttons=main_menu())
            await event.edit("Теми:", buttons=topic_buttons("tp"))
        elif kind == "tp":
            await show_topic(event, int(parts[1]))
        elif kind == "del":
            topic = d.store.topic_by_id(int(parts[1]))
            await event.edit(
                f"Видалити тему «{topic.name}»? Її канали перестануть пересилатись. "
                "Сама група в Telegram лишиться.",
                buttons=[[Button.inline("Так, видалити", f"delok:{topic.id}"),
                          Button.inline("Скасувати", f"tp:{topic.id}")]],
            )
        elif kind == "delok":
            topic = d.store.topic_by_id(int(parts[1]))
            d.store.delete_topic(topic)
            await event.edit(f"🗑 Тему «{topic.name}» видалено.", buttons=main_menu())
        elif kind == "new":
            await event.edit("Напиши: /new Назва\nНаприклад: /new Спорт", buttons=main_menu())

    # ---------- messages ----------

    def owner_private(event) -> bool:
        return event.is_private and is_owner(event)

    @bot.on(events.NewMessage(func=owner_private))
    async def on_message(event):
        msg = event.message
        fwd = msg.fwd_from
        if fwd and isinstance(fwd.from_id, PeerChannel):     # forwarded post → pick topic
            channel_id = utils.get_peer_id(fwd.from_id)
            current = d.store.route(channel_id)
            title = (await d.client.get_entity(fwd.from_id)).title
            text = f"Канал «{title}»"
            text += f" зараз у темі «{current.name}». Перенести?" if current else ". В яку тему додати?"
            rows = [[Button.inline(t.name, f"fw:{t.id}:{channel_id}")] for t, _ in d.store.topics()]
            return await event.reply(text, buttons=rows or None)

        text = msg.raw_text.strip()
        cmd = text.split()[0][1:].split("@")[0].lower() if text.startswith("/") else ""
        arg = text.split(maxsplit=1)[1].strip() if len(text.split(maxsplit=1)) > 1 else ""

        if cmd in ("", "start", "menu", "help"):
            await event.reply(MENU_TEXT, buttons=main_menu())
        elif cmd == "add":
            if not d.store.topics():
                return await event.reply("Спершу створи тему: /new Назва")
            await event.reply("В яку тему додати канал?", buttons=topic_buttons("at"))
        elif cmd == "remove":
            routed = d.store.channel_rows()
            if not routed:
                return await event.reply("В агрегаторі ще немає каналів.", buttons=main_menu())
            placeholder = await event.reply("…")
            await show_remove(placeholder, 0)
        elif cmd == "topics":
            await event.reply("Теми:", buttons=topic_buttons("tp"))
        elif cmd == "delete":
            await event.reply("Яку тему видалити?", buttons=topic_buttons("del"))
        elif cmd == "new":
            if not arg:
                return await event.reply("Напиши назву: /new Спорт")
            if d.store.topic(arg):
                return await event.reply(f"Тема «{arg}» вже існує.")
            chat_id = await d.create_group(arg, f"Агрегатор новин: {arg}")
            topic = d.store.add_topic(arg, chat_id)
            await event.reply(
                f"✅ Створено групу «{arg}».",
                buttons=[[Button.inline("➕ Додати канали", f"at:{topic.id}:0")]],
            )
        else:
            await event.reply("Не знаю такої команди.", buttons=main_menu())


async def set_commands(bot: TelegramClient) -> None:
    await bot(functions.bots.SetBotCommandsRequest(
        scope=BotCommandScopeDefault(),
        lang_code="",
        commands=[BotCommand(command=c, description=desc) for c, desc in BOT_COMMANDS],
    ))
