# meta developer: @dima_vetvistiy
# meta banner: https://i.ibb.co/LzxQnw6b/50-F38-A00-583-B-4907-A5-E6-8-E320-E71-C9-C9.png
# scope: heroku_only

"""VetkaArchive. Экспорт доступной истории Telegram в автономные ZIP-архивы."""

import asyncio
import calendar
import contextlib
import json
import os
import re
import secrets
import shlex
import shutil
import sqlite3
import tempfile
import time
import zipfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .. import loader, utils

__version__ = (1, 0, 0)

_MIB = 1024 * 1024
_RESERVE = 128 * _MIB
_HEADER = 128 * 1024
_LABELS = {
    "text": "Текст и ссылки", "photo": "Фото", "video": "Видео",
    "round": "Кружки", "voice": "Голосовые", "audio": "Музыка",
    "sticker": "Стикеры", "gif": "GIF", "file": "Документы",
}
_PERIODS = {"day": "24 часа", "week": "7 дней", "month": "30 дней",
            "quarter": "3 месяца", "year": "1 год", "all": "Всё время"}
_BOX = '<tg-emoji emoji-id="5431736674147114227">🗂</tg-emoji>'
_CHART = '<tg-emoji emoji-id="5431577498364158238">📊</tg-emoji>'
_HOUR = '<tg-emoji emoji-id="5451732530048802485">⏳</tg-emoji>'
_OK = '<tg-emoji emoji-id="5427009714745517609">✅</tg-emoji>'
_NO = '<tg-emoji emoji-id="5465665476971471368">❌</tg-emoji>'
_BOOK = '<tg-emoji emoji-id="5226512880362332956">📖</tg-emoji>'
_UTC = timezone.utc


class _Problem(Exception):
    """Короткая безопасная для показа пользователю причина остановки."""


def _fmt(n):
    for step, label in ((10**9, "ГБ"), (10**6, "МБ"), (1000, "КБ")):
        if n >= step:
            return (f"{n / step:.2f}".rstrip("0").rstrip(".").replace(".", ",")
                    + " " + label)
    return f"{int(n)} Б"


def _duration(seconds):
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours} ч {minutes} мин" if hours else f"{minutes} мин {seconds} с"


def _name(x):
    if x is None:
        return ""
    return (getattr(x, "title", None) or " ".join(
        s for s in (getattr(x, "first_name", None), getattr(x, "last_name", None)) if s
    ) or getattr(x, "username", None) or "").strip()[:128]


def _target(raw):
    raw = raw.strip()
    if re.fullmatch(r"-?[1-9][0-9]{0,18}", raw):
        return int(raw)
    if raw.lower() in ("me", "self", "я"):
        return "me"
    if re.fullmatch(r"@?[a-zA-Z][a-zA-Z0-9_]{2,31}", raw):
        return "@" + raw.lstrip("@")
    url = urlsplit(raw if "://" in raw else "https://" + raw)
    if url.scheme not in ("http", "https") or url.netloc.lower() not in (
        "t.me", "telegram.me", "www.t.me"
    ):
        raise _Problem("Укажи @username, числовой ID или ссылку t.me.")
    path = url.path.strip("/")
    match = re.fullmatch(r"c/([1-9]\d{0,11})/\d+(?:/\d+)?", path)
    if match:
        return -(10**12 + int(match[1]))
    match = re.fullmatch(r"(?:s/)?([a-zA-Z][a-zA-Z0-9_]{2,31})(?:/\d+(?:/\d+)?)?", path)
    if match and match[1].lower() not in ("joinchat", "addstickers", "addemoji",
                                         "share", "proxy", "login", "boost"):
        return "@" + match[1]
    raise _Problem("Нужна ссылка на чат или сообщение. Вступать по приглашению модуль не будет.")


def _dates(value):
    try:
        a, b = (datetime.strptime(x, "%d.%m.%Y").date() for x in value.split())
        if a > b or a.year < 2013 or b.year > 2100:
            raise ValueError
        return a, b
    except (TypeError, ValueError):
        raise _Problem("Укажи две даты по порядку, например 01.09.2026 15.12.2026.") from None


def _number(value, high=10**7):
    if not re.fullmatch(r"[0-9]{1,8}", value) or not 1 <= int(value) <= high:
        raise _Problem(f"Нужно целое число от 1 до {high}.")
    return int(value)


def _bounds(period, now, tz):
    local = now.astimezone(tz)
    if isinstance(period, tuple):
        start, end = period
        a = datetime.combine(start, datetime.min.time(), tz)
        b = datetime.combine(end + timedelta(days=1), datetime.min.time(), tz)
        return a.astimezone(_UTC), b.astimezone(_UTC)
    if period in ("day", "week", "month"):
        return now - timedelta(days={"day": 1, "week": 7, "month": 30}[period]), None
    if period in ("quarter", "year"):
        i = local.year * 12 + local.month - 1 - (3 if period == "quarter" else 12)
        year, month = i // 12, i % 12 + 1
        day = min(local.day, calendar.monthrange(year, month)[1])
        return local.replace(year=year, month=month, day=day).astimezone(_UTC), None
    return None, None


def _period(p):
    if isinstance(p, int):
        return f"Последние {p}"
    if isinstance(p, tuple):
        return " – ".join(d.strftime("%d.%m.%Y") for d in p)
    return _PERIODS[p]


def _zone(value):
    if value.upper() == "UTC":
        return _UTC
    try:
        return ZoneInfo(value)
    except (ValueError, KeyError):
        raise _Problem("Часовой пояс не найден. Примеры — Europe/Moscow, America/New_York, UTC.") from None


def _options(raw):
    try:
        args = shlex.split(raw)
    except ValueError:
        raise _Problem("Проверь кавычки в команде.") from None
    target = args.pop(0) if args and not args[0].startswith("--") else None
    settings = {}
    while args:
        flag = args.pop(0)
        if not args:
            raise _Problem(f"Нет значения для {flag[:20]}.")
        arg = args.pop(0)
        if flag == "--from":
            settings["sender"] = arg
        elif flag == "--last":
            settings["period"] = _number(arg)
        elif flag == "--dates" and args:
            settings["period"] = _dates(arg + " " + args.pop(0))
        elif flag == "--tz":
            settings["zone"] = _zone(arg)
        elif flag == "--max":
            settings["max_file"] = _number(arg, 4096) * 10**6
        else:
            raise _Problem("Проверь параметры команды. Подсказка в vahelp.")
    return target, settings


def _ram():
    """Оценка запаса памяти с учётом вытесняемого кэша на cgroup v2."""
    try:
        root = Path("/sys/fs/cgroup")
        limit = int((root / "memory.max").read_text())
        used = int((root / "memory.current").read_text())
        stat = dict(row.split()[:2] for row in (root / "memory.stat").read_text().splitlines())
        cache = max(0, int(stat.get("inactive_file", 0))
                    - int(stat.get("file_dirty", 0)) - int(stat.get("file_writeback", 0)))
        return limit - used + cache
    except (OSError, ValueError):
        return None


def _free(path):
    return shutil.disk_usage(path).free


def _on_ram(path):
    try:
        lines = Path("/proc/self/mountinfo").read_text().splitlines()
    except OSError:
        return False
    mount, fs = "", ""
    for line in lines:
        left, _, right = line.partition(" - ")
        if len(left.split()) < 5 or not right:
            continue
        name = left.split()[4].replace(r"\040", " ")
        if (path == Path(name) or Path(name) in path.parents) and len(name) > len(mount):
            mount, fs = name, right.split()[0]
    return fs in {"tmpfs", "ramfs"}


def _hidden(m):
    return bool(getattr(m, "noforwards", False) or
                getattr(getattr(m, "media", None), "ttl_seconds", None))


def _media(m):
    """Только вложения самого сообщения. Не загружать превью сайтов."""
    media = getattr(m, "media", None)
    photo = getattr(media, "photo", None)
    doc = getattr(media, "document", None)
    if photo and getattr(photo, "id", None):
        return "photo", "p" + str(photo.id), int(getattr(m.file, "size", 0) or 0)
    if doc and getattr(doc, "id", None):
        kind = next((k for k, attr in (
            ("sticker", "sticker"), ("round", "video_note"), ("voice", "voice"),
            ("gif", "gif"), ("video", "video"), ("audio", "audio")
        ) if getattr(m, attr, None)), "file")
        return kind, "d" + str(doc.id), int(getattr(doc, "size", 0) or 0)
    return "", "", 0


def _ext(m, kind):
    if kind == "photo":
        return "jpg"
    mime = getattr(m.document, "mime_type", "")
    known = {
        "image/webp": "webp", "image/jpeg": "jpg", "image/png": "png",
        "image/gif": "gif", "video/mp4": "mp4", "video/webm": "webm",
        "video/quicktime": "mov", "audio/mpeg": "mp3", "audio/ogg": "ogg",
        "audio/mp4": "m4a", "application/x-tgsticker": "tgs",
        "application/pdf": "pdf", "text/plain": "txt", "application/zip": "zip",
    }
    if mime in known:
        return known[mime]
    ext = (getattr(m.file, "ext", None) or "").lower().lstrip(".")
    if ext in {"png", "gif", "jpg", "webp", "heic", "bmp", "avif", "mp4", "mkv",
               "webm", "avi", "mov", "m4a", "ogg", "opus", "mp3", "wav", "tgs",
               "flac", "aac", "pdf", "docx", "doc", "xlsx", "pptx", "csv", "txt",
               "json", "rtf", "epub", "7z", "rar", "zip", "tar", "gz", "xml"}:
        return ext
    return "bin"


def _body(m):
    text = m.raw_text or ""
    for ent in getattr(m, "entities", None) or ():
        url = getattr(ent, "url", None)
        if url and url.startswith(("https://", "http://")) and url not in text:
            text += "\n" + url
    return text


def _json(data):
    # Данные внутри <script> не могут закрыть тег или добавить исполняемый код.
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace(
        "<", r"\u003c").encode("utf-8", "replace")


class _Job:
    def __init__(self, entity, title, origin, skip_id, premium, zone):
        self.uid = secrets.token_hex(6)
        self.entity, self.title, self.origin = entity, title, origin
        self.skip_id, self.zone = skip_id, zone
        self.sender, self.who, self.reply_user = None, "", None
        self.kinds, self.period = set(_LABELS), 100
        self.max_file, self.dedup, self.replies = 0, True, True
        self.ceiling = (3990 if premium else 1990) * 10**6
        self.cap, self.single = self.ceiling, False
        self.form = self.task = self.timer = None
        self.folder = self.db = None
        self.busy = False
        self.status = ""
        self.page = "main"
        self.reset_stats()

    def reset_stats(self):
        self.counts = Counter()
        self.seen = self.total = self.files = self.bytes = self.estimate = 0
        self.blocked = self.oversize = self.unknown = self.duplicates = 0
        self.largest = self.parts = self.biggest = self.sent = 0
        self.done = self.lost = self.received = self.reused = 0
        self.last_tick = self.last_check = 0.0
        self.started = time.monotonic()
        self.ready = False

    def clean(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if self.db is not None:
            self.db.close()
            self.db = None
        if self.folder is not None:
            shutil.rmtree(self.folder, ignore_errors=True)
            self.folder = None
        self.ready = False

    def setup(self, folder):
        self.clean()
        self.reset_stats()
        if _on_ram(folder):
            raise _Problem("Рабочая папка находится в оперативной памяти. Нужен диск.")
        if _free(folder) < _RESERVE + _HEADER:
            raise _Problem("На диске осталось меньше резерва в 128 МиБ.")
        self.folder = Path(tempfile.mkdtemp(dir=str(folder), prefix="work-"))
        self.db = sqlite3.connect(str(self.folder / "plan.db"))
        self.db.executescript("""
            PRAGMA journal_mode=OFF;
            PRAGMA synchronous=OFF;
            PRAGMA cache_size=-1024;
            PRAGMA temp_store=MEMORY;
            CREATE TABLE items(id INTEGER PRIMARY KEY, kind TEXT, asset TEXT,
                size INTEGER, overhead INTEGER, part INTEGER);
            CREATE TABLE known(asset TEXT PRIMARY KEY, path TEXT) WITHOUT ROWID;
        """)


    def select(self, m):
        """Оставляем на диске только план. Переписку читаем заново после подтверждения."""
        if _hidden(m):
            self.blocked += 1
            return
        kind, key, size = _media(m)
        txt = _body(m) if "text" in self.kinds else ""
        if kind not in self.kinds:
            kind, key, size = "", "", 0
        if kind and (size <= 0 or self.max_file and size > self.max_file):
            if size <= 0:
                self.unknown += 1
            else:
                self.oversize += 1
            kind, key, size = "", "", 0
        if not txt and not kind:
            return
        if txt:
            self.counts["text"] += 1
        if kind:
            self.counts[kind] += 1
        self.total += 1
        # Заголовки ZIP, имена, ссылки и подписи. Фактический размер проверяется ещё раз.
        budget = 2 * len(_json(txt)) + 740 + (1000 if kind else 0)
        self.db.execute("INSERT INTO items VALUES(?,?,?,?,?,0)",
                        (m.id, kind, key, size, budget))
        self.largest = max(self.largest, size)

    async def plan(self):
        """Разбивка в хронологическом порядке. У каждой части свой набор медиа."""
        if not self.total:
            return
        db = self.db
        part, used = 1, _HEADER
        for n, (mid, asset, size, cost) in enumerate(
                db.execute("SELECT id,asset,size,overhead FROM items ORDER BY id")):
            duplicate = bool(asset and self.dedup and db.execute(
                "SELECT 1 FROM known WHERE asset=?", (asset,)).fetchone())
            add = cost + (0 if duplicate else size)
            if used > _HEADER and used + add > self.cap:
                self.biggest = max(self.biggest, used)
                self.estimate += used
                part += 1
                used = _HEADER
                db.execute("DELETE FROM known")
                duplicate, add = False, cost + size
            used += add
            if duplicate:
                self.duplicates += 1
            elif asset:
                self.files += 1
                self.bytes += size
                if self.dedup:
                    db.execute("INSERT INTO known VALUES(?, '')", (asset,))
            db.execute("UPDATE items SET part=? WHERE id=?", (part, mid))
            if n % 300 == 0:
                await asyncio.sleep(0)
        self.parts = part
        self.biggest = max(self.biggest, used)
        self.estimate += used
        db.execute("DELETE FROM known")
        db.commit()

    def blocker(self):
        if not self.total:
            return "Нет доступных сообщений по выбранным условиям."
        if self.biggest > self.cap:
            return ("Одно вложение не помещается в ZIP. Увеличь размер части или "
                    "введи лимит на файл, чтобы явно исключить крупные вложения.")
        if self.single and self.parts > 1:
            return "В один ZIP не поместится. Выбери авторазбивку или сократи выборку."
        if _free(self.folder) < self.biggest + _RESERVE:
            return "Не хватает места с резервом 128 МиБ. Выбери части поменьше."
        return ""


class _Sink:
    """Пишет блоки от HerokuTL прямо в открытый ZIP. Копии файла на диске нет."""

    def __init__(self, archive, path, size, cap):
        self.archive, self.path = archive, path
        self.size, self.cap, self.pos = size, cap, 0
        self.stream = None

    def tell(self):
        return self.pos

    def write(self, data):
        if self.pos + len(data) > self.size or self.archive.fp.tell() + len(data) > self.cap:
            raise _Problem("Вложение больше ожидаемого. Неполная часть не отправлена.")
        if not self.stream:
            self.stream = self.archive.open(self.path, "w", force_zip64=self.size > 2100000000)
        self.pos += self.stream.write(data)
        return len(data)

    def close(self):
        if self.stream:
            self.stream.close()


def _record(m, j, kind, path, note=""):
    sender = getattr(m, "sender_id", None)
    author = _name(getattr(m, "sender", None)) or getattr(m, "post_author", None)
    if not author:
        author = ("Вы" if m.out else f"ID {sender}" if sender else j.title)
    return {
        "id": m.id, "name": author[:128], "out": bool(m.out),
        "date": m.date.astimezone(j.zone).strftime("%Y-%m-%d %H:%M"),
        "text": _body(m) if "text" in j.kinds else "",
        "reply": getattr(m, "reply_to_msg_id", None) if j.replies else None,
        "kind": kind, "path": path, "note": note,
        "label": ((getattr(m.file, "name", "") or "")[:220] if kind else ""),
    }


def _simple(rec):
    """Версия без скриптов для встроенных просмотрщиков."""
    side = ' class="own"' if rec["out"] else ""
    body = escape(rec["text"], quote=False)
    if rec["reply"]:
        rid = int(rec["reply"])
        body = f'<a href="#m{rid}">↩ #{rid}</a>\n' + body
    if rec["path"]:
        label = escape(rec["label"] or _LABELS[rec["kind"]])
        body += f'\n<a href="{escape(rec["path"])}" download>↓ {label}</a>'
    if rec["note"]:
        body += "\n" + escape(rec["note"])
    return (f'<article id="m{int(rec["id"])}"{side}>'
            f'<small>{escape(rec["date"])}</small><b>{escape(rec["name"])}</b>\n'
            f'{body.strip()}</article>\n').encode("utf-8", "replace")


def _error(exc):
    if isinstance(exc, _Problem):
        return str(exc)
    if isinstance(exc, OSError) and exc.errno in (28, 122):
        return "На хостинге закончилось место или исчерпана квота диска."
    if isinstance(exc, (PermissionError, sqlite3.Error)):
        return "Рабочая папка недоступна. Проверь разрешения и свободное место."
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return "Прервалось соединение. Повтори попытку с меньшим периодом."
    if getattr(exc, "seconds", None):
        return f"Telegram просит подождать {int(exc.seconds)} с. Повтори позже."
    return "Не удалось завершить операцию. Код ошибки — " + type(exc).__name__


@loader.tds
class VetkaArchiveMod(loader.Module):
    """Экспорт чата с медиа и поиском в HTML. Готовые ZIP приходят в Избранное."""

    strings = {"name": "VetkaArchive"}

    async def client_ready(self):
        self._active = None
        self._lock = asyncio.Lock()
        self._base = Path(utils.get_base_dir()).resolve() / (".vetka_archive_" + str(self.tg_id))
        if self._base.is_dir() and not self._base.is_symlink():
            for p in self._base.glob("work-*"):
                if re.fullmatch(r"work-[a-zA-Z0-9_-]{8,24}", p.name) and not p.is_symlink():
                    shutil.rmtree(p, ignore_errors=True)

    async def on_unload(self):
        j = getattr(self, "_active", None)
        if j:
            self._active = None
            if j.task and not j.task.done():
                j.task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await j.task
            j.clean()

    def _own(self, message):
        return bool(message.out and getattr(message, "sender_id", None) == self.tg_id)

    async def _resolve(self, raw):
        value = _target(raw)
        try:
            return await self._client.get_entity(value)
        except (ValueError, TypeError):
            if isinstance(value, int):
                async for dlg in self._client.iter_dialogs():
                    if dlg.id == value:
                        return dlg.entity
            raise _Problem("Не удалось найти чат. Попробуй @username или запусти прямо в нём.") from None

    async def _author(self, j, raw):
        if re.fullmatch(r"[1-9][0-9]{0,18}", raw):
            j.sender, j.who = int(raw), "ID " + raw
        elif raw.lower() in ("me", "я"):
            j.sender, j.who = self.tg_id, "Мои сообщения"
        else:
            user = await self._resolve(raw)
            if getattr(user, "title", None) or not getattr(user, "id", None):
                raise _Problem("Для фильтра нужен пользователь или его числовой ID.")
            j.sender, j.who = int(user.id), _name(user) or str(user.id)

    @loader.command()
    @loader.owner
    async def vahelp(self, message):
        """Инструкция к VetkaArchive."""
        if not self._own(message):
            return
        p = escape(self.get_prefix())
        await utils.answer(message, (
            f"{_BOOK} <b>VetkaArchive · 1.0.0</b>\n\n"
            f"<code>{p}varchive</code> — текущий чат. При ответе на сообщение "
            "можно выбрать его автора в меню.\n"
            f"<code>{p}varchive @username</code> — чат по имени, ID или ссылке t.me. "
            "Ссылка на сообщение выбирает весь чат.\n"
            f"<code>{p}varchive -1001234567890 --from @username --last 100</code>\n"
            f"<code>{p}varchive @username --dates 01.09.2026 15.12.2026 --tz America/New_York</code>\n"
            f"<code>{p}varchive --max 50</code> — вложения до 50 МБ.\n"
            f"<code>{p}vastatus</code> — ход работы.\n"
            f"<code>{p}vastop</code> — отменить и убрать временные файлы.\n\n"
            "<b>Сначала расчёт, потом подтверждение.</b> По умолчанию берутся последние "
            "100 сообщений. Даты включительно, пояс указан в меню. "
            "Настройки и статистику видно в чате запуска. Для приватности открывай меню в Избранном.\n\n"
            "ZIP отправляется только в Избранное. Распакуй каждую часть целиком и открой "
            "<code>index.html</code> в браузере или <code>read.html</code> без скриптов. "
            "Архив без пароля. Защищённые и одноразовые "
            "материалы исключаются. Исходные файлы без перекодирования. "
            "Просмотр некоторых форматов, включая TGS, требует отдельного приложения."
        ))

    @loader.command()
    @loader.owner
    async def varchive(self, message):
        """[чат] [--from автор] [--last N | --dates ДД.ММ.ГГГГ ДД.ММ.ГГГГ] — экспорт в ZIP."""
        if not self._own(message):
            return
        async with self._lock:
            old = self._active
            if old and (old.task and not old.task.done() or old.busy):
                return await utils.answer(message, "Задача уже выполняется. Команды — vastatus и vastop.")
            if not getattr(self.inline, "init_complete", False):
                return await utils.answer(message, "Нужен подключённый инлайн-бот Heroku.")
            j = None
            try:
                target, opts = _options(utils.get_args_raw(message) or "")
                chat = await self._resolve(target) if target else await message.get_chat()
                if not chat or getattr(chat, "noforwards", False):
                    raise _Problem("Чат недоступен или в нём запрещено сохранение.")
                if getattr(chat, "left", False) and not getattr(chat, "username", None):
                    raise _Problem("Нет доступа к закрытому чату.")
                entity = await self._client.get_input_entity(chat)
                ident = await self._client.get_peer_id(entity)
                me = await self._client.get_me()
                title = "Избранное" if ident == self.tg_id else (_name(chat) or str(ident))
                j = _Job(entity, title, ident, message.id if ident == message.chat_id else 0,
                         bool(getattr(me, "premium", False)), opts.get("zone", _UTC))
                if "period" in opts:
                    j.period = opts["period"]
                j.max_file = opts.get("max_file", 0)
                if opts.get("sender"):
                    await self._author(j, opts["sender"])
                if j.skip_id and message.is_reply:
                    reply = await message.get_reply_message()
                    if reply and reply.sender_id and reply.sender_id > 0:
                        j.reply_user = (reply.sender_id, _name(reply.sender) or str(reply.sender_id))
                if old:
                    old.clean()
                self._active = j
                text, buttons = self._view(j, "main")
                j.form = await self.inline.form(text=text, message=message, reply_markup=buttons,
                                                force_me=True, manual_security=True, ttl=86400)
                if not j.form:
                    raise _Problem("Не удалось открыть меню. Попробуй в Избранном.")
                self._expire_later(j)
            except Exception as exc:
                if j is not None and self._active is j:
                    j.clean()
                    self._active = None
                await utils.answer(message, _NO + " " + escape(_error(exc)))

    def _expire_later(self, j):
        if j.timer:
            j.timer.cancel()
        def expire():
            if self._active is j and not j.task:
                if j.busy:
                    self._expire_later(j)
                    return
                self._active = None
                j.clean()
        j.timer = asyncio.get_running_loop().call_later(1800, expire)

    @loader.command()
    @loader.owner
    async def vastatus(self, message):
        """Показать состояние экспорта."""
        if self._own(message):
            j = self._active
            await utils.answer(message, j.status if j and j.task and j.status else
                               ("Открыто меню VetkaArchive." if j else "Активного экспорта нет."))

    @loader.command()
    @loader.owner
    async def vastop(self, message):
        """Остановить сканирование или экспорт, закрыть меню."""
        if self._own(message):
            j = self._active
            if not j:
                return await utils.answer(message, "Активного экспорта нет.")
            await self._stop(j)
            await utils.answer(message, "Остановка запрошена." if j.task else "Меню закрыто.")

    def _btn(self, j, label, action):
        return {"text": label, "callback": self._click, "args": (j.uid, action)}

    def _input(self, j, label, hint, field):
        return {"text": label, "input": hint, "handler": self._typed, "args": (j.uid, field)}

    def _view(self, j, page):
        def b(label, action):
            return self._btn(j, label, action)
        def inp(label, hint, field):
            return self._input(j, label, hint, field)

        title = f"{_BOX} <b>VetkaArchive</b> · {escape(j.title)}\n"
        title += f"<code>{j.origin}</code> · {escape(j.who) if j.sender else 'Все авторы'}\n"
        title += f"{_period(j.period)} · {escape(str(j.zone))}\n"
        back = [b("‹ К настройкам", "main")]
        stop = [b("Закрыть", "stop")]
        if page == "period":
            rows = [[b(_PERIODS[x], "p:" + x) for x in row] for row in
                    (("day", "week"), ("month", "quarter"), ("year", "all"))]
            rows += [[b("100 последних", "p:100"), b("1000 последних", "p:1000")],
                     [inp("Последние N", "Введи количество, например 500", "n"),
                      inp("Свои даты", "01.09.2026 15.12.2026", "dates")],
                     [b("Часовой пояс", "zones")], back]
            return title + "\nОбе даты входят в выбранный период. Число N считается после фильтра по автору.", rows
        if page == "zones":
            return title + "\nВыбери пояс для дат и времени в архиве.", [
                [b("UTC", "z:UTC"), b("Москва", "z:Europe/Moscow")],
                [b("Киев", "z:Europe/Kyiv"), b("Нью-Йорк", "z:America/New_York")],
                [inp("Другой пояс", "Например Europe/Warsaw", "zone")], back]
        if page == "author":
            rows = [[b("Все", "everyone"), b("Только мои", "mine")]]
            if j.reply_user:
                rows.append([b("Автор ответа · " + j.reply_user[1][:24], "reply")])
            rows += [[inp("Ввести @username или ID", "@username или ID", "who")], back]
            return title + "\nОтбор по отправителю в этом чате. Автор пересланного оригинала не учитывается.", rows
        if page == "content":
            opts = [b(("✅ " if key in j.kinds else "▫️ ") + label, "k:" + key)
                    for key, label in _LABELS.items()]
            opts.append(b(("✅ " if j.replies else "▫️ ") + "Ответы", "replies"))
            rows = [opts[i:i+2] for i in range(0, len(opts), 2)]
            rows += [[b("Всё", "all"), b("Только текст", "text"), b("Без текста", "media")], back]
            return title + "\nТекст включает подписи и ссылки. Ответы связывают сообщения внутри одной части.", rows
        if page == "zip":
            rows = [[b("Авто", "cap:auto"), b("Один ZIP", "cap:one")],
                    [b("По 250 МБ", "cap:250"), b("По 500 МБ", "cap:500"), b("По 1 ГБ", "cap:1000")],
                    [b("Все размеры", "unlimit"), inp("Лимит на файл", "Размер в МБ, например 50", "max")],
                    [b(("✅ " if j.dedup else "▫️ ") + "Убирать повторы", "dedup")], back]
            return title + "\n" + self._zip_info(j) + (
                "\n\nКаждая часть открывается отдельно. Один файл между частями не делится. "
                "Повторы определяются по ID Telegram в пределах части, без потери сообщений."
            ), rows
        if page == "review":
            why = j.blocker()
            details = "\n".join(f"{label} · <b>{j.counts[key]}</b>"
                                for key, label in _LABELS.items() if j.counts[key])
            summary = (title + f"\n{_CHART} <b>Оценка перед отправкой</b>\n"
                       f"В архиве сообщений · {j.total}\n{details}\n"
                       f"Вложений · {j.files} · {_fmt(j.bytes)}\n"
                       f"Повторов убрано · {j.duplicates}\n"
                       f"Защищено или одноразовых · {j.blocked}\n"
                       f"Вне лимита размера · {j.oversize} · без размера · {j.unknown}\n\n"
                       f"<b>Около {_fmt(j.estimate)}</b> · ZIP × {j.parts}\n"
                       f"Крупнейшая часть ≈ {_fmt(j.biggest)}\n"
                       f"Свободно на диске · {_fmt(_free(j.folder))} (по данным ОС)\n")
            if why:
                return summary + "\n" + _NO + " " + why, [back, stop]
            if j.bytes >= 50_000_000:
                summary += (f"При 5 МБ/с в обе стороны ≈ {_duration((j.bytes + j.estimate)/5e6)} "
                            "только на передачу.\n")
            return summary + (
                "\nОтправить в <b>Избранное</b>? Архив без пароля. План действует 30 минут."
            ), [[b("📥 Начать экспорт", "go")], back, stop]
        chosen = ", ".join(_LABELS[k] for k in _LABELS if k in j.kinds) or "Ничего не выбрано"
        return title + f"\n{chosen}\n{self._zip_info(j)}\n\nСначала рассчитаю размер без скачивания медиа.", [
            [b("📆 Период", "period"), b("👤 Автор", "author")],
            [b("📂 Содержимое", "content"), b("Объём ZIP", "zip")],
            [b("📊 Рассчитать размер", "scan")], stop]

    @staticmethod
    def _zip_info(j):
        mode = "Один ZIP" if j.single else "Авторазбивка"
        max_file = _fmt(j.max_file) if j.max_file else "без фильтра"
        return f"{mode} до {_fmt(j.cap)} · файл — {max_file}"


    async def _edit(self, j, text, rows, *, progress=False):
        if self._active is not j:
            return
        try:
            result = await asyncio.wait_for(
                j.form.edit(text, reply_markup=rows), timeout=14)
            if result is False:
                raise _Problem("Не удалось обновить меню.")
        except Exception:
            # Проблема с инлайном не должна прерывать уже подтверждённую отправку.
            if not progress:
                raise _Problem("Меню недоступно. Открой varchive заново.") from None

    async def _show(self, j, page, warning=""):
        text, rows = self._view(j, page)
        if warning:
            text += "\n\n" + _NO + " " + escape(warning)
        j.page = page
        await self._edit(j, text, rows)
        if self._active is j:
            self._expire_later(j)

    async def _allow(self, call, uid):
        j = self._active
        sender = getattr(getattr(call, "from_user", None), "id", None)
        if sender != self.tg_id or not j or uid != j.uid:
            with contextlib.suppress(Exception):
                await call.answer("Меню закрыто или принадлежит другому пользователю.", show_alert=True)
            return None
        return j

    async def _typed(self, call, query, uid, field):
        j = await self._allow(call, uid)
        if not j or j.busy or j.task or j.ready:
            return
        j.busy = True
        try:
            value = query.strip()
            if field == "who":
                await self._author(j, value)
            elif field == "n":
                j.period = _number(value)
            elif field == "dates":
                j.period = _dates(value)
            elif field == "max":
                j.max_file = _number(value, 4096) * 10**6
            elif field == "zone":
                j.zone = _zone(value)
            await self._show(j, "main")
        except Exception as exc:
            await self._show(j, j.page, _error(exc))
        finally:
            j.busy = False

    async def _click(self, call, uid, action):
        j = await self._allow(call, uid)
        if not j:
            return
        if action == "stop":
            with contextlib.suppress(Exception):
                await call.answer("Останавливаю…" if j.task else "Закрыто")
            return await self._stop(j)
        if j.task or j.busy:
            return await call.answer("Уже выполняется.")
        j.busy = True
        try:
            with contextlib.suppress(Exception):
                await call.answer()
            if self._active is not j:
                return
            if action == "go":
                if j.ready and j.page == "review" and not j.blocker():
                    self._launch(j, "export")
                elif j.ready:
                    await self._show(j, "review")
                return
            if j.ready:
                if action != "main":
                    return
                j.clean()
            page = "main"
            if action == "scan":
                if not j.kinds:
                    raise _Problem("Выбери хотя бы один вид содержимого.")
                self._launch(j, "scan")
                return
            if action in ("main", "zip", "period", "content", "author", "zones"):
                page = action
            elif action.startswith("p:"):
                code = action[2:]
                j.period = int(code) if code.isdigit() else code
            elif action.startswith("z:"):
                j.zone = _zone(action[2:])
                page = "period"
            elif action.startswith("k:"):
                j.kinds ^= {action[2:]}
                page = "content"
            elif action in ("all", "text", "media"):
                j.kinds = {"all": set(_LABELS), "text": {"text"},
                           "media": set(_LABELS) - {"text"}}[action]
                page = "content"
            elif action == "replies":
                j.replies = not j.replies
                page = "content"
            elif action == "mine":
                j.sender, j.who = self.tg_id, "Мои сообщения"
            elif action == "everyone":
                j.sender, j.who = None, ""
            elif action == "reply" and j.reply_user:
                j.sender, j.who = j.reply_user
            elif action == "dedup":
                j.dedup = not j.dedup
                page = "zip"
            elif action == "unlimit":
                j.max_file = 0
                page = "zip"
            elif action.startswith("cap:"):
                arg = action[4:]
                j.single = arg == "one"
                j.cap = int(arg) * 10**6 if arg.isdigit() else j.ceiling
                page = "zip"
            await self._show(j, page)
        except Exception as exc:
            with contextlib.suppress(Exception):
                await self._show(j, j.page, _error(exc))
        finally:
            j.busy = False

    def _launch(self, j, action):
        if j.timer:
            j.timer.cancel()
        j.started, j.last_tick, j.last_check = time.monotonic(), 0, 0
        j.stopping = False
        j.status = _HOUR + " Подготовка…"
        j.task = asyncio.create_task(self._run(j, action))

    async def _stop(self, j):
        if j.task:
            if not j.stopping:
                j.stopping = True
                # Задача всегда успевает войти в try/finally.
                asyncio.get_running_loop().call_soon(j.task.cancel)
            return
        try:
            await self._finish(j, "Меню закрыто.")
        finally:
            j.clean()

    async def _finish(self, j, text):
        if self._active is not j:
            return
        j.status = text
        try:
            result = await asyncio.wait_for(j.form.edit(text, reply_markup=[]), 12)
            if result is False:
                raise _Problem("Меню недоступно.")
        except Exception:
            with contextlib.suppress(Exception):
                await self._client.send_message("me", text)
        finally:
            if self._active is j:
                self._active = None

    async def _run(self, j, action):
        keep = False
        try:
            if action == "scan":
                self._base.mkdir(exist_ok=True, mode=0o700)
                if self._base.is_symlink():
                    raise _Problem("Папка для работы не должна быть ссылкой.")
                j.setup(self._base)
                await self._scan(j)
                j.ready = True
                j.uid = secrets.token_hex(6)
                await self._show(j, "review")
                keep = True
                return
            reason = j.blocker()
            if reason:
                raise _Problem(reason)
            await self._export(j)
            text = (f"{_OK} <b>VetkaArchive · готово</b>\nВ Избранном ZIP · {j.sent}\n"
                    f"Записей в архиве · {j.written} из {j.total}\n"
                    f"Получено медиа · {_fmt(j.received)} · повторов · {j.reused}\n"
                    f"Недоступно или изменилось · {j.lost}\n"
                    f"Время · {_duration(time.monotonic() - j.started)}\n\n"
                    "Распакуй ZIP и открой <code>index.html</code>. "
                    "Упрощённый просмотр — <code>read.html</code>.")
        except asyncio.CancelledError:
            text = f"Экспорт отменён. Уже отправлено ZIP · {j.sent}."
        except Exception as exc:
            text = f"{_NO} <b>VetkaArchive</b>\n{escape(_error(exc))}\nУже отправлено ZIP · {j.sent}."
        finally:
            if not keep:
                j.clean()
            elif self._active is j:
                j.task = None
        try:
            await self._finish(j, text)
        finally:
            j.task = None

    async def _tick(self, j, line, force=False):
        now = time.monotonic()
        if j.stopping:
            raise asyncio.CancelledError()
        if force or now - j.last_check >= 2:
            j.last_check = now
            if _free(j.folder) < _RESERVE:
                raise _Problem("Достигнут резерв свободного места 128 МиБ. Выбери меньшие части.")
            room = _ram()
            while room is not None and room < 48 * _MIB:
                if time.monotonic() - now > 60:
                    raise _Problem("Мало оперативной памяти больше минуты. Экспорт остановлен.")
                j.status = _HOUR + " Мало памяти. Жду освобождения до 60 с."
                if time.monotonic() - j.last_tick > 8:
                    j.last_tick = time.monotonic()
                    await self._edit(j, j.status, [[self._btn(j, "Остановить", "stop")]], progress=True)
                await asyncio.sleep(3)
                room = _ram()
            now = time.monotonic()
        if force or now - j.last_tick >= 8:
            j.last_tick = now
            j.status = (f"{_HOUR} <b>VetkaArchive</b>\n{line}\n"
                        f"Прошло · {_duration(now - j.started)}")
            await self._edit(j, j.status, [[self._btn(j, "Остановить", "stop")]], progress=True)
        await asyncio.sleep(0)

    async def _scan(self, j):
        await self._tick(j, "Читаю историю без загрузки вложений…", True)
        start, end = _bounds(j.period, datetime.now(_UTC), j.zone)
        count, offset, tries = 0, j.skip_id, 0
        while True:
            try:
                args = {"limit": None, "offset_id": offset}
                if not offset and end:
                    args["offset_date"] = end
                async for m in self._client.iter_messages(j.entity, **args):
                    offset = m.id
                    j.seen += 1
                    if j.seen % 50 == 0:
                        await self._tick(j, f"Проверено · {j.seen}\nПодходит · {j.total}")
                    if not m.date or end and m.date >= end:
                        continue
                    if start and m.date < start:
                        break
                    if j.sender is not None and m.sender_id != j.sender:
                        continue
                    if getattr(m, "action", None):
                        continue
                    count += 1
                    j.select(m)
                    if isinstance(j.period, int) and count >= j.period:
                        break
                break
            except Exception as exc:
                tries += 1
                if tries > 3 or not await self._wait(j, exc):
                    raise
        await self._tick(j, f"Подбираю размер частей · {j.total} сообщений")
        await j.plan()

    async def _wait(self, j, exc):
        seconds = getattr(exc, "seconds", 0)
        if "Flood" in type(exc).__name__ and 0 < seconds <= 600:
            await self._tick(j, f"Пауза по запросу Telegram · {seconds} с", True)
            await asyncio.sleep(seconds + 1)
            return True
        if isinstance(exc, (TimeoutError, ConnectionError)):
            await asyncio.sleep(3)
            return True
        return False

    async def _batch(self, j, ids):
        for attempt in range(3):
            try:
                messages = await self._client.get_messages(j.entity, ids=ids)
                return {m.id: m for m in messages if m and m.chat_id == j.origin}
            except Exception as exc:
                if attempt == 2 or not await self._wait(j, exc):
                    raise

    async def _asset(self, j, archive, m, kind, key, size):
        if j.dedup:
            row = j.db.execute("SELECT path FROM known WHERE asset=?", (key,)).fetchone()
            if row:
                j.reused += 1
                return row[0]
        name = f"media/{m.id}.{_ext(m, kind)}"
        sink = _Sink(archive, name, size, j.cap)

        async def progress(value, total):
            downloaded = j.received + value
            elapsed = max(0.1, time.monotonic() - j.started - j.upload_time)
            rate = downloaded / elapsed
            eta = (" · осталось ≈ " + _duration((j.bytes - downloaded) / rate)
                   if rate > 0 and elapsed > 3 and j.bytes > downloaded else "")
            await self._tick(j, j.head + "\nСкачано · " + _fmt(downloaded) + " из ≈ " +
                             _fmt(j.bytes) + "\nВ среднем · " + _fmt(rate) + "/с" + eta)

        try:
            for attempt in range(3):
                try:
                    await self._client.download_media(m, file=sink, progress_callback=progress)
                    break
                except Exception as exc:
                    if sink.pos:
                        raise
                    if attempt < 2 and await self._wait(j, exc):
                        continue
                    if type(exc).__name__ in ("FileReferenceExpiredError", "MediaEmptyError",
                                              "FileReferenceInvalidError", "MessageIdInvalidError"):
                        return ""
                    raise
        finally:
            sink.close()
        if not sink.pos:
            return ""
        if sink.pos != size:
            raise _Problem("Размер вложения не совпал. Неполная часть не отправлена.")
        j.received += sink.pos
        if j.dedup:
            j.db.execute("INSERT INTO known VALUES(?,?)", (key, name))
        return name

    async def _part(self, j, archive, rows, cursor, part):
        j.db.execute("DELETE FROM known")
        count = 0
        while True:
            page = cursor.fetchmany(80)
            if not page:
                break
            since = time.monotonic() - j.last_fetch
            if since < 1.15:
                await asyncio.sleep(1.15 - since)
            j.last_fetch = time.monotonic()
            batch = await self._batch(j, [a[0] for a in page])
            for mid, kind, key, size in page:
                j.done += 1
                j.head = f"Часть {part}/{j.parts} · сообщений {j.done}/{j.total}"
                await self._tick(j, j.head + "\nСкачано · " + _fmt(j.received))
                m = batch.get(mid)
                if (not m or _hidden(m) or getattr(m, "action", None)
                        or j.sender is not None and m.sender_id != j.sender):
                    j.lost += 1
                    continue
                path, note = "", ""
                if kind:
                    if _media(m) != (kind, key, size):
                        j.lost += 1
                        continue
                    path = await self._asset(j, archive, m, kind, key, size)
                    if not path:
                        note = "Вложение недоступно"
                        j.lost += 1
                rec = _record(m, j, kind, path, note)
                if not (rec["text"] or path or note):
                    j.lost += 1
                    continue
                if count:
                    rows.write(b",\n")
                rows.write(_json(rec))
                count += 1
        if not count:
            return False
        await self._tick(j, f"Собираю просмотрщик · часть {part}/{j.parts}")
        rows.seek(0)
        info = {"title": j.title, "zone": str(j.zone), "part": part, "parts": j.parts,
                "period": _period(j.period), "labels": _LABELS}
        entry = zipfile.ZipInfo("index.html", time.localtime()[:6])
        entry.compress_type = zipfile.ZIP_DEFLATED
        with archive.open(entry, "w") as html:
            html.write(_PAGE_START.encode("utf-8"))
            html.write(_json(info) + b',"items":[')
            while True:
                block = rows.read(128 * 1024)
                if not block:
                    break
                html.write(block)
                await self._tick(j, f"Собираю просмотрщик · часть {part}/{j.parts}")
            html.write(_PAGE_END.encode("utf-8"))
        rows.seek(0)
        simple = zipfile.ZipInfo("read.html", time.localtime()[:6])
        simple.compress_type = zipfile.ZIP_DEFLATED
        with archive.open(simple, "w") as out:
            out.write((_SIMPLE_HEAD + escape(j.title) + "</h2>").encode("utf-8", "replace"))
            for idx, line in enumerate(rows):
                out.write(_simple(json.loads(line.rstrip(b",\n"))))
                if idx % 100 == 0:
                    await self._tick(j, f"Готовлю текстовую версию · часть {part}/{j.parts}")
            out.write(b"</body></html>")
        j.written += count
        return True

    async def _export(self, j):
        j.written = j.last_fetch = j.upload_time = 0
        stamp = datetime.now(_UTC).strftime("%Y%m%d_%H%M%S")
        await self._tick(j, "Проверяю доступ и готовлю ZIP…", True)
        for part in range(1, j.parts + 1):
            chat = await self._client.get_entity(j.entity)
            if not chat or getattr(chat, "noforwards", False):
                raise _Problem("Доступ к сохранению в этом чате закрыт.")
            suffix = f"_{part:02d}-of-{j.parts:02d}" if j.parts > 1 else ""
            path = j.folder / f"VetkaArchive_{stamp}{suffix}.zip"
            cur = j.db.execute("SELECT id,kind,asset,size FROM items WHERE part=? ORDER BY id",
                               (part,))
            with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
                with (j.folder / "rows.dat").open("w+b") as rows:
                    valid = await self._part(j, zf, rows, cur, part)
            (j.folder / "rows.dat").unlink(missing_ok=True)
            if not valid:
                path.unlink()
                continue
            archive_size = path.stat().st_size
            if archive_size > j.cap:
                raise _Problem("Итоговый ZIP превысил выбранный размер. Уменьши период или объём части.")
            caption = (f"VetkaArchive · {j.title}\nЧасть {part}/{j.parts} · {_fmt(archive_size)}\n"
                       "Распакуй ZIP. Открой index.html в браузере или read.html без скриптов.")
            start = time.monotonic()

            async def upload(now, total):
                pct = min(100, int(now * 100 / max(1, total)))
                speed = now / max(0.1, time.monotonic() - start)
                eta = _duration((total - now) / speed) if speed and now else "считаю…"
                await self._tick(j, f"В Избранное · {part}/{j.parts} · {pct}%\n"
                                 f"{_fmt(now)} из {_fmt(total)} · {_fmt(speed)}/с\n"
                                 f"До конца отправки части ≈ {eta}")

            await self._tick(j, f"Отправляю в Избранное · {part}/{j.parts} · {_fmt(archive_size)}")
            sent = await self._client.send_file("me", str(path), force_document=True,
                                                caption=caption, parse_mode=None,
                                                progress_callback=upload)
            if not getattr(sent, "id", None):
                raise _Problem("Telegram не подтвердил отправку файла.")
            j.upload_time += time.monotonic() - start
            j.sent += 1
            path.unlink()
            j.db.commit()
        if not j.sent:
            raise _Problem("После проверки не осталось доступных сообщений.")


# Автономная страница. Ни внешних библиотек, ни сетевых запросов за аватарами.
_SIMPLE_HEAD = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none'">
<title>VetkaArchive · Переписка</title><style>
body{max-width:780px;margin:auto;padding:16px;background:#edf3f4;color:#183844;font:16px/1.5 system-ui;overflow-wrap:anywhere}
article{white-space:pre-wrap;background:white;border-radius:16px;margin:10px 10% 10px 0;padding:12px}
article.own{background:#d7f7e6;margin:10px 0 10px 10%}article:target{outline:2px solid #26937f}
small{display:block;color:#526c75}b,a{color:#016958}</style></head><body><h2>"""

_PAGE_START = r"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file: data:; media-src 'self' file:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer">
<title>VetkaArchive</title>
<style>
*{box-sizing:border-box}
:root{color-scheme:light;--paper:#e8efef;--bar:#fafffe;--line:#cbdcdb;--txt:#142f39;--muted:#567178;--green:#007461;--out:#ccf3dc;--in:#fff;--soft:#e8f1f0;--shadow:0 2px 5px #163e4210;--chip:#ffffffd9;--focus:#e99742}
:root.dark{color-scheme:dark;--paper:#0e1d28;--bar:#172b36;--line:#2a4450;--txt:#e5f2f4;--muted:#97b4bd;--green:#75e3c1;--out:#164c47;--in:#203743;--soft:#203943;--shadow:0 2px 5px #08151c54;--chip:#152c39ed;--focus:#f9bb73}
body{margin:0;background:var(--paper);color:var(--txt);font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif}
button,input,select{font:inherit;color:inherit}
button,select{cursor:pointer}
button{display:inline-flex;align-items:center;justify-content:center;border:0;background:transparent;border-radius:12px;gap:6px;min-height:36px;padding:6px 10px}
button:hover{background:var(--soft)}button:disabled{opacity:.4;cursor:default}
button:focus-visible,input:focus-visible,select:focus-visible,a:focus-visible{outline:3px solid var(--focus);outline-offset:2px}
svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linejoin:round;stroke-linecap:round;flex:none}
header{position:sticky;top:0;z-index:3;background:var(--bar);border-bottom:1px solid var(--line);box-shadow:var(--shadow)}
.wrap{max-width:900px;margin:auto;padding:0 24px}
.line{display:flex;align-items:center;gap:12px}
.top{padding:17px 0 14px}
#mark,.avatar{display:grid;place-items:center;font-weight:700;color:white;flex:none;letter-spacing:.02em}
#mark{background:linear-gradient(145deg,#19aa8a,#3366a2);height:44px;width:44px;border-radius:50%;font-size:16px}
.head{flex:1;min-width:0} h1{font-size:18px;line-height:1.35;margin:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#sub{font-size:12px;color:var(--muted);margin-top:2px}
.logo{display:flex;gap:7px;align-items:center;color:var(--green);font-size:15px;font-weight:700}
#theme{color:var(--muted);padding:8px}
.tools{gap:9px;padding-bottom:14px}
.search{display:flex;align-items:center;gap:9px;padding:0 12px;flex:1;min-width:0;background:var(--soft);border-radius:12px;color:var(--muted)}
input{min-width:0;background:transparent;border:none;padding:9px 0;width:100%;color:var(--txt)}
input::placeholder{color:var(--muted)}
select{min-height:40px;padding:6px 10px;border:1px solid var(--line);border-radius:12px;background:var(--bar);max-width:38%}
main{padding-top:14px!important;padding-bottom:30px!important}
.day{margin:11px auto 18px;width:max-content;max-width:100%;padding:5px 14px;border-radius:24px;color:var(--muted);background:var(--chip);font-size:12px;font-weight:600}
.msg{display:flex;align-items:end;gap:9px;margin:9px 0;scroll-margin:158px 0 90px;min-width:0}
.msg.me{justify-content:flex-end}
.avatar{width:31px;height:31px;border-radius:50%;font-size:11px;margin-bottom:1px}
.card{border-radius:17px 17px 17px 5px;background:var(--in);box-shadow:var(--shadow);padding:10px 14px 8px;max-width:min(76%,610px);white-space:pre-wrap;overflow-wrap:anywhere;min-width:105px}
.me .card{background:var(--out);border-radius:17px 17px 5px 17px}
.focus .card{outline:3px solid var(--focus)}
.author{font-size:13px;font-weight:650;color:var(--green);margin-bottom:3px}
.clock{font-size:11px;margin:4px 0 0;text-align:right;color:var(--muted);font-variant-numeric:tabular-nums}
.card a{color:var(--green);text-underline-offset:2px}
.quote{background:#739da425;display:block;text-align:left;width:100%;border-radius:4px 9px 9px 4px;border-left:3px solid var(--green);font-size:13px;min-height:0;margin:3px 0 8px;padding:6px 10px;max-width:100%}
.quote span,.quote b{display:block;max-width:100%;white-space:nowrap;text-overflow:ellipsis;overflow:hidden}
.quote b{color:var(--green)}
.media{max-width:100%;margin:5px 0}
.photo,video{display:block;max-width:100%;max-height:370px;border-radius:12px;object-fit:contain}
.photo{cursor:zoom-in}.sticker{max-width:min(180px,100%);max-height:175px}.round{border-radius:50%;max-width:min(260px,100%);aspect-ratio:1}
audio{display:block;width:310px;max-width:100%;height:42px}
.file{display:flex;align-items:center;gap:6px;font-size:13px;padding:6px 0 2px}
.note{font-size:13px;color:var(--muted)}
.warn{padding:18px;text-align:center}
footer{position:sticky;bottom:0;background:var(--bar);border-top:1px solid var(--line);z-index:2;padding:8px 0 calc(8px + env(safe-area-inset-bottom))}
footer .line{justify-content:space-between;gap:6px}.arrows{gap:3px}
footer button{padding:6px 8px;color:var(--green)}
#count{color:var(--muted);font-size:13px;text-align:center}
dialog{border:0;padding:0;background:transparent;max-width:95vw;overflow:visible}
dialog::backdrop{background:#071823ee}
#full{display:block;max-height:84vh;max-width:94vw;border-radius:12px}
#dismiss{position:absolute;right:6px;top:6px;background:#17343d;color:white;border-radius:50%;width:36px}
@media(max-width:600px){.wrap{padding-inline:12px}.top{gap:9px;padding:12px 0}.logo{display:none}h1{font-size:16px}.tools{padding-bottom:11px}.avatar{width:25px;height:25px;font-size:10px}.msg{gap:6px}.card{max-width:85%;padding:9px 11px 6px}#sub{font-size:11px}.search{padding:0 9px;gap:5px}input,select{font-size:14px}select{max-width:37%;padding:6px}.search svg{width:17px}#count{font-size:11px}footer button{padding:6px}}
</style></head>
<body><header><div class="wrap">
<div class="top line"><div id="mark"></div><div class="head"><h1 id="title">VetkaArchive</h1><div id="sub"></div></div>
<div class="logo"><svg viewBox="0 0 24 24"><path d="M4 8v12h16V8M3 4h18v4H3zM9 12h6"/></svg> VetkaArchive</div>
<button id="theme" aria-label="Сменить тему"><svg viewBox="0 0 24 24"><path d="M20 15A9 9 0 0 1 9 4a9 9 0 1 0 11 11Z"/></svg></button></div>
<div class="tools line"><label class="search"><svg viewBox="0 0 24 24"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
<input id="q" type="search" placeholder="Поиск по переписке" aria-label="Поиск по тексту, имени или файлу"></label><select id="kind" aria-label="Тип вложения"><option value="">Все сообщения</option></select></div></div></header>
<main class="wrap" id="feed"><div class="warn">Если переписка не появилась, распакуй ZIP целиком и открой <a href="read.html">read.html</a> или открой index.html в браузере с JavaScript.</div></main>
<footer><div class="wrap line"><div class="line arrows"><button id="first" aria-label="В начало"><svg viewBox="0 0 24 24"><path d="M6 5v14M18 5l-7 7 7 7"/></svg></button><button id="prev" aria-label="Предыдущая страница"><svg viewBox="0 0 24 24"><path d="m15 5-7 7 7 7"/></svg></button></div>
<div id="count" aria-live="polite"></div><div class="line arrows"><button id="next" aria-label="Следующая страница"><svg viewBox="0 0 24 24"><path d="m9 5 7 7-7 7"/></svg></button><button id="last" aria-label="В конец"><svg viewBox="0 0 24 24"><path d="M18 5v14M6 5l7 7-7 7"/></svg></button></div></div></footer>
<dialog id="zoom"><img alt="Увеличенная фотография" id="full"><button id="dismiss" aria-label="Закрыть">✕</button></dialog>
<script id="data" type="application/json">{"info":"""

_PAGE_END = r"""]}</script>
<script>
'use strict';
const $=id=>document.getElementById(id);
const {info,items}=JSON.parse($('data').textContent);
$('data').remove();
const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e};
function initials(name){return name.trim().split(/\s+/).slice(0,2).map(x=>Array.from(x)[0]||'').join('').toUpperCase()}
function niceDay(date){const [y,m,d]=date.split('-');return Number(d)+' '+['января','февраля','марта','апреля','мая','июня','июля','августа','сентября','октября','ноября','декабря'][+m-1]+' '+y}
const levels=['#286497','#73539b','#13836f','#ae553a','#536784'];
const pretty=n=>n.toLocaleString('ru-RU');
const map=new Map(items.map((m,i)=>[m.id,i]));
const types=new Set(items.map(m=>m.kind||'text'));
for(const [k,v] of Object.entries(info.labels))if(types.has(k))$('kind').add(new Option(k==='text'?'Без вложений':v,k));
document.title=info.title+' · VetkaArchive';
$('title').textContent=info.title;
$('mark').textContent=initials(info.title);
$('sub').textContent=pretty(items.length)+' сообщ. · '+info.zone+(info.parts>1?' · '+info.part+'/'+info.parts:'');
document.documentElement.classList.toggle('dark',matchMedia('(prefers-color-scheme: dark)').matches);
$('theme').onclick=()=>document.documentElement.classList.toggle('dark');
$('zoom').onclick=()=>$('zoom').close();
function rich(parent,s){
  let start=0;
  for(const hit of s.matchAll(/https?:\/\/[^\s<>"']+/gi)){
    const url=hit[0].replace(/[.,!?]+$/,'');
    parent.append(s.slice(start,hit.index));
    const a=el('a','',url);a.href=url;a.target='_blank';a.rel='noreferrer noopener';parent.append(a);
    start=hit.index+url.length;
  }
  parent.append(s.slice(start));
}
function attach(m){
  const box=el('div','media'),k=m.kind,p=m.path;
  let node;
  if(/\.(png|jpg|gif|webp)$/.test(p)){
    node=el('img','photo'+(k==='sticker'?' sticker':''));
    node.alt=info.labels[k];node.loading='lazy';node.onclick=()=>{$('full').src=p;$('zoom').showModal()};
  }else if(/\.(mp4|mov|webm)$/.test(p)){
    node=el('video',k);node.controls=true;node.preload='none';node.playsInline=true;
  }else if(/\.(mp3|ogg|wav|aac|opus|flac|m4a)$/.test(p)){
    node=el('audio');node.controls=true;node.preload='none';
  }
  if(node){node.src=p;box.append(node)}
  const a=el('a','file','↓ '+(m.label||info.labels[k]+' · '+p.split('.').pop().toUpperCase()));
  a.href=p;a.download=p.slice(6);box.append(a);return box;
}
function bubble(m){
  const row=el('div','msg'+(m.out?' me':''));row.id='m'+m.id;
  if(!m.out){const av=el('span','avatar',initials(m.name));av.style.background=levels[m.name.charCodeAt(0)%levels.length];row.append(av)}
  const box=el('article','card');
  if(!m.out)box.append(el('div','author',m.name));
  if(m.reply){
    const src=items[map.get(m.reply)];
    if(src){const q=el('button','quote');q.append(el('b','',src.name),el('span','',src.text||src.label||info.labels[src.kind]||'Сообщение'));q.onclick=()=>jump(m.reply);box.append(q)}
    else box.append(el('div','note','Ответ на сообщение вне этой части'));
  }
  if(m.path)box.append(attach(m));
  if(m.note)box.append(el('div','note',m.note));
  if(m.text){const txt=el('div');rich(txt,m.text);box.append(txt)}
  box.append(el('div','clock',m.date.slice(11)));row.append(box);return row;
}
let shown=items,page=0,timer=0;
const step=100;
function draw(p=0,id=0){
  const max=Math.max(0,Math.ceil(shown.length/step)-1);
  page=Math.max(0,Math.min(max,p));
  const start=page*step,batch=shown.slice(start,start+step);
  const feed=$('feed');feed.replaceChildren();let day='';
  for(const m of batch){
    if(day!==m.date.slice(0,10)){day=m.date.slice(0,10);feed.append(el('div','day',niceDay(day)))}
    feed.append(bubble(m));
  }
  if(!batch.length)feed.append(el('div','warn','Ничего не найдено. Попробуй другой запрос или фильтр.'));
  $('count').textContent=batch.length?pretty(start+1)+'–'+pretty(start+batch.length)+' из '+pretty(shown.length):'0 сообщений';
  $('first').disabled=$('prev').disabled=page===0;
  $('next').disabled=$('last').disabled=page===max;
  if(id&&$('m'+id)){$('m'+id).classList.add('focus');$('m'+id).scrollIntoView({block:'center'})}
  else window.scrollTo(0,0);
}
function jump(id){clearTimeout(timer);$('q').value=$('kind').value='';shown=items;draw(Math.floor(map.get(id)/step),id)}
function filter(){
  const q=$('q').value.trim().toLowerCase(),kind=$('kind').value;
  shown=items.filter(m=>(!kind||(m.kind||'text')===kind)&&(!q||[m.name,m.text,m.label,m.date].some(t=>t.toLowerCase().includes(q))));
  draw();
}
$('q').oninput=()=>{clearTimeout(timer);timer=setTimeout(filter,160)};
$('kind').onchange=filter;
$('first').onclick=()=>draw(0);
$('prev').onclick=()=>draw(page-1);
$('next').onclick=()=>draw(page+1);
$('last').onclick=()=>{draw(Infinity);window.scrollTo(0,document.body.scrollHeight)};
draw();
</script></body></html>"""

