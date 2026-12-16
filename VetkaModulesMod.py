# meta developer: @dima_vetvistiy
# meta banner: https://i.ibb.co/LzxQnw6b/50-F38-A00-583-B-4907-A5-E6-8-E320-E71-C9-C9.png
# scope: heroku_only

import io
import logging
from urllib.parse import urlsplit

import re
import sys
import weakref
import uuid
from html import escape

from .. import loader, utils

__version__ = (1, 0, 0)


@loader.tds
class VetkaModulesMod(loader.Module):
    """Инлайн-менеджер загруженных модулей. Команда: .vmods"""

    strings = {"name": "VetkaModules"}
    PAGE = 8
    MAX_SOURCE = 4 * 1024 * 1024


    DEFAULT_PHOTO = "https://i.ibb.co/27B3mHrB/IMG-0106.jpg"

    def __init__(self):
        self.config = loader.ModuleConfig(
            loader.ConfigValue("menu_photo", self.DEFAULT_PHOTO, "Прямая HTTPS-ссылка на фото меню", validator=loader.validators.String()),
            loader.ConfigValue("module_banner", True, "Показывать баннер выбранного модуля", validator=loader.validators.Boolean()),
            loader.ConfigValue("show_command_description", True, "Показывать описания команд", validator=loader.validators.Boolean()),
            loader.ConfigValue("show_photo", True, "Показывать фотографии в новых меню", validator=loader.validators.Boolean()),
        )

    async def client_ready(self):
        self._owner_id = (await self._client.get_me()).id
        self._tokens = weakref.WeakValueDictionary()

    def _banner(self, mod):
        if mod is not None and self.config["module_banner"]:
            try:
                match = re.search(r"(?m)^\s*#\s*meta\s+banner:\s*(https://[^\s]+)", self._source(mod).decode("utf-8"))
                if match:
                    return match.group(1)
            except Exception:
                pass
        return self.config["menu_photo"] or self.DEFAULT_PHOTO

    def _rich_view(self, text, mod=None):
        banner = ""
        if self.config["show_photo"]:
            url = self._banner(mod)
            try:
                parsed = urlsplit(url)
                if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password:
                    banner = f'<figure><img src="{escape(url, quote=True)}"/></figure>'
            except ValueError:
                pass
        # Keep details as block elements; wrap ordinary lines in paragraphs.
        parts = re.split(r"(<details>.*?</details>)", text, flags=re.S)
        body = "".join(part if part.startswith("<details>") else
                       "".join(f"<p>{line}</p>" for line in part.splitlines() if line.strip())
                       for part in parts)
        return banner + body

    async def _send_rich_edit(self, call, text, rows, mod=None):
        bot = next((obj for obj in (getattr(self.inline, "bot", None),
                                    getattr(self.inline, "_bot", None),
                                    getattr(self.inline, "_bot_client", None))
                    if callable(getattr(obj, "edit_rich_message", None))), None)
        if bot is None:
            raise RuntimeError("Rich editor unavailable")
        await bot.edit_rich_message(
            html=self._rich_view(text, mod),
            inline_message_id=call.inline_message_id,
            reply_markup=self.inline.generate_markup(rows),
        )

    async def _edit_view(self, call, text, rows, mod=None):
        try:
            await self._send_rich_edit(call, text, rows, mod)
        except Exception:
            logging.getLogger(__name__).exception("VetkaModules rich edit failed")
            await call.answer("Не удалось обновить Rich Message. Подробности в логах.", show_alert=True)

    @staticmethod
    def _name(mod):
        try:
            return str(mod.strings["name"])
        except Exception:
            return str(getattr(mod, "name", None) or type(mod).__name__)

    def _external(self, mod):
        origin = str(getattr(mod, "__origin__", ""))
        if not origin or origin.startswith("<core"):
            return False
        try:
            checker = getattr(self.lookup("Loader"), "_is_core_module", None)
            if callable(checker) and checker(mod):
                return False
        except Exception:
            return False
        return True

    def _modules(self):
        return sorted((m for m in self.allmodules.modules if self._external(m)),
                      key=lambda m: (self._name(m).casefold(), type(m).__name__))

    def _live(self, mod):
        return any(m is mod for m in self.allmodules.modules) and self._external(mod)

    def _token(self, mod):
        token = next((k for k, v in self._tokens.items() if v is mod), None)
        if token is None:
            token = uuid.uuid4().hex
            self._tokens[token] = mod
        return token

    def _resolve(self, token):
        mod = self._tokens.get(token)
        return mod if self._live(mod) else None

    async def _owner(self, call):
        if getattr(getattr(call, "from_user", None), "id", None) != self._owner_id:
            await call.answer("Доступ только владельцу.", show_alert=True)
            return False
        return True

    @staticmethod
    def _btn(text, callback, *args):
        return {"text": text, "callback": callback, "args": args}

    def _list_view(self, page, chat_id):
        mods = self._modules()
        pages = max(1, (len(mods) + self.PAGE - 1) // self.PAGE)
        page = min(max(0, page), pages - 1)
        rows = []
        chunk = mods[page * self.PAGE:(page + 1) * self.PAGE]
        for i in range(0, len(chunk), 2):
            rows.append([self._btn(self._name(m)[:32], self._details, self._token(m), page, chat_id)
                         for m in chunk[i:i + 2]])
        nav = []
        if page:
            nav.append(self._btn("◀️ Назад", self._page, page - 1, chat_id))
        if page + 1 < pages:
            nav.append(self._btn("Далее ▶️", self._page, page + 1, chat_id))
        if nav:
            rows.append(nav)
        rows += [[self._btn("🔄 Обновить", self._page, page, chat_id)],
                 [self._btn("❌ Закрыть", self._close)]]
        text = (f"<b>VetkaModules</b> <code>v1.0.0</code>\n"
                "<i>Управление модулями</i>\n\n"
                f"• <b>Загружено:</b> <code>{len(mods)}</code>\n"
                f"• <b>Страница:</b> <code>{page + 1} / {pages}</code>")
        return text, rows

    @loader.command()
    async def vmods(self, message):
        """Открыть менеджер модулей в любом чате."""
        if not getattr(message, "out", False):
            return
        chat_id = message.chat_id
        if not isinstance(chat_id, int):
            return await utils.answer(message, "Не удалось определить текущий чат.")
        text, rows = self._list_view(0, chat_id)
        if not getattr(self.inline, "init_complete", False):
            return await utils.answer(message, "Инлайн-бот Heroku недоступен.")
        # Create a regular inline unit first: external media in initial rich
        # inline results is rejected by Telegram. Edit only after delivery.
        form = await self.inline.form(text=text, message=message,
                                      reply_markup=rows, force_me=True, ttl=600)
        if not form:
            return
        if getattr(form, "inline_message_id", None):
            try:
                await self._send_rich_edit(form, text, rows)
            except Exception:
                logging.getLogger(__name__).exception("VetkaModules initial rich edit failed; regular menu retained")
        # If the returned form has no inline ID, the first button callback
        # will supply it and render the rich view using the tested path.

    async def _close(self, call):
        if not await self._owner(call):
            return
        try:
            result = await call.delete()
            if result is not False:
                return
        except Exception:
            logging.getLogger(__name__).debug("VetkaModules delete failed", exc_info=True)
        try:
            bot = next((obj for obj in (getattr(self.inline, "bot", None),
                                        getattr(self.inline, "_bot", None),
                                        getattr(self.inline, "_bot_client", None))
                        if callable(getattr(obj, "edit_rich_message", None))), None)
            if bot is None:
                raise RuntimeError("Rich editor unavailable")
            from herokutl.tl.types import ReplyInlineMarkup
            await bot.edit_rich_message(
                html="<p><i>Меню закрыто.</i></p>",
                inline_message_id=call.inline_message_id,
                reply_markup=ReplyInlineMarkup(rows=[]),
            )
        except Exception:
            logging.getLogger(__name__).exception("VetkaModules close failed")
            await call.answer("Не удалось закрыть меню. Удалите сообщение вручную.", show_alert=True)

    async def _page(self, call, page, chat_id):
        if not await self._owner(call):
            return
        text, rows = self._list_view(page, chat_id)
        await self._edit_view(call, text, rows)

    async def _details(self, call, token, page, chat_id):
        if not await self._owner(call):
            return
        mod = self._resolve(token)
        if not self._live(mod):
            await call.answer("Модуль уже выгружен или обновлён.", show_alert=True)
            return await self._page(call, page, chat_id)
        commands = sorted(k for k, v in self.allmodules.commands.items()
                          if getattr(v, "__self__", None) is mod)
        version = getattr(mod, "__version__", None)
        if not version:
            version = getattr(sys.modules.get(type(mod).__module__), "__version__", None)
        version = ".".join(map(str, version)) if isinstance(version, (tuple, list)) else str(version or "не указана")
        prefix = self.get_prefix()
        entries = []
        for c in commands:
            handler = self.allmodules.commands[c]
            doc = (getattr(handler, "__doc__", None) or "").strip().splitlines()
            desc = doc[0][:180] if doc else ""
            entries.append(f"<p><code>{escape(prefix + c)}</code>" +
                           (f" — <i>{escape(desc)}</i>" if desc and self.config["show_command_description"] else "") + "</p>")
        cmdtext = "".join(entries) or "<p>Нет команд</p>"
        text = (f"<b>{escape(self._name(mod)[:80])}</b>\n"
                f"<i>● Модуль загружен</i>\n\n"
                f"• <b>Версия:</b> <code>{escape(version[:80])}</code>\n"
                f"• <b>Команд:</b> <code>{len(commands)}</code>\n"
                f"<details><summary><b>Команды</b></summary>{cmdtext}</details>"
                + ("" if mod is not self else "\n<i>Менеджер защищён от выгрузки.</i>"))
        rows = [[self._btn("📥 Скачать .py", self._share_prompt, token, page, chat_id)]]
        if mod is not self:
            rows.append([self._btn("🗑 Выгрузить модуль", self._confirm, token, page, chat_id)])
        rows.append([self._btn("◀️ Назад", self._page, page, chat_id)])
        await self._edit_view(call, text, rows, mod)

    def _source(self, mod):
        if not self._live(mod):
            raise ValueError("Модуль больше не загружен.")
        # Only the existing in-memory source from Heroku's own module loader.
        # No arbitrary file reads, config/db access or network downloads.
        source = getattr(mod, "__source__", None)
        if not isinstance(source, str) or not source.strip():
            name = type(mod).__module__
            py_module = sys.modules.get(name)
            if py_module is None or getattr(py_module, type(mod).__name__, None) is not type(mod):
                raise ValueError("Исходник текущей версии недоступен.")
            source_loader = getattr(py_module, "__loader__", None)
            if not isinstance(source_loader, loader.StringLoader):
                raise ValueError("Загрузчик не хранит доступный исходник.")
            source = source_loader.get_source(name)
        if not isinstance(source, str) or not source.strip():
            raise ValueError("Исходник пуст или недоступен.")
        data = source.encode("utf-8")
        if len(data) > self.MAX_SOURCE:
            raise ValueError("Исходник больше 4 МиБ.")
        return data

    async def _share_prompt(self, call, token, page, chat_id):
        if not await self._owner(call):
            return
        mod = self._resolve(token)
        if not self._live(mod):
            return await call.answer("Модуль уже недоступен.", show_alert=True)
        if chat_id == self._owner_id:
            return await self._download(call, token, chat_id)
        await self._edit_view(call,
            f"<b>Отправить исходник?</b>\n\nМодуль: <code>{escape(self._name(mod)[:80])}</code>\n"
            "Участники чата смогут скачать исходник. Убедись, что в коде нет личных данных или ключей.",
            rows=[
                [self._btn("📤 Отправить сюда", self._download, token, chat_id)],
                [self._btn("◀️ Назад", self._details, token, page, chat_id)],
            ],
        )

    async def _download(self, call, token, chat_id):
        if not await self._owner(call):
            return
        mod = self._resolve(token)
        try:
            data = self._source(mod)
            file = io.BytesIO(data)
            file.name = (re.sub(r"[^A-Za-z0-9_-]", "_", type(mod).__name__)[:100] or "module") + ".py"
            await self._client.send_file(chat_id, file, caption="VetkaModules: исходник выбранного модуля.", force_document=True)
        except ValueError as err:
            return await call.answer(str(err), show_alert=True)
        except Exception:
            return await call.answer("Не удалось отправить файл.", show_alert=True)
        await call.answer("Файл отправлен в текущий чат.", show_alert=True)

    async def _confirm(self, call, token, page, chat_id):
        if not await self._owner(call):
            return
        mod = self._resolve(token)
        if mod is self or not self._live(mod):
            return await call.answer("Этот модуль нельзя выгрузить.", show_alert=True)
        await self._edit_view(call, f"<b>Выгрузить модуль?</b>\n\nМодуль: <code>{escape(self._name(mod)[:80])}</code>\n"
                        "Heroku удалит модуль из загрузки. Для возврата может потребоваться повторная установка.\n"
                        "Рекомендуется сначала скачать исходник.", rows=[
                            [self._btn("📥 Скачать .py", self._share_prompt, token, page, chat_id)],
                            [self._btn("✅ Да, выгрузить", self._unload, token, page, chat_id)],
                            [self._btn("↩️ Отмена", self._details, token, page, chat_id)]])

    async def _unload(self, call, token, page, chat_id):
        if not await self._owner(call):
            return
        mod = self._resolve(token)
        if mod is self or not self._live(mod):
            return await call.answer("Модуль уже недоступен.", show_alert=True)
        classname = type(mod).__name__
        # Native unload can match both class name and display name: reject ambiguity.
        matches = [m for m in self.allmodules.modules if classname.casefold() in
                   (type(m).__name__.casefold(), str(getattr(m, "name", "")).casefold(), self._name(m).casefold())]
        core_loader = self.lookup("Loader")
        if len(matches) != 1 or matches[0] is not mod or not callable(getattr(core_loader, "unload_module", None)):
            return await call.answer("Безопасная выгрузка недоступна: неоднозначное имя или версия Loader.", show_alert=True)
        try:
            await core_loader.unload_module(classname)
        except Exception:
            return await call.answer("Heroku не смог выгрузить модуль.", show_alert=True)
        if any(m is mod for m in self.allmodules.modules):
            return await call.answer("Модуль остался загруженным.", show_alert=True)
        await self._page(call, page, chat_id)
        await call.answer("Модуль выгружен.")

    @loader.command()
    async def vmodshelp(self, message):
        """Инструкция по менеджеру."""
        if not getattr(message, "out", False):
            return
        prefix = escape(self.get_prefix())
        await utils.answer(
            message,
            f"<b>VetkaModules</b> <code>v1.0.0</code>\n"
            "<b>Краткая инструкция</b>\n\n"
            f"<code>{prefix}vmods</code> — <b>список модулей.</b>\n"
            "<i>↳ Нажмите название, чтобы увидеть команды и версию.</i>\n\n"
            "<code>Скачать .py</code> — исходник в чат.\n"
            "<i>↳ Отправляет файл выбранного модуля, если исходник доступен в Loader.</i>\n\n"
            "<code>Выгрузить</code> — штатная выгрузка с подтверждением.\n"
            "<i>↳ Убирает модуль из списка загруженных.</i>\n\n"
            f"<code>{prefix}cfg VetkaModules</code> — настройки фотографий и описаний команд.\n\n"
            "Меню работает в группах, личных чатах и Избранном. "
            "Кнопки доступны только владельцу. Файлы отправляются в текущий чат; "
            "за пределами Избранного требуется подтверждение.\n\n"
            "<b>Системные модули и сам менеджер защищены от выгрузки. "
            "Настройки, сессии и базы данных не экспортируются. "
            "Перед отправкой исходника проверьте, нет ли в нём личных данных или ключей.</b>"
        )
