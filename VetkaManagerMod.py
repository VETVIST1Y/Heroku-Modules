# meta developer: @dima_vetvistiy
# meta banner: https://i.ibb.co/LzxQnw6b/50-F38-A00-583-B-4907-A5-E6-8-E320-E71-C9-C9.png
# scope: heroku_only

__version__ = (1, 0, 1)
import copy
import io
import logging
from urllib.parse import urlsplit
import re
import sys
import weakref
import uuid
from html import escape
from .. import loader, utils
import ast
import asyncio
import html
import inspect
import ipaddress
import socket
import aiohttp
from aiohttp.abc import AbstractResolver
LIMIT = 1024 * 1024
class PublicResolver(AbstractResolver):
    async def resolve(self, host, port=0, family=socket.AF_UNSPEC):
        rows = await asyncio.get_running_loop().getaddrinfo(host, port, family=family, type=socket.SOCK_STREAM)
        out = []
        for fam, _, proto, _, addr in rows:
            if not ipaddress.ip_address(addr[0]).is_global:
                raise ValueError('Внутренний сетевой адрес запрещён')
            out.append(dict(hostname=host, host=addr[0], port=port, family=fam, proto=proto, flags=0))
        return out
    async def close(self):
        pass
async def fetch(url):
    p = urlsplit(url)
    if p.hostname == 'github.com' and '/blob/' in p.path:
        url = 'https://raw.githubusercontent.com' + p.path.replace('/blob/', '/', 1)
    elif p.hostname == 'gitlab.com':
        url = url.replace('/-/blob/', '/-/raw/', 1)
    elif p.hostname == 'pastebin.com' and not p.path.startswith('/raw/'):
        url = 'https://pastebin.com/raw/' + p.path.strip('/')
    p = urlsplit(url)
    if p.scheme != 'https' or not p.hostname or p.username or p.password or p.port not in (None, 443):
        raise ValueError('Разрешены только публичные HTTPS-ссылки')
    try:
        ip = ipaddress.ip_address(p.hostname)
    except ValueError:
        ip = None
    if ip is not None and not ip.is_global:
        raise ValueError('Внутренний адрес запрещён')
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=PublicResolver()), timeout=aiohttp.ClientTimeout(total=25), trust_env=False) as s:
        async with s.get(url, allow_redirects=False) as r:
            if r.status != 200:
                raise ValueError(f'HTTP {r.status}; перенаправления запрещены')
            data = bytearray()
            async for chunk in r.content.iter_chunked(16384):
                data.extend(chunk)
                if len(data) > LIMIT:
                    raise ValueError('Файл больше 1 МиБ')
            return bytes(data).decode('utf-8-sig')
def analyze(source):
    if len(source.encode('utf-8')) > LIMIT:
        raise ValueError('Исходник больше 1 МиБ')
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError) as e:
        return 'Не проверен', [f'Ошибка разбора: {e}']
    aliases = {}
    findings = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names: aliases[a.asname or a.name.split('.')[0]] = a.name
        elif isinstance(n, ast.ImportFrom):
            for a in n.names: aliases[a.asname or a.name] = (n.module or '') + '.' + a.name
    def path(n):
        if isinstance(n, ast.Name): return aliases.get(n.id, n.id)
        if isinstance(n, ast.Attribute): return path(n.value) + '.' + n.attr
        return ''
    high = False
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call): continue
        p = path(n.func); tail = p.rsplit('.', 1)[-1]; level = ''; reason = ''
        if tail in {'exec','eval','__import__'} or p.startswith(('subprocess.','os.system','os.popen','pickle.loads','marshal.loads')):
            level, reason = 'Высокий', 'Динамическое выполнение, запуск процессов или небезопасная десериализация'
        elif tail in {'export_session','export_auth','ExportAuthorizationRequest'} or p.endswith('session.save'):
            level, reason = 'Высокий', 'Возможный экспорт данных авторизации'
        elif tail in {'unlink','rmtree','remove','write_bytes','write_text'}:
            level, reason = 'Средний', 'Возможное изменение или удаление данных'
        elif p.startswith(('requests.','aiohttp.','httpx.','urllib.request.','socket.')) or tail in {'send_message','send_file','post','request','forward_messages'}:
            level, reason = 'Средний', 'Передача данных или сетевое взаимодействие; проверить назначение'
        elif tail in {'b64decode','decompress','getattr','compile','open'}:
            level, reason = 'Низкий', 'Требует контекстной проверки'
        if level:
            high |= level == 'Высокий'
            findings.append(f'Строка {n.lineno}: [{level}] {p} — {reason}')
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value,str) and re.search(r'https?://',n.value):
            findings.append(f'Строка {n.lineno}: [Инфо] URL в исходнике (значение скрыто)')
    risk = 'Высокий' if high else 'Требует внимания' if findings else 'Признаки не найдены'
    return risk, findings or ['Известные шаблоны не обнаружены. Безопасность не гарантируется.']

@loader.tds
class VetkaManagerMod(loader.Module):
    """Управление и анализ модулей. .vmanager — обзор команд."""
    strings = {"name": "VetkaManager"}
    _previous = {'VetkaModulesMod': [], 'VetkaCheckMod': []}
    def __init__(self):
        self.config = loader.ModuleConfig(
            loader.ConfigValue('menu_photo', self.DEFAULT_PHOTO, 'Прямая HTTPS-ссылка на фото меню', validator=loader.validators.String()),
            loader.ConfigValue('module_banner', True, 'Показывать баннер выбранного модуля', validator=loader.validators.Boolean()),
            loader.ConfigValue('show_command_description', True, 'Показывать описания команд', validator=loader.validators.Boolean()),
            loader.ConfigValue('show_photo', True, 'Показывать фотографии в новых меню', validator=loader.validators.Boolean())
        )

    def _migrate(self):
        if self.get("migrated_v1", False):
            return
        missing = object()
        for source, keys in self._previous.items():
            for key in keys:
                value = self._db.get(source, key, missing)
                if value is not missing and self.get(key, missing) is missing:
                    self.set(key, copy.deepcopy(value))
            if hasattr(self, "config"):
                own = self.get("__config__", {}) or {}
                for k, v in (self._db.get(source, "__config__", {}) or {}).items():
                    if k in self.config and k not in own:
                        self.config[k] = copy.deepcopy(v)
        self.set("migrated_v1", True)

    async def client_ready(self):
        conflicts = [type(m).__name__ for m in self.allmodules.modules if type(m).__name__ in self._previous]
        if conflicts:
            raise loader.LoadError("Сначала выгрузи отдельные модули: " + ", ".join(conflicts))
        self._migrate()
        self._started_parts = []
        try:
            await self._modules_client_ready()

        except BaseException:
            await self.on_unload()
            raise

    async def on_unload(self):
        while getattr(self, "_started_parts", None):
            await self._started_parts.pop()()

    @loader.command()
    @loader.owner
    async def vmanager(self, message):
        """Управление и анализ модулей — команды и состояние."""
        text = '<b>VetkaManager · 1.0.1</b>\n\n<b>Каталог</b>\n<code>.vmods</code> · <code>.vmodshelp</code>\n\n<b>Анализ кода</b>\n<code>.vcheck название</code> · <code>.vcheckall</code> · <code>.vcheckhelp</code>\n\n<b>Настройки</b>\n<code>.cfg VetkaManager</code>'
        text += f"\n\nЗагружено модулей: {len(self.allmodules.modules)}"
        await utils.answer(message, text)

    PAGE = 8

    MAX_SOURCE = 4 * 1024 * 1024

    DEFAULT_PHOTO = "https://i.ibb.co/27B3mHrB/IMG-0106.jpg"

    async def _modules_client_ready(self):
        self._owner_id = (await self._client.get_me()).id
        self._menus = []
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
            return True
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
        rows += [[self._btn("🔄 Обновить", self._page, page, chat_id, True)],
                 [self._btn("❌ Закрыть", self._close, chat_id)]]
        text = (f"<b>VetkaManager</b> <code>v1.0.1</code>\n"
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
        # Rich edits register callbacks without the original Heroku unit_id.
        self._menus = (self._menus + [(chat_id, form)])[-64:]
        if getattr(form, "inline_message_id", None):
            try:
                await self._send_rich_edit(form, text, rows)
            except Exception:
                logging.getLogger(__name__).exception("VetkaModules initial rich edit failed; regular menu retained")

    async def _close(self, call, chat_id):
        if not await self._owner(call):
            return
        target = getattr(call, "inline_message_id", None)
        if target is None:
            return await call.answer("Открой меню заново через .vmods", show_alert=True)
        # TL IDs can be unhashable. Match the full ID, never just the chat.
        for chat, form in reversed(self._menus):
            if chat != chat_id or getattr(form, "inline_message_id", None) != target:
                continue
            try:
                if await form.delete() is not False:
                    try:
                        await form.unload()
                        await call.answer("Меню закрыто")
                    except Exception:
                        logging.getLogger(__name__).debug("Menu cleanup failed", exc_info=True)
                    return
            except Exception:
                logging.getLogger(__name__).debug("Menu deletion failed", exc_info=True)
            break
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

    async def _page(self, call, page, chat_id, refresh=False):
        if not await self._owner(call):
            return
        text, rows = self._list_view(page, chat_id)
        if await self._edit_view(call, text, rows) and refresh:
            await call.answer("Список обновлён")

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
            f"<b>VetkaManager</b> <code>v1.0.1</code>\n"
            "<b>Краткая инструкция</b>\n\n"
            f"<code>{prefix}vmods</code> — <b>список модулей.</b>\n"
            "<i>↳ Нажмите название, чтобы увидеть команды и версию.</i>\n\n"
            "<code>Скачать .py</code> — исходник в чат.\n"
            "<i>↳ Отправляет файл выбранного модуля, если исходник доступен в Loader.</i>\n\n"
            "<code>Выгрузить</code> — штатная выгрузка с подтверждением.\n"
            "<i>↳ Убирает модуль из списка загруженных.</i>\n\n"
            f"<code>{prefix}cfg VetkaManager</code> — настройки фотографий и описаний команд.\n\n"
            "Меню работает в группах, личных чатах и Избранном. "
            "Кнопки доступны только владельцу. Файлы отправляются в текущий чат; "
            "за пределами Избранного требуется подтверждение.\n\n"
            "<b>Системные модули и сам менеджер защищены от выгрузки. "
            "Настройки, сессии и базы данных не экспортируются. "
            "Перед отправкой исходника проверьте, нет ли в нём личных данных или ключей.</b>"
        )

    async def _show(self, message, reports):
        owner = message.sender_id
        pages = []
        for name, risk, lines in reports:
            header = f'<b>{html.escape(name)} — {html.escape(risk)}</b>\n'
            buf = header
            for line in lines:
                line = html.escape(line[:1200]) + '\n'
                if len(buf) + len(line) > 3000:
                    pages.append(buf); buf = header
                buf += line
            pages.append(buf)
        summary = '<b>🛡 VetkaCheck</b>\n' + '\n'.join(f'{html.escape(n[:70])}: {html.escape(r)}' for n,r,_ in reports[:25])
        if len(reports)>25: summary += f'\nВсего: {len(reports)}'
        summary += '\n<i>Статический анализ не гарантирует безопасность.</i>'
        async def page(call, index):
            if call.from_user.id != owner: return
            await call.edit(pages[index], reply_markup=buttons(index))
        async def download(call):
            if call.from_user.id != owner: return
            data = io.BytesIO('\n\n'.join(n+' — '+r+'\n'+'\n'.join(ls) for n,r,ls in reports).encode()); data.name='VetkaCheck.txt'
            await self._client.send_file(utils.get_chat_id(message), data)
        def buttons(i):
            return [[{'text':'◀','callback':page,'args':((i-1)%len(pages),)}, {'text':f'{i+1}/{len(pages)}','callback':page,'args':(i,)}, {'text':'▶','callback':page,'args':((i+1)%len(pages),)}],[{'text':'Скачать отчёт','callback':download}],[{'text':'Закрыть','action':'close'}]]
        await self.inline.form(message=message,text=summary,reply_markup=[[{'text':'Подробный анализ','callback':page,'args':(0,)}],[{'text':'Скачать отчёт','callback':download}],[{'text':'Закрыть','action':'close'}]],ttl=600)

    def _installed(self, mod):
        name = type(mod).__name__
        try:
            # Heroku loads external modules from strings, so inspect may fail.
            source = getattr(mod, "__source__", None)
            if not isinstance(source, str) or not source.strip():
                module_name = type(mod).__module__
                module = sys.modules.get(module_name)
                source_loader = getattr(module, "__loader__", None)
                if (module is not None
                        and getattr(module, type(mod).__name__, None) is type(mod)
                        and isinstance(source_loader, loader.StringLoader)):
                    source = source_loader.get_source(module_name)
                else:
                    source = inspect.getsource(module) if module else inspect.getsource(type(mod))
            if not isinstance(source, str) or not source.strip():
                return name, 'Не проверен', ['Исходник текущей версии недоступен']
            risk, lines = analyze(source)
            return name,risk,lines
        except Exception:
            return name,'Не проверен',['Исходник недоступен или не удалось его разобрать']

    @loader.command()
    async def vcheck(self, message):
        """Проверить файл, HTTPS-ссылку или установленный модуль."""
        arg = utils.get_args_raw(message).strip()
        try:
            reply = await message.get_reply_message()
            if not arg and reply and reply.document:
                if reply.document.size > LIMIT: raise ValueError('Файл больше 1 МиБ')
                data = await self._client.download_media(reply, bytes)
                source = data.decode('utf-8-sig'); name = 'Файл'
            else:
                if not arg and reply:
                    match = re.search(r'https://\S+',reply.raw_text or '')
                    arg = match.group() if match else ''
                if arg.startswith('https://'):
                    source = await fetch(arg); name = 'Исходник по ссылке'
                elif arg:
                    mod = self.lookup(arg)
                    if not mod: raise ValueError('Модуль не найден')
                    return await self._show(message, [await asyncio.to_thread(self._installed, mod)])
                else: raise ValueError('Укажи ссылку, название или ответь на файл')
            risk, lines = await asyncio.to_thread(analyze,source)
            await self._show(message,[(name,risk,lines)])
        except Exception as e:
            await utils.answer(message,'<b>Ошибка проверки:</b> '+html.escape(str(e)[:500]))

    @loader.command()
    async def vcheckall(self,message):
        """Проверить доступные исходники установленных модулей."""
        reports = []
        for mod in list(self.allmodules.modules):
            reports.append(await asyncio.to_thread(self._installed,mod))
        if reports: await self._show(message,reports)
        else: await utils.answer(message,'Модули не найдены')

    @loader.command()
    async def vcheckhelp(self,message):
        """Инструкция по проверке."""
        await utils.answer(message,'<b>🛡 VetkaCheck</b>\n<code>.vcheck</code> — ответ на файл или ссылку\n<code>.vcheck название</code> — установленный модуль\n<code>.vcheckall</code> — все модули\n<i>Код не запускается. Результат не гарантирует безопасность.</i>')
