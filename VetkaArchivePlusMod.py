# meta developer: @dima_vetvistiy
# meta banner: https://i.ibb.co/LzxQnw6b/50-F38-A00-583-B-4907-A5-E6-8-E320-E71-C9-C9.png
# scope: heroku_only

__version__ = (1, 0, 2)
import copy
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
import datetime as dt
import html
from herokutl.tl.types import User
ICON = '<tg-emoji emoji-id="5433653135799228968">📁</tg-emoji>'
OK = '<tg-emoji emoji-id="5427009714745517609">✅</tg-emoji>'
def _export_target(value):
    value = value.strip()
    if re.fullmatch(r'\d{1,20}', value):
        return int(value)
    if re.fullmatch(r'@?[A-Za-z][A-Za-z0-9_]{2,31}', value):
        return '@' + value.lstrip('@')
    raise ValueError('Укажи @username или числовой ID пользователя.')
def _export_name(user):
    return ' '.join(filter(None, (getattr(user, 'first_name', None),
                                   getattr(user, 'last_name', None)))) or str(user.id)
def _export_date(value):
    if not isinstance(value, dt.datetime):
        return 'неизвестно'
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
def _one_line(value):
    return str(value).replace('\r', ' ').replace('\n', ' ')
def _export_media(msg):
    for attr, label in (
        ('sticker', 'Стикер'), ('gif', 'GIF'), ('voice', 'Голосовое сообщение'),
        ('video_note', 'Видеокружок'), ('photo', 'Фотография'),
        ('video', 'Видео'), ('audio', 'Аудио'), ('poll', 'Опрос'),
        ('contact', 'Контакт'), ('geo', 'Геопозиция'), ('document', 'Документ'),
    ):
        if getattr(msg, attr, None):
            return label
    media = getattr(msg, 'media', None)
    if media and type(media).__name__ not in ('MessageMediaEmpty', 'MessageMediaWebPage'):
        return 'Медиа: ' + type(media).__name__
    return None
def _export_record(msg, own_id, own_name, other_id, other_name):
    sender = getattr(msg, 'sender_id', None)
    if getattr(msg, 'out', False) or sender == own_id:
        author = own_name + ' (я)'
    elif sender == other_id:
        author = other_name
    elif sender is not None:
        author = 'ID ' + str(sender)
    else:
        author = other_name if not getattr(msg, 'action', None) else 'Служебное сообщение'
    head = f'[{_export_date(getattr(msg, "date", None))}] {_one_line(author)} | ID сообщения: {msg.id}'
    lines = [head]
    if getattr(msg, 'reply_to_msg_id', None):
        lines.append(f'  Ответ на сообщение: {msg.reply_to_msg_id}')
    if getattr(msg, 'edit_date', None):
        lines.append('  Изменено: ' + _export_date(msg.edit_date))
    action = getattr(msg, 'action', None)
    if action:
        lines.append('  [Служебное событие: ' + type(action).__name__ + ']')
    media = _export_media(msg)
    if media:
        lines.append('  [' + media + ' — без вложения]')
    text = getattr(msg, 'raw_text', None) or getattr(msg, 'message', None) or ''
    if text:
        lines.extend('  ' + line for line in str(text).splitlines())
    if len(lines) == 1:
        lines.append('  [Нет доступного текста]')
    return '\n'.join(lines) + '\n\n'
from difflib import SequenceMatcher
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from herokutl import utils as tg_utils
_timesearch_ICON = '<tg-emoji emoji-id="5431449001532594346">⚡️</tg-emoji>'
MAX_SCAN = 3000
MAX_RESULTS = 30
PAGE = 5
TTL = 600
UTC = timezone.utc
HELP = '''<b>VetkaTimeSearch | v1.0.0</b>
<i>Поиск сообщений в доступной истории Telegram.</i>

<code>.vtime 13.12.2026 15:30</code> — ближайшие сообщения к указанному времени.
<code>.vtime 13.12.2026</code> — сообщения за день.
<code>.vtime @username</code> — сообщения отправителя в текущем чате.
<code>.vtime --text "примерный текст"</code> — поиск похожего текста.
<code>.vtime --link https://example.com</code> — поиск ссылки в тексте или скрытой гиперссылке.
<code>.vtime https://t.me/channel/123</code> — открыть конкретное сообщение.
<code>.vtime 13.12.2026 15:30 --from @username --text "привет" --window 120</code> — совместить фильтры; окно ±120 минут.
<code>.vtime --chat @group --from @username</code> — поиск в другом чате, запускать из «Избранного».
<code>.vtime --chat -1001234567890 --text "текст"</code> — поиск по ID чата.
<code>.vtime --limit 15</code> — число результатов (1–30), с другим условием.
<code>.vtimehelp</code> — инструкция.
<code>.vtimetz America/New_York</code> — часовой пояс IANA (без аргумента — текущий).

<i>По умолчанию точное время ищется в пределах ±60 минут при дополнительных фильтрах; без фильтров — ближайшие сообщения по обе стороны. Без даты проверяется до 3000 последних сообщений. При нечётком совпадении проверяются первые 200 слов сообщения (точное совпадение — по всему тексту). Удалённые сообщения недоступны. Результаты видны в чате вызова; поиск в другом чате разрешён только из «Избранного».</i>'''
def _normalize(value):
    return ' '.join(re.findall(r'\w+', (value or '').casefold().replace('ё', 'е')))
def _score(query, text):
    q, t = _normalize(query), _normalize(text)
    if not q or not t:
        return 0.0
    if q in t:
        return 1.0
    if len(q) < 4:
        return 0.0
    qw, tw = q.split(), t.split()
    # Compare bounded windows of similar length, not entire long messages.
    tw = tw[:200]
    if len(qw) == 1:
        return max((SequenceMatcher(None, q, word, autojunk=False).ratio() for word in tw), default=0.0)
    best = 0.0
    matcher = SequenceMatcher(None, "", q, autojunk=False)
    for size in {max(1, len(qw)-1), len(qw), len(qw)+1}:
        for i in range(max(0, len(tw)-size+1)):
            part = ' '.join(tw[i:i+size])
            matcher.set_seq1(part)
            if matcher.real_quick_ratio() >= max(.70, best) and matcher.quick_ratio() >= max(.70, best):
                best = max(best, matcher.ratio())
            if best >= .95:
                return best
    return best
def _message_link(value):
    try:
        p = urlsplit(value if '://' in value else 'https://' + value)
        if p.scheme not in ('https', 'http') or p.hostname not in ('t.me', 'telegram.me') or p.username or p.password or p.port is not None:
            return None
    except ValueError:
        return None
    parts = p.path.strip('/').split('/')
    if parts and parts[0] == 's':
        parts = parts[1:]
    if len(parts) in (3, 4) and parts[0] == 'c' and all(x.isdigit() for x in parts[1:]):
        return int('-100' + parts[1]), int(parts[-1])
    if len(parts) in (2, 3) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{3,31}', parts[0]) and all(x.isdigit() for x in parts[1:]):
        return '@' + parts[0], int(parts[-1])
    return None
def _chat_arg(value):
    if re.fullmatch(r'-?\d+', value):
        return int(value)
    link = _message_link(value)
    if link:
        return link[0]
    if re.match(r'(?i)^(?:https?://)?(?:t\.me|telegram\.me)/', value):
        p = urlsplit(value if '://' in value else 'https://' + value)
        part = p.path.strip('/')
        if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{3,31}', part):
            return '@' + part
        raise ValueError('Нужна ссылка на публичный чат или его полный ID. Приглашения не используются.')
    if re.fullmatch(r'@?[A-Za-z][A-Za-z0-9_]{3,31}', value):
        return '@' + value.lstrip('@')
    raise ValueError('Неверный ID, username или ссылка чата.')
def _parse(raw, tz):
    try:
        tokens = shlex.split(raw)
    except ValueError:
        raise ValueError('Проверь кавычки в запросе.') from None
    opts = dict(chat=None, sender=None, link=None, text=None, date=None, clock=None, window=60, limit=10, direct=None)
    if len(tokens) == 1 and _message_link(tokens[0]):
        opts['direct'] = _message_link(tokens[0]); return opts
    flags = {'--chat':'chat', '--from':'sender', '--link':'link', '--text':'text', '--window':'window', '--limit':'limit'}
    bare = []
    seen = set()
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in flags:
            key = flags[tok]
            if key in seen or i+1 >= len(tokens) or tokens[i+1].startswith('--'):
                raise ValueError('Не указан параметр или повторён фильтр: ' + tok)
            seen.add(key); opts[key] = tokens[i+1]; i += 2; continue
        if tok.startswith('--'):
            raise ValueError('Неизвестный фильтр: ' + tok)
        if re.fullmatch(r'\d{1,2}\.\d{1,2}\.\d{4}', tok) or re.fullmatch(r'\d{4}-\d{2}-\d{2}', tok):
            if opts['date']: raise ValueError('Укажи одну дату.')
            opts['date'] = datetime.strptime(tok, '%d.%m.%Y' if '.' in tok else '%Y-%m-%d').date()
        elif re.fullmatch(r'\d{1,2}:\d{2}(?::\d{2})?', tok):
            if opts['clock']: raise ValueError('Укажи одно время.')
            opts['clock'] = datetime.strptime(tok, '%H:%M:%S' if tok.count(':') == 2 else '%H:%M').time()
        elif re.fullmatch(r'@[A-Za-z0-9_]+', tok) and not opts['sender']:
            opts['sender'] = tok
        elif re.match(r'(?i)^(?:https?://|t\.me/|www\.)', tok) and not opts['link']:
            opts['link'] = tok
        else:
            bare.append(tok)
        i += 1
    if bare:
        if opts['text']: raise ValueError('Укажи текст только один раз.')
        opts['text'] = ' '.join(bare)
    if opts['clock'] and not opts['date']:
        opts['date'] = datetime.now(tz).date()
    for k, lo, hi in [('window',1,1440), ('limit',1,MAX_RESULTS)]:
        try: opts[k] = int(opts[k])
        except (TypeError, ValueError): raise ValueError('Числовой параметр: --' + k) from None
        if not lo <= opts[k] <= hi: raise ValueError(f'--{k}: от {lo} до {hi}.')
    if opts['text'] and len(opts['text']) > 180: raise ValueError('Текст поиска — до 180 символов.')
    if opts['link'] and len(opts['link']) > 1000: raise ValueError('Слишком длинная ссылка.')
    if not any(opts[k] for k in ('date','sender','link','text')): raise ValueError('Укажи дату, время, отправителя, ссылку или текст.')
    if opts['chat']: opts['chat'] = _chat_arg(opts['chat'])
    if opts['sender']: opts['sender'] = _chat_arg(opts['sender'])
    return opts
def _timesearch_bounds(opts, tz):
    if not opts['date']: return None, None, None
    day = opts['date']
    if opts['clock'] is not None:
        local = datetime.combine(day, opts['clock'], tzinfo=tz)
        # Reject nonexistent local times at a daylight-saving transition.
        target = local.astimezone(UTC)
        if target.astimezone(tz).replace(tzinfo=None) != local.replace(tzinfo=None):
            raise ValueError('Это местное время не существует из-за перевода часов.')
        delta = timedelta(minutes=opts['window'])
        return target-delta, target+delta, target
    return (datetime.combine(day, datetime.min.time(), tzinfo=tz).astimezone(UTC),
            datetime.combine(day+timedelta(days=1), datetime.min.time(), tzinfo=tz).astimezone(UTC), None)
def _url_match(message, query):
    # Match literal links and URL entities, never fetch a URL.
    q = query.strip().removeprefix('https://').removeprefix('http://').rstrip('/')
    if not q: return False
    text = getattr(message, 'raw_text', '') or ''
    urls = [getattr(e, 'url', '') for e in (getattr(message, 'entities', None) or [])]
    urls += re.findall(r'(?i)(?:https?://|www\.|t\.me/)[^\s<>"\']+', text)
    for u in urls:
        if not u: continue
        normalized = u.removeprefix('https://').removeprefix('http://').rstrip('.,;!?)]/')
        if q in normalized: return True
    return False
def _timesearch_date(message):
    d = message.date
    return d.replace(tzinfo=UTC) if d.tzinfo is None else d.astimezone(UTC)
def _link(entity, mid):
    # Public and private supergroups/channels; legacy groups and DMs do not
    # have a portable t.me message link.
    if type(entity).__name__ not in ('Channel', 'ChannelForbidden'):
        return None
    username = getattr(entity, 'username', None)
    if not username:
        username = next((x.username for x in getattr(entity, 'usernames', None) or [] if getattr(x, 'active', False)), None)
    if username and re.fullmatch(r'[A-Za-z0-9_]+', username):
        return f'https://t.me/{username}/{mid}'
    return f'https://t.me/c/{entity.id}/{mid}'

@loader.tds
class VetkaArchivePlusMod(loader.Module):
    """Архив и поиск. .vap — обзор команд."""
    strings = {"name": "VetkaArchivePlus"}
    _previous = {'VetkaArchiveMod': [], 'VetkaExportMod': [], 'VetkaTimeSearchMod': ['timezone']}

    def _migrate(self):
        if self.get("migrated_v2", False):
            return
        missing = None  # Heroku deep-copies default values.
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
        self.set("migrated_v2", True)

    async def client_ready(self):
        conflicts = [type(m).__name__ for m in self.allmodules.modules if type(m).__name__ in self._previous]
        if conflicts:
            raise loader.LoadError("Сначала выгрузи отдельные модули: " + ", ".join(conflicts))
        self._migrate()
        self._started_parts = []
        try:
            await self._archive_client_ready()
            self._started_parts.append(self._archive_on_unload)
            await self._export_client_ready()
            self._started_parts.append(self._export_on_unload)
            await self._timesearch_client_ready()

        except BaseException:
            await self.on_unload()
            raise

    async def on_unload(self):
        while getattr(self, "_started_parts", None):
            await self._started_parts.pop()()

    @loader.command()
    @loader.owner
    async def vap(self, message):
        """Архив и поиск — команды и состояние."""
        text = '<b>VetkaArchivePlus · 1.0.2</b>\n\n<b>Архив ZIP</b>\n<code>.varchive</code> · <code>.vastatus</code> · <code>.vastop</code> · <code>.vahelp</code>\n\n<b>Экспорт TXT</b>\n<code>.vexport</code> · <code>.vexportcancel</code> · <code>.vexporthelp</code>\n\n<b>Поиск</b>\n<code>.vtime</code> · <code>.vtimetz</code> · <code>.vtimehelp</code>'
        busy = self._active or (self._ve_job and not self._ve_job.done()) or self._search_lock.locked()
        text += "\n\n" + ("Есть активные задачи" if busy else "Нет активных задач")
        await utils.answer(message, text)

    async def _archive_client_ready(self):
        self._active = None
        self._archive_start_lock = asyncio.Lock()
        self._base = Path(utils.get_base_dir()).resolve() / (".vetka_archive_" + str(self.tg_id))
        if self._base.is_dir() and not self._base.is_symlink():
            for p in self._base.glob("work-*"):
                if re.fullmatch(r"work-[a-zA-Z0-9_-]{8,24}", p.name) and not p.is_symlink():
                    shutil.rmtree(p, ignore_errors=True)

    async def _archive_on_unload(self):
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
        if self._archive_start_lock.locked():
            return await utils.answer(message, "Архив уже открывается. Подожди до 45 секунд.")
        try:
            await asyncio.wait_for(self._open_archive(message), timeout=45)
        except asyncio.TimeoutError:
            await utils.answer(message, "Не удалось открыть архив за 45 секунд. Повтори команду.")

    async def _open_archive(self, message):
        async with self._archive_start_lock:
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
            except asyncio.CancelledError:
                if j is not None and self._active is j:
                    self._active = None
                    j.clean()
                raise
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
                               ("Открыто меню VetkaArchive. Проверь также Избранное." if j else ("Открываю архив…" if self._archive_start_lock.locked() else "Активного экспорта нет.")))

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
        try:
            await self._edit(j, text, rows)
        except _Problem:
            if self._active is not j:
                return
            j.uid = secrets.token_hex(6)
            _, rows = self._view(j, page)
            form = await asyncio.wait_for(self.inline.form(
                text=text, message=self.tg_id, reply_markup=rows,
                force_me=True, manual_security=True, ttl=86400), timeout=20)
            if not form:
                raise _Problem("Не удалось восстановить меню в Избранном.")
            j.form = form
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

    async def _export_client_ready(self):
        self._ve_me = await self._client.get_me()
        self._ve_job = None

    def _private_owner(self, message):
        return (bool(getattr(message, 'out', False)) and
                getattr(message, 'chat_id', None) == self._ve_me.id)

    async def _export_edit(self, message, text):
        try:
            await message.edit(text, parse_mode='html', link_preview=False)
        except asyncio.CancelledError:
            raise
        except Exception:
            # A failed progress edit must not interrupt the export.
            pass

    @loader.command()
    @loader.owner
    async def vexport(self, message):
        """<@username или ID> — выгрузить личную переписку в Избранное."""
        if not self._private_owner(message):
            if getattr(message, 'out', False):
                await self._export_edit(message, '🔒 Используй .vexport только в Избранном.')
            return
        if self._ve_job is not None:
            return await self._export_edit(message, '⏳ Экспорт уже выполняется. .vexportcancel — отменить.')
        try:
            target = _export_target(utils.get_args_raw(message) or '')
        except ValueError as exc:
            return await self._export_edit(message, html.escape(str(exc)))
        # Reserve the job before the first await to prevent simultaneous exports.
        self._ve_job = asyncio.current_task()
        count = 0
        try:
            await self._export_edit(message, ICON + ' <b>Получаю переписку…</b>')
            entity = await self._client.get_entity(target)
            if not isinstance(entity, User) or entity.id == self._ve_me.id:
                return await self._export_edit(message, 'Укажи другого пользователя, а не группу, канал или себя.')
            other = _export_name(entity)
            own = _export_name(self._ve_me)
            label = re.sub(r'[^A-Za-z0-9_-]', '_', getattr(entity, 'username', None) or str(entity.id))[:48]
            filename = f'VetkaExport_{label}_{dt.datetime.now(dt.timezone.utc):%Y%m%d_%H%M%S}.txt'
            # TemporaryDirectory uses a private directory and removes the export on exit.
            with tempfile.TemporaryDirectory(prefix='vetka_export_', dir=Path(utils.get_base_dir()).resolve().parent) as tmp:
                path = Path(tmp) / filename
                progress = time.monotonic()
                with path.open('w', encoding='utf-8', newline='\n', errors='replace') as output:
                    output.write('VetkaExport v1.0.0 — личная переписка\n')
                    output.write(f'Участники: {_one_line(own)} ({self._ve_me.id}) / {_one_line(other)} ({entity.id})\n')
                    output.write(f'Экспорт начат: {_export_date(dt.datetime.now(dt.timezone.utc))}\n')
                    output.write('Время: UTC. Порядок: от старых сообщений к новым.\n')
                    output.write('Вложения обозначены текстом, но не скачаны.\n\n')
                    async for msg in self._client.iter_messages(entity, limit=None, reverse=True, wait_time=1):
                        output.write(_export_record(msg, self._ve_me.id, own, entity.id, other))
                        count += 1
                        now = time.monotonic()
                        if now - progress >= 12:
                            progress = now
                            await self._export_edit(message, f'{ICON} <b>Экспорт переписки</b>\nОбработано: <code>{count:,}</code>\nОтмена: <code>.vexportcancel</code>')
                    output.write(f'Всего сообщений: {count}\n')
                if not count:
                    return await self._export_edit(message, 'Доступная переписка с этим пользователем не найдена.')
                await self._export_edit(message, f'{ICON} <b>Отправляю файл…</b>\nСообщений: <code>{count:,}</code>')
                await self._client.send_file('me', str(path), force_document=True,
                                             caption=f'Переписка: {html.escape(_one_line(other))}\nСообщений: {count:,}\nВремя: UTC. Без вложений.',
                                             parse_mode='html')
            await self._export_edit(message, f'{OK} <b>Экспорт завершён.</b>\nСообщений: <code>{count:,}</code>')
        except asyncio.CancelledError:
            await self._export_edit(message, f'Экспорт отменён. Обработано: {count:,}.')
            raise
        except Exception as exc:
            # Do not show raw exception strings: they may contain private data.
            wait = getattr(exc, 'seconds', None)
            detail = f' Повтори через {int(wait)} сек.' if isinstance(wait, (int, float)) and wait > 0 else ''
            await self._export_edit(message, f'❌ Экспорт не завершён. Обработано: {count:,}.\nОшибка: <code>{html.escape(type(exc).__name__)}</code>.{detail}')
        finally:
            self._ve_job = None

    @loader.command()
    @loader.owner
    async def vexportcancel(self, message):
        """Отменить текущую выгрузку."""
        if not self._private_owner(message):
            return
        job = self._ve_job
        if job is None or job.done():
            return await self._export_edit(message, 'Нет активного экспорта.')
        job.cancel()
        await self._export_edit(message, 'Отмена экспорта запрошена.')

    @loader.command()
    @loader.owner
    async def vexporthelp(self, message):
        """Инструкция по экспорту переписки."""
        if not self._private_owner(message):
            return
        await self._export_edit(message, ICON + ' <b>VetkaExport v1.0.0</b>\n\n'
                         '<code>.vexport @username</code> — личная переписка в TXT.\n'
                         '<code>.vexport 123456789</code> — поиск по ID, если он доступен в сессии.\n'
                         '<code>.vexportcancel</code> — отмена.\n\n'
                         'Только в Избранном. Время UTC. Вложения отмечаются текстом. '
                         'Удалённые и недоступные сообщения не восстанавливаются.')

    async def _export_on_unload(self):
        job = getattr(self, '_ve_job', None)
        if job is not None and not job.done():
            job.cancel()

    async def _timesearch_client_ready(self):
        self._owner_id = (await self._client.get_me()).id
        self._search_lock = asyncio.Lock()
        self._views = {}

    def _tz(self):
        try: return ZoneInfo(self.get('timezone', 'UTC'))
        except (ZoneInfoNotFoundError, ValueError): return UTC

    async def _say(self, message, text):
        try: return await message.edit(text, parse_mode='html', link_preview=False)
        except Exception: return await message.respond(text, parse_mode='html', link_preview=False)

    @loader.command()
    @loader.owner
    async def vtimehelp(self, message):
        """Показать инструкцию по поиску."""
        await self._say(message, HELP)

    @loader.command()
    @loader.owner
    async def vtimetz(self, message):
        """Установить часовой пояс поиска (IANA)."""
        raw = utils.get_args_raw(message).strip()
        if not raw: return await self._say(message, '<b>Часовой пояс:</b> <code>'+escape(str(self._tz()))+'</code>')
        try: tz = ZoneInfo(raw)
        except (ZoneInfoNotFoundError, ValueError): return await self._say(message, 'Неизвестный часовой пояс. Например: <code>Europe/Moscow</code> или <code>America/New_York</code>.')
        self.set('timezone', raw)
        await self._say(message, '<b>Часовой пояс сохранён:</b> <code>'+escape(str(tz))+'</code>')

    async def _entity(self, message, target):
        entity = await (message.get_chat() if target is None else self._client.get_entity(target))
        if entity is None: raise ValueError('Чат недоступен.')
        peer = tg_utils.get_peer_id(entity)
        current = message.chat_id
        if peer != current and current != self._owner_id:
            raise ValueError('Поиск в другом чате запускай из «Избранного», чтобы не раскрыть чужую переписку.')
        return entity

    async def _search(self, entity, opts, tz, command):
        if opts['direct']:
            m = await self._client.get_messages(entity, ids=opts['direct'][1])
            return ([(m, 1.)] if m and getattr(m,'date',None) else []), 1, False
        low, high, target = _timesearch_bounds(opts, tz)
        filters = any(opts[k] for k in ('sender','text','link'))
        sender = None
        if opts['sender'] is not None:
            sender = tg_utils.get_peer_id(await self._client.get_entity(opts['sender']))
        rows = []
        count = 0
        capped = False
        def accept(m):
            if not getattr(m,'date',None) or (m.chat_id == command.chat_id and m.id == command.id): return
            if getattr(m, 'action', None): return
            if sender is not None and getattr(m,'sender_id',None) != sender: return
            if opts['link'] and not _url_match(m, opts['link']): return
            score = _score(opts['text'], getattr(m,'raw_text','') or '') if opts['text'] else 1.
            if score >= .70: rows.append((m,score))
        if target is not None and not filters:
            # Both directions; offset_date is exclusive, hence a one-second shift.
            for reverse, offset in [(False,target+timedelta(seconds=1)),(True,target-timedelta(seconds=1))]:
                async for m in self._client.iter_messages(entity, limit=opts['limit']+5, offset_date=offset, reverse=reverse):
                    count+=1; accept(m)
            unique = {m.id:(m,s) for m,s in rows}; rows=list(unique.values())
        else:
            kwargs = dict(limit=MAX_SCAN+1)
            if high: kwargs['offset_date'] = high + (timedelta(seconds=1) if target else timedelta(0))
            # Keep history iteration rather than server search so dates, hidden
            # URLs and approximate text can all be checked consistently.
            async for m in self._client.iter_messages(entity, **kwargs):
                if not getattr(m,'date',None): continue
                d = _timesearch_date(m)
                if low and d < low: break
                if high and (d > high if target else d >= high): continue
                if count >= MAX_SCAN: capped = True; break
                count += 1; accept(m)
                # Yield periodically for the userbot's other tasks.
                if count % 100 == 0: await asyncio.sleep(0)
        if opts['text']:
            rows.sort(key=lambda x: (-x[1], abs((_timesearch_date(x[0])-target).total_seconds()) if target else -_timesearch_date(x[0]).timestamp()))
        elif target:
            rows.sort(key=lambda x: (abs((_timesearch_date(x[0])-target).total_seconds()), -x[0].id))
        else: rows.sort(key=lambda x: -_timesearch_date(x[0]).timestamp())
        return rows[:opts['limit']], count, capped

    async def _records(self, entity, rows, tz):
        result=[]; names={}
        protected=bool(getattr(entity,'noforwards',False))
        for m,score in rows:
            sid=getattr(m,'sender_id',None)
            if sid not in names:
                sender=getattr(m,'sender',None)
                if sender is None:
                    try: sender=await m.get_sender()
                    except Exception: sender=None
                name=' '.join(str(getattr(sender,k,'') or '') for k in ('first_name','last_name')).strip() or getattr(sender,'title',None) or str(sid or 'Неизвестно')
                username=getattr(sender,'username',None)
                names[sid]=name+(' (@'+username+')' if username else '')
            text=(getattr(m,'raw_text','') or '').strip()
            if protected or getattr(m,'noforwards',False): text='[Защищённое сообщение — предпросмотр скрыт]'
            elif not text: text='[Медиа или сообщение без текста]'
            text=' '.join(text.split())
            result.append(dict(id=m.id, date=_timesearch_date(m).astimezone(tz).strftime('%d.%m.%Y %H:%M:%S'),sender=names[sid][:90],text=text[:230]+('…' if len(text)>230 else ''),link=_link(entity,m.id),score=score))
        return result

    def _timesearch_view(self, key, page):
        view=self._views[key]; records=view['records']; pages=max(1,(len(records)+PAGE-1)//PAGE); page=max(0,min(page,pages-1))
        text=f'<b>🔎 VetkaTimeSearch</b>\n<b>Чат:</b> {escape(view["title"])}\n<b>Проверено:</b> {view["count"]} · <b>Найдено для показа:</b> {len(records)}\n<b>Часовой пояс:</b> {escape(view["tz"])}\n'
        if view['capped']: text+='⚠️ <i>Достигнут лимит просмотра, более старые сообщения не проверены.</i>\n'
        if view['fuzzy']: text+='<i>Совпадение по тексту — приблизительная оценка.</i>\n'
        buttons=[]
        for n,r in enumerate(records[page*PAGE:(page+1)*PAGE],page*PAGE+1):
            text+=f'\n<b>{n}. {escape(r["date"])}</b>\n{escape(r["sender"])}\n<blockquote>{escape(r["text"])}</blockquote>\n<code>ID: {r["id"]}</code>'
            if view['fuzzy']: text+=f' · {r["score"]:.0%}'
            if r['link']: buttons.append([{'text':f'↗ Сообщение {n}', 'url':r['link']}])
            else: text+=' · <i>Прямая ссылка недоступна</i>'
            text+='\n'
        nav=[]
        if page: nav.append({'text':'◀ Назад','callback':self._page,'args':(key,page-1)})
        if page+1<pages: nav.append({'text':'Далее ▶','callback':self._page,'args':(key,page+1)})
        if nav: buttons.append(nav)
        buttons.append([{'text':'Закрыть','callback':self._close,'args':(key,)}])
        return text+f'\n<i>Страница {page+1}/{pages}</i>',buttons

    async def _page(self, call, key, page):
        if getattr(getattr(call,'from_user',None),'id',None)!=self._owner_id: return await call.answer('Только владелец.',show_alert=True)
        if key not in self._views or time.monotonic()>self._views[key]['expires']: return await call.answer('Поиск истёк. Повтори команду.',show_alert=True)
        text,buttons=self._timesearch_view(key,page)
        await call.edit(text,reply_markup=buttons)

    async def _close(self, call, key):
        if getattr(getattr(call,'from_user',None),'id',None)!=self._owner_id: return await call.answer('Только владелец.',show_alert=True)
        self._views.pop(key,None)
        try: await call.delete()
        except Exception: await call.edit('<i>Поиск закрыт.</i>',reply_markup=[])

    @loader.command()
    @loader.owner
    async def vtime(self, message):
        """Найти сообщения по дате, времени, username, ссылке или тексту."""
        raw=utils.get_args_raw(message).strip()
        if not raw: return await self._say(message,HELP)
        if self._search_lock.locked(): return await self._say(message,'Уже выполняется поиск. Повтори команду после его завершения.')
        async with self._search_lock:
            try:
                tz=self._tz(); opts=_parse(raw,tz)
                target=opts['direct'][0] if opts['direct'] else opts['chat']
                entity=await self._entity(message,target)
                await self._say(message,_timesearch_ICON+' <b>Ищу сообщения…</b>')
                rows,count,capped=await asyncio.wait_for(self._search(entity,opts,tz,message),timeout=90)
                if not rows:
                    return await self._say(message,f'<b>Совпадений не найдено.</b>\nПроверено: {count}'+ ('\nДостигнут лимит поиска; уточни дату или время.' if capped else ''))
                records=await asyncio.wait_for(self._records(entity,rows,tz),timeout=30)
                now=time.monotonic(); self._views={k:v for k,v in self._views.items() if v['expires']>now}
                while len(self._views)>=5: self._views.pop(next(iter(self._views)))
                key=uuid4().hex
                title=getattr(entity,'title',None) or getattr(entity,'first_name',None) or str(tg_utils.get_peer_id(entity))
                self._views[key]=dict(records=records,count=count,capped=capped,title=str(title)[:120],tz=str(tz),fuzzy=bool(opts['text']),expires=now+TTL)
                text,buttons=self._timesearch_view(key,0)
                try:
                    if getattr(self.inline,'init_complete',False):
                        form=await self.inline.form(text=text,message=message,reply_markup=buttons,force_me=True,ttl=TTL)
                        if form: return
                except Exception: pass
                # Plain HTML fallback with all found results accessible in pages.
                for offset in range(0,len(records),PAGE):
                    part,_=self._timesearch_view(key,offset//PAGE)
                    for n,r in enumerate(records[offset:offset+PAGE],offset+1):
                        if r['link']: part+=f'\n<a href="{escape(r["link"],quote=True)}">Сообщение {n}</a>'
                    if offset==0: await self._say(message,part)
                    else: await message.respond(part,parse_mode='html',link_preview=False)
            except asyncio.TimeoutError:
                await self._say(message,'Поиск превысил лимит времени. Уточни дату или сократи окно.')
            except ValueError as exc:
                await self._say(message,'<b>Ошибка:</b> '+escape(str(exc)[:350]))
            except Exception as exc:
                # No raw request/credentials in error reports.
                await self._say(message,'<b>Не удалось выполнить поиск:</b> <code>'+escape(type(exc).__name__)+'</code>\nПроверь доступ к чату, username и ограничения Telegram.')
