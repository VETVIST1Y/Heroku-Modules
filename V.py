# meta developer: @id7754033211
# scope: heroku_only

from .. import loader, utils

import asyncio
import html

from telethon.tl.types import User


BANNER_URL = "https://i.ibb.co/qMXPnjB7/IMG-5062.jpg"


@loader.tds
class VMod(loader.Module):
    """Информация о пользователе + автоудаление сообщений в выбранных ЛС"""

    strings = {
        "name": "V",
        "not_found": "❌ <b>Не удалось найти пользователя.</b>",
        "enabled": '<tg-emoji emoji-id="5258077595748030166">💤</tg-emoji> <b>Автоудаление включено.</b>\nНовые сообщения этого собеседника будут удаляться.',
        "disabled": '<tg-emoji emoji-id="5258121851091043775">🦖</tg-emoji> <b>Автоудаление выключено.</b>\nНовые сообщения снова будут оставаться в чате.',
        "pm_only": '<tg-emoji emoji-id="5253864872780769235">❗️</tg-emoji> <b>Команда работает только в личных сообщениях.</b>',
        "already_enabled": '<tg-emoji emoji-id="5253690110561494560">🔇</tg-emoji> <b>Автоудаление уже включено для этого ЛС.</b>',
        "already_disabled": '<tg-emoji emoji-id="5255772095958229697">🤚</tg-emoji> <b>Автоудаление уже выключено для этого ЛС.</b>',
        "list_empty": '<tg-emoji emoji-id="5352896944496728039">📭</tg-emoji> <b>Список пуст.</b>',
        "list_title": '<tg-emoji emoji-id="5253690110561494560">🔇</tg-emoji> <b>ЛС с включённым автоудалением:</b>\n\n{}',
    }

    def __init__(self):
        self.config = loader.ModuleConfig()

    async def client_ready(self, client, db):
        self._client = client
        self._db = db
        saved = self.get("muted_users", [])
        self._muted_users = set(int(x) for x in saved)

    # ===== VINFO (оставлено без изменений по логике и оформлению) =====

    async def _delete_later(self, obj, delay: int = 60):
        await asyncio.sleep(delay)
        try:
            await obj.delete()
        except Exception:
            pass

    async def _resolve_user(self, message):
        reply = await message.get_reply_message()

        if reply:
            sender = await reply.get_sender()
            if isinstance(sender, User):
                return sender

        args = utils.get_args_raw(message).strip()

        if args:
            try:
                target = int(args) if args.lstrip("-").isdigit() else args
                entity = await self._client.get_entity(target)
                if isinstance(entity, User):
                    return entity
            except Exception:
                return None

        if message.is_private:
            try:
                entity = await message.get_chat()
                if isinstance(entity, User):
                    return entity
            except Exception:
                pass

        return await self._client.get_me()

    @loader.command(
        ru_doc=(
            "показать информацию о пользователе"
        )
    )
    async def vinfocmd(self, message):
        user = await self._resolve_user(message)

        if not user:
            result = await utils.answer(message, self.strings("not_found"))
            if isinstance(result, list):
                result = result[0]
            asyncio.create_task(self._delete_later(result))
            return

        first_name = html.escape(user.first_name or "Не указано")
        last_name = html.escape(user.last_name or "Не указана")
        username = (
            f"@{html.escape(user.username)}"
            if user.username
            else "Отсутствует"
        )

        profile_url = (
            f"https://t.me/{user.username}"
            if user.username
            else f"tg://user?id={user.id}"
        )

        text = (
            " <b>Информация о пользователе</b>\n\n"
            f"▫️ <b>Имя:</b> <code>{first_name}</code>\n"
            f"▫️ <b>Фамилия:</b> <code>{last_name}</code>\n"
            f"▫️ <b>Username:</b> <code>{username}</code>\n"
            f"▫️ <b>ID:</b> <code>{user.id}</code>"
        )

        form = await self.inline.form(
            text=text,
            message=message,
            photo=BANNER_URL,
            reply_markup=(
        [
            {
                "text": "✉️ Написать в ЛС",
                "url": profile_url,
            }
        ]
        if user.username
        else None
    ),
        )

        asyncio.create_task(self._delete_later(form, 60))

    # ===== VPMUTE =====

    def _save(self):
        self.set("muted_users", list(self._muted_users))

    async def _get_private_peer_id(self, message):
        if not message.is_private:
            return None

        try:
            entity = await message.get_chat()
            return int(entity.id)
        except Exception:
            try:
                return int(message.chat_id)
            except Exception:
                return None

    @loader.command()
    async def vmutecmd(self, message):
        """Включить автоудаление новых сообщений в текущем ЛС"""
        peer_id = await self._get_private_peer_id(message)
        if peer_id is None:
            await utils.answer(message, self.strings("pm_only"))
            return

        if peer_id in self._muted_users:
            await utils.answer(message, self.strings("already_enabled"))
            return

        self._muted_users.add(peer_id)
        self._save()

        try:
            await message.delete()
        except Exception:
            pass

    @loader.command()
    async def vunmutecmd(self, message):
        """Выключить автоудаление новых сообщений в текущем ЛС"""
        peer_id = await self._get_private_peer_id(message)
        if peer_id is None:
            await utils.answer(message, self.strings("pm_only"))
            return

        if peer_id not in self._muted_users:
            await utils.answer(message, self.strings("already_disabled"))
            return

        self._muted_users.discard(peer_id)
        self._save()

        try:
            await message.delete()
        except Exception:
            pass

    @loader.command()
    async def vmutelistcmd(self, message):
        """Показать список ЛС с включённым автоудалением"""
        if not self._muted_users:
            await utils.answer(message, self.strings("list_empty"))
            return

        rows = []
        for user_id in sorted(self._muted_users):
            try:
                entity = await self._client.get_entity(user_id)
                name = utils.escape_html(getattr(entity, "first_name", None) or getattr(entity, "title", None) or str(user_id))
                username = getattr(entity, "username", None)
                if username:
                    rows.append(f"• <b>{name}</b> — @{utils.escape_html(username)} <code>{user_id}</code>")
                else:
                    rows.append(f"• <b>{name}</b> — <code>{user_id}</code>")
            except Exception:
                rows.append(f"• <code>{user_id}</code>")

        await utils.answer(message, self.strings("list_title").format("\n".join(rows)))

    @loader.watcher("only_messages", "incoming")
    async def watcher(self, message):
        if not getattr(message, "is_private", False):
            return

        if getattr(message, "out", False):
            return

        sender_id = getattr(message, "sender_id", None)
        if sender_id is None:
            return

        if int(sender_id) not in self._muted_users:
            return

        try:
            await message.delete(revoke=True)
        except TypeError:
            try:
                await message.delete()
            except Exception:
                pass
        except Exception:
            pass
