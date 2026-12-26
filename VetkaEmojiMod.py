# meta developer: @dima_vetvistiy
# meta banner: https://i.ibb.co/LzxQnw6b/50-F38-A00-583-B-4907-A5-E6-8-E320-E71-C9-C9.png
# scope: heroku_only
# VetkaEmoji — public module for Heroku Userbot.
# No additional dependencies or background tasks.

import asyncio
import io
import re
import unicodedata
from html import escape

from herokutl.tl.functions.messages import GetStickerSetRequest
from herokutl.tl.types import (
    InputStickerSetShortName,
    DocumentAttributeCustomEmoji,
    MessageEntityCustomEmoji,
)
from .. import loader, utils

__version__ = (1, 0, 1)


@loader.tds
class VetkaEmojiMod(loader.Module):
    """Импорт, поиск и экспорт анимированных и статических Telegram-эмодзи."""

    strings = {"name": "VetkaEmoji"}
    PAGE = 20
    MAX_ITEMS = 10000
    PACK_RE = re.compile(r"(?:https?://)?(?:t\.me|telegram\.me)/addemoji/([A-Za-z0-9_]{1,64})/?(?:\?[^\s]*)?", re.I)
    ICONS = {
        "ok": ("5427009714745517609", "✅"),
        "error": ("5465665476971471368", "❌"),
        "folder": ("5431721976769027887", "📂"),
        "file": ("5433653135799228968", "📁"),
        "search": ("5188217332748527444", "🔍"),
        "art": ("5431456208487716895", "🎨"),
        "help": ("5226512880362332956", "📖"),
        "wait": ("5451732530048802485", "⏳"),
        "brand": ("5445149053853637789", "🕷"),
    }
    ALIASES = {
        "огонь": "🔥", "молния": "⚡", "успех": "✅", "галочка": "✅",
        "ошибка": "❌", "поиск": "🔍", "папка": "📂", "файл": "📁",
        "сердце": "❤", "робот": "🤖", "корона": "👑", "паук": "🕷",
        "загрузка": "⏳", "ожидание": "⏳", "ракета": "🚀", "алмаз": "💎",
        "звезда": "⭐", "настройки": "⚙", "часы": "🕓", "музыка": "🎵",
    }

    @staticmethod
    def _tag(item):
        return f'<tg-emoji emoji-id="{item["id"]}">{escape(item["alt"])}</tg-emoji>'

    @classmethod
    def _icon(cls, key):
        ident, alt = cls.ICONS[key]
        return cls._tag({"id": ident, "alt": alt})

    async def _answer(self, message, key, text):
        return await utils.answer(message, f"{self._icon(key)} {text}")

    async def _error(self, message, text):
        return await self._answer(message, "error", escape(text))

    @staticmethod
    def _category(value):
        value = value.strip().lower()
        if not re.fullmatch(r"[\w-]{1,40}", value) or value == "all":
            raise ValueError("Категория: 1–40 букв, цифр, дефисов или подчёркиваний; не all.")
        return value

    def _collection(self):
        # Same class and storage key as v1.0: no migration or reset needed.
        return self.get("collection", {})

    def _save(self, category, items):
        data = dict(self._collection())
        old = dict(data.get(category, {}))
        before = len(old)
        for item in items:
            ident = str(item["id"])
            if ident in old and item["kind"] == "unknown":
                continue
            old[ident] = item
        data[category] = old
        if sum(len(group) for group in data.values()) > self.MAX_ITEMS:
            raise ValueError("Лимит: 10 000 записей. Экспортируй и очисти ненужную категорию.")
        self.set("collection", data)
        return len(old) - before, len(old)

    def _select(self, category):
        data = self._collection()
        if category == "all":
            unique = {}
            for group in data.values():
                for ident, item in group.items():
                    if ident not in unique or item["kind"] != "unknown":
                        unique[ident] = item
            return list(unique.values())
        return list(data.get(category, {}).values())

    @staticmethod
    def _from_message(message):
        if not message:
            return []
        return [dict(id=str(ent.document_id), alt=text or "🙂", kind="unknown", pack="")
                for ent, text in message.get_entities_text()
                if isinstance(ent, MessageEntityCustomEmoji)]

    @staticmethod
    def _kind(doc):
        mime = getattr(doc, "mime_type", "") or ""
        return {"application/x-tgsticker": "animated", "video/webm": "video"}.get(
            mime, "static" if mime.startswith("image/") else "unknown")

    @staticmethod
    async def _file(message, name, contents, caption):
        file = io.BytesIO(contents.encode("utf-8"))
        file.name = name
        await message.respond(file=file, message=caption, parse_mode=None)

    async def _export(self, message, items, name):
        if not items:
            return await self._error(message, "Нет эмодзи для экспорта.")
        lines = ["VetkaEmoji | HTML для Heroku", f"Записей: {len(items)}", ""]
        for i, item in enumerate(items, 1):
            lines += [f'{i}. {item["kind"]} | {item["pack"] or "из сообщения"}', self._tag(item), ""]
        await self._file(message, f"VetkaEmoji_{name}.txt", "\n".join(lines), f"VetkaEmoji • {len(items)} эмодзи")
        await self._answer(message, "ok", "<b>HTML-коды выгружены в TXT.</b>")

    def _help(self):
        prefix = escape(self.get_prefix()) if hasattr(self, "get_prefix") else "."
        return (
            f"<b>VetkaEmoji v{'.'.join(map(str, __version__))} | Инструкция</b>\n\n"
            "Импортируй целые emoji-паки и получай HTML для оформления модулей.\n\n"
            f"{self._icon('folder')} <b>Быстрый старт</b>\n"
            f"<code>{prefix}vemojipack https://t.me/addemoji/RestrictedEmoji</code>\n"
            f"<code>{prefix}vemojilist</code>\n"
            f"<code>{prefix}vemojipreview all 1</code>\n"
            f"<code>{prefix}vemojihtml all</code>\n\n"
            f"{self._icon('brand')} <b>Все команды</b>\n"
            f"<code>{prefix}vemojihelp</code> — инструкция\n"
            f"<code>{prefix}vemojipack [категория] ссылка</code> — импорт до 5 паков\n"
            f"<code>{prefix}vemoji</code> — HTML эмодзи из сообщения (ответом)\n"
            f"<code>{prefix}vemojisave system</code> — сохранить эмодзи (ответом)\n"
            f"<code>{prefix}vemojilist</code> — категории и статистика\n"
            f"<code>{prefix}vemojipreview all 2</code> — просмотр по страницам\n"
            f"<code>{prefix}vemojifind огонь</code> — поиск по символу, ID, названию пака, EN или поддерживаемым RU словам\n"
            f"<code>{prefix}vemojiget 1 all</code> — HTML по номеру\n"
            f"<code>{prefix}vemojihtml all</code> — экспорт всей коллекции\n"
            f"<code>{prefix}vemojiclear system confirm</code> — удалить категорию\n\n"
            "При импорте без категории используется название первого пака. "
            "Обычные addstickers не подходят. Анимация зависит от исходного эмодзи и возможностей аккаунта.\n\n"
            f"{self._icon('brand')} <b>Разработчик:</b> @dima_vetvistiy"
        )

    @loader.command()
    async def vemojihelp(self, message):
        """Полная инструкция и примеры использования."""
        await self._answer(message, "help", self._help())

    @loader.command()
    async def vemojipack(self, message):
        """[категория] <ссылки addemoji> — импорт до 5 наборов."""
        args = utils.get_args_raw(message).split()
        if not args:
            return await self._answer(message, "help", self._help())
        try:
            first = self.PACK_RE.fullmatch(args[0])
            if first:
                category = self._category(first.group(1)[:40])
                tokens = args
            else:
                category = self._category(args[0])
                tokens = args[1:]
            if not 1 <= len(tokens) <= 5:
                raise ValueError("Укажи от 1 до 5 ссылок addemoji.")
            names = []
            for token in tokens:
                match = self.PACK_RE.fullmatch(token)
                if not match:
                    raise ValueError("Нужна ссылка t.me/addemoji/NAME, не addstickers.")
                names.append(match.group(1))
            names = list(dict.fromkeys(names))
        except ValueError as err:
            return await self._error(message, str(err))
        await self._answer(message, "wait", "<b>Получаю эмодзипаки…</b>")
        items, failures = [], []
        for name in names:
            try:
                result = await asyncio.wait_for(self._client(GetStickerSetRequest(
                    stickerset=InputStickerSetShortName(short_name=name), hash=0)), timeout=30)
                if not getattr(result.set, "emojis", False):
                    failures.append(f"{name}: не эмодзипак")
                    continue
                for doc in result.documents:
                    attr = next((a for a in getattr(doc, "attributes", [])
                                 if isinstance(a, DocumentAttributeCustomEmoji)), None)
                    if attr is not None and attr.alt:
                        items.append(dict(id=str(doc.id), alt=attr.alt, kind=self._kind(doc), pack=name))
            except Exception as err:
                failures.append(f"{name}: {type(err).__name__}")
                if "FloodWait" in type(err).__name__ or isinstance(err, asyncio.TimeoutError):
                    break
        items = list({item["id"]: item for item in items}.values())
        if not items:
            return await self._error(message, "Не удалось получить эмодзи.\n" + "\n".join(failures))
        try:
            added, total = self._save(category, items)
        except ValueError as err:
            return await self._error(message, str(err))
        animated = sum(i["kind"] in ("animated", "video") for i in items)
        text = (f"<b>VetkaEmoji | Импорт завершён</b>\n\n"
                f"Категория: <code>{escape(category)}</code>\nПолучено: <b>{len(items)}</b>\n"
                f"Анимация / видео: <b>{animated}</b>\nНовых: <b>{added}</b>\nВсего: <b>{total}</b>")
        if failures:
            text += "\n\n" + self._icon("error") + " " + escape("\n".join(failures))
        await self._answer(message, "ok", text)

    @loader.command()
    async def vemoji(self, message):
        """[ответ] — получить HTML-коды кастомных эмодзи."""
        items = self._from_message(await message.get_reply_message() or message)
        if not items:
            return await self._error(message, "Ответь на сообщение с кастомными эмодзи.")
        if len(items) > self.PAGE:
            return await self._export(message, items, "message")
        await self._answer(message, "art", "<b>HTML-коды</b>\n\n" + "\n".join(
            f'{self._tag(i)} <code>{escape(self._tag(i))}</code>' for i in items))

    @loader.command()
    async def vemojisave(self, message):
        """<категория> [ответ] — сохранить эмодзи из сообщения."""
        items = self._from_message(await message.get_reply_message() or message)
        if not items:
            return await self._error(message, "Ответь на сообщение с кастомными эмодзи.")
        try:
            category = self._category(utils.get_args_raw(message))
            added, total = self._save(category, items)
        except ValueError as err:
            return await self._error(message, str(err))
        await self._answer(message, "ok", f"<b>{escape(category)}</b> — добавлено {added}, всего {total}.")

    @loader.command()
    async def vemojilist(self, message):
        """Категории, количество записей и типы эмодзи."""
        data = self._collection()
        if not data:
            return await self._answer(message, "help", self._help())
        items = self._select("all")
        lines = [f"• <code>{escape(name)}</code> — {len(group)}" for name, group in sorted(data.items())]
        if len("\n".join(lines)) > 3000:
            await self._file(message, "VetkaEmoji_categories.txt", "\n".join(
                f"{name}: {len(group)}" for name, group in sorted(data.items())), "VetkaEmoji • категории")
            lines = []
        animated = sum(i["kind"] in ("animated", "video") for i in items)
        static = sum(i["kind"] == "static" for i in items)
        text = (f"<b>VetkaEmoji | Коллекция</b>\n\n" + "\n".join(lines) +
                f"\n\nУникальных ID: <b>{len(items)}</b>\nАнимация / видео: {animated}\n"
                f"Статические: {static}\nТип неизвестен: {len(items)-animated-static}")
        await self._answer(message, "folder", text)

    @loader.command()
    async def vemojipreview(self, message):
        """[категория|all] [страница] — предпросмотр по 20 эмодзи."""
        args = utils.get_args_raw(message).split()
        category = args[0].lower() if args else "all"
        try:
            if len(args) > 2:
                raise ValueError
            page = int(args[1]) if len(args) > 1 else 1
        except ValueError:
            return await self._error(message, "Формат: .vemojipreview all 1")
        items = self._select(category)
        pages = (len(items) + self.PAGE - 1) // self.PAGE
        if not 1 <= page <= pages:
            return await self._error(message, f"Нет такой страницы. Доступно: {pages}.")
        start = (page - 1) * self.PAGE
        lines = [f'{n}. {self._tag(i)} <code>{i["id"]}</code> · {escape(i["kind"])}'
                 for n, i in enumerate(items[start:start+self.PAGE], start+1)]
        await self._answer(message, "art", f"<b>{escape(category)} | {page}/{pages}</b>\n\n" + "\n".join(lines))

    @loader.command()
    async def vemojihtml(self, message):
        """[категория|all] — экспорт HTML-кодов в TXT."""
        category = utils.get_args_raw(message).strip().lower() or "all"
        items = self._select(category)
        await self._export(message, items, category if items else "all")

    @loader.command()
    async def vemojifind(self, message):
        """<запрос> — поиск по символу, ID, паку или имени Unicode."""
        query = utils.get_args_raw(message).strip().casefold().replace("\ufe0f", "")
        if not query:
            return await self._error(message, "Пример: .vemojifind огонь или .vemojifind fire")
        alias = self.ALIASES.get(query, query).replace("\ufe0f", "")
        found = []
        for n, item in enumerate(self._select("all"), 1):
            alt = item["alt"].replace("\ufe0f", "")
            names = " ".join(unicodedata.name(c, "") for c in alt)
            hay = f'{alt} {item["pack"]} {item["id"]} {names}'.casefold()
            if query in hay or alias in hay:
                found.append((n, item))
        if not found:
            return await self._error(message, "Ничего не найдено. Попробуй символ эмодзи, английское название или ID.")
        lines = [f'{n}. {self._tag(i)} <code>{i["id"]}</code> · {escape(i["pack"] or "из сообщения")}'
                 for n, i in found[:self.PAGE]]
        text = f"<b>Найдено: {len(found)}</b>\n\n" + "\n".join(lines)
        text += "\n\nНомер из списка можно использовать в .vemojiget НОМЕР all."
        if len(found) > self.PAGE:
            text += f"\nПоказаны первые {self.PAGE}. Уточни запрос."
        await self._answer(message, "search", text)

    @loader.command()
    async def vemojiget(self, message):
        """<номер> [категория|all] — получить один готовый HTML-код."""
        args = utils.get_args_raw(message).split()
        try:
            if not 1 <= len(args) <= 2:
                raise ValueError
            index = int(args[0])
        except ValueError:
            return await self._error(message, "Пример: .vemojiget 1 all")
        category = args[1].lower() if len(args) == 2 else "all"
        items = self._select(category)
        if not 1 <= index <= len(items):
            return await self._error(message, f"Номер вне диапазона. Записей: {len(items)}.")
        item = items[index-1]
        tag = self._tag(item)
        await self._answer(message, "art", f"<b>HTML-код</b>\n\n{tag}\n<code>{escape(tag)}</code>\n\n"
                           f"Набор: {escape(item['pack'] or 'из сообщения')}\nТип: {escape(item['kind'])}")

    @loader.command()
    async def vemojiclear(self, message):
        """<категория> confirm — удалить только выбранную категорию."""
        args = utils.get_args_raw(message).split()
        if len(args) != 2 or args[1] != "confirm" or args[0].lower() == "all":
            return await self._error(message, "Формат: .vemojiclear категория confirm (не all).")
        data = dict(self._collection())
        category = args[0].lower()
        if category not in data:
            return await self._error(message, "Категория не найдена.")
        del data[category]
        self.set("collection", data)
        await self._answer(message, "ok", f"<b>Категория {escape(category)} удалена.</b>")
