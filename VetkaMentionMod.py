# meta developer: @dima_vetvistiy
# meta banner: https://i.ibb.co/LzxQnw6b/50-F38-A00-583-B-4907-A5-E6-8-E320-E71-C9-C9.png

__version__ = (1, 0, 1)
_VERSION = ".".join(map(str, __version__))

import asyncio
import copy
import io
import json
import random
import datetime
from zoneinfo import ZoneInfo
import html
import logging
import inspect
import os
import re
import time
from collections import OrderedDict
from pathlib import Path
from uuid import uuid4

from herokutl import utils as tg_utils
from herokutl.tl import types as tl_types, functions as tl_functions
from herokutl.tl.types import PeerChannel, PeerChat, DocumentAttributeAnimated
from .. import loader, utils

log = logging.getLogger(__name__)
OK = '<tg-emoji emoji-id="5427009714745517609">✅</tg-emoji>'
ICON = '<tg-emoji emoji-id="5431449001532594346">⚡️</tg-emoji>'
MAX_MEDIA = 12 * 1024 * 1024
MAX_RULES = 50


def _slice_utf16(text, offset, length):
    return text.encode('utf-16-le', errors='surrogatepass')[offset * 2:(offset + length) * 2].decode('utf-16-le', errors='replace')


def _is_mention(message, own_id, usernames):
    """Only literal @username outside URL, email, code and quoted spans."""
    text = getattr(message, 'raw_text', None) or getattr(message, 'message', '') or ''
    if not isinstance(text, str):
        return False
    usernames = {str(n).lstrip('@').casefold() for n in usernames if n}
    excluded = []
    for entity in getattr(message, 'entities', None) or []:
        if type(entity).__name__ in ('MessageEntityMentionName', 'InputMessageEntityMentionName',
            'MessageEntityCode', 'MessageEntityPre', 'MessageEntityUrl', 'MessageEntityTextUrl',
            'MessageEntityEmail', 'MessageEntityBlockquote'):
            excluded.append((entity.offset, entity.offset + entity.length))
    # Also exclude unparsed links, including query strings containing @username.
    for m in re.finditer(r'(?i)(?:[a-z][a-z0-9+.-]*://|www\.|(?:[a-z0-9-]+\.)+[a-z]{2,}/)[^\s<>]+', text):
        excluded.append((len(text[:m.start()].encode('utf-16-le'))//2,
                         len(text[:m.end()].encode('utf-16-le'))//2))
    for m in re.finditer(r'(?<![\w@/.:+%-])@([A-Za-z0-9_]+)(?![\w])', text):
        if m.group(1).casefold() not in usernames:
            continue
        start = len(text[:m.start()].encode('utf-16-le'))//2
        end = start + len(m.group(0))
        if not any(start < hi and end > lo for lo, hi in excluded):
            return True
    return False


def _pure_mention(message, usernames):
    text = (getattr(message, 'raw_text', None) or getattr(message, 'message', '') or '').strip()
    return ((not getattr(message, 'media', None) or type(message.media).__name__ == 'MessageMediaEmpty') and
            bool(re.fullmatch(r'@[A-Za-z0-9_]+', text)) and
            text[1:].casefold() in usernames and _is_mention(message, 0, usernames))


def _emoji_records(message, text, shift=0):
    size = len(text.encode('utf-16-le'))//2
    records = []
    for ent in getattr(message, 'entities', None) or []:
        if type(ent).__name__ != 'MessageEntityCustomEmoji':
            continue
        offset = ent.offset - shift
        if 0 <= offset and ent.length > 0 and offset + ent.length <= size:
            records.append(dict(offset=offset, length=ent.length, document_id=ent.document_id))
    return records


def _emoji_entities(rule):
    return [tl_types.MessageEntityCustomEmoji(**e) for e in rule.get('emoji', [])]


def _split_args(raw):
    raw = raw.strip()
    parts = raw.split(maxsplit=1)
    if parts and re.fullmatch(r'-?\d+', parts[0]):
        return int(parts[0]), parts[1] if len(parts) > 1 else ''
    return None, raw


@loader.tds
class VetkaMentionMod(loader.Module):
    """Автоответ и уведомления об упоминаниях в группах."""

    strings = {'name': 'VetkaMention'}

    def __init__(self):
        self.config = loader.ModuleConfig(*[
            loader.ConfigValue(k, v, d, validator=validator)
            for k, v, d, validator in [
                ('auto_reply', True, 'Разрешить автоответы', loader.validators.Boolean()),
                ('pure_only', True, 'Ответ только на отдельный @username', loader.validators.Boolean()),
                ('auto_react', True, 'Разрешить настроенные автореакции', loader.validators.Boolean()),
                ('react_pure', False, 'Реакция также на отдельный @username', loader.validators.Boolean()),
                ('notifications', True, 'Разрешить уведомления', loader.validators.Boolean()),
                ('interactive_notices', False, 'Интерактивные уведомления через inline-форму (от аккаунта via bot)', loader.validators.Boolean()),
                ('sender_cooldown', 60, 'Пауза автоответа одному человеку, секунд', loader.validators.Integer(minimum=5, maximum=3600)),
                ('reaction_cooldown', 5, 'Пауза реакций в чате, секунд', loader.validators.Integer(minimum=1, maximum=3600)),
                ('history_limit', 100, 'Количество записей истории (без текста сообщений)', loader.validators.Integer(minimum=0, maximum=500)),
                ('timezone', 'UTC', 'Часовой пояс расписания, например Europe/Moscow', loader.validators.String()),
            ]])

    async def client_ready(self):
        self._vm_me = await self._client.get_me()
        self._vm_uid = self._vm_me.id
        self._vm_usernames = self._names(self._vm_me)
        self._vm_refresh = time.monotonic() + 300
        self._vm_lock = asyncio.Lock()
        self._vm_edit_lock = asyncio.Lock()
        self._vm_seen = OrderedDict()
        self._vm_last = {}
        self._vm_sender_last = OrderedDict()
        self._vm_gif_lock = asyncio.Lock()
        self._vm_inflight = set()
        self._vm_errors = {}
        self._vm_notify_lock = asyncio.Lock()
        self._vm_notify_error = ""
        self._vm_button_warning = ""
        self._vm_notify_until = 0.0
        self._vm_stats = dict(incoming=0, mentions=0, sent=0, errors=0, skipped=0, replies=0)
        self._vm_last_event = 'Нет событий после загрузки'
        self._vm_react_last = {}
        self._vm_react_error = {}
        self._vm_stats['reactions'] = 0
        self._vm_pending = asyncio.Queue(maxsize=1000)
        self._vm_dir = Path(utils.get_base_dir()).resolve().parent / 'vetka_mention_media' / str(self._vm_uid)
        self._vm_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._vm_notice_task = asyncio.create_task(self._notice_worker())

    @staticmethod
    def _names(user):
        names = {getattr(user, 'username', '') or ''}
        names.update(getattr(x, 'username', '') for x in (getattr(user, 'usernames', None) or []) if getattr(x, 'active', True))
        return {n.casefold() for n in names if n}

    def _rules(self):
        return copy.deepcopy(self.get('rules', {}) or {})

    async def on_unload(self):
        task = getattr(self, '_vm_notice_task', None)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def _file_path(self, rule):
        filename = rule.get('file', '')
        if not re.fullmatch(r'[a-f0-9]{32}\.(?:jpg|gif|mp4|png|webp)', filename):
            return None
        return self._vm_dir / filename

    def _remove_file(self, rule):
        path = self._file_path(rule or {})
        if path:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                log.warning('VetkaMention: не удалось удалить старый медиафайл')

    async def _say(self, message, text):
        # Plain HTML, no Rich Message conversion.
        try:
            if message.out:
                return await message.edit(text, parse_mode='html')
        except Exception:
            pass
        return await message.respond(text, parse_mode='html')

    async def _target(self, message, target):
        if target == 0:
            return '*', 'Все группы'
        if target is None:
            if not message.is_group:
                raise ValueError('Укажи ID группы или выполни команду в группе.')
            chat = await message.get_chat()
        elif target < 0:
            chat = await self._client.get_entity(target)
        else:
            candidates = []
            for peer in (PeerChannel(target), PeerChat(target)):
                try:
                    obj = await self._client.get_entity(peer)
                    if getattr(obj, 'megagroup', False) or type(obj).__name__ == 'Chat':
                        candidates.append(obj)
                except Exception:
                    pass
            if len(candidates) != 1:
                raise ValueError('Не удалось однозначно найти группу. Укажи полный ID со знаком минус (-100… для супергруппы).')
            chat = candidates[0]
        if not (getattr(chat, 'megagroup', False) or getattr(chat, 'gigagroup', False) or type(chat).__name__ == 'Chat'):
            raise ValueError('Автоответ доступен только в группах и супергруппах.')
        return str(tg_utils.get_peer_id(chat)), getattr(chat, 'title', '') or str(target)

    async def _key(self, message, raw):
        target, tail = _split_args(raw)
        if tail:
            raise ValueError('Укажи только ID группы либо используй команду в самой группе.')
        if target == 0:
            return '*'
        if target is not None:
            # An existing rule can be removed even after leaving the group.
            if str(target) in self._rules():
                return str(target)
            if target > 0:
                matches = [k for k in self._rules() if k in (str(-target), str(-1000000000000-target))]
                if len(matches) == 1:
                    return matches[0]
        return (await self._target(message, target))[0]

    async def _make_rule(self, reply, text):
        rule = {'kind': 'text', 'text': text, 'enabled': True, 'cooldown': 15}
        if not reply or text:
            if not text:
                raise ValueError('Напиши текст после команды или ответь на текст, фото либо GIF.')
            if len(text.encode('utf-16-le')) // 2 > 4096:
                raise ValueError('Текст длиннее 4096 символов Telegram.')
            return rule
        if getattr(reply, 'noforwards', False):
            raise ValueError('Нельзя сохранять защищённое сообщение.')
        caption = reply.raw_text or ''
        doc = getattr(reply, 'document', None)
        photo = getattr(reply, 'photo', None)
        gif = bool(getattr(reply, 'gif', None))
        mime = getattr(doc, 'mime_type', '') or ''
        if photo:
            kind, ext = 'photo', 'jpg'
        elif gif or mime == 'image/gif':
            kind, ext = 'gif', ('gif' if mime == 'image/gif' else 'mp4')
        elif doc and mime in ('image/jpeg', 'image/png', 'image/webp'):
            kind, ext = 'image', {'image/jpeg':'jpg','image/png':'png','image/webp':'webp'}[mime]
        elif doc or getattr(reply, 'media', None) and type(reply.media).__name__ not in ('MessageMediaWebPage', 'MessageMediaEmpty'):
            raise ValueError('Поддерживаются текст, фото, изображения и GIF.')
        else:
            if not caption:
                raise ValueError('В сообщении нет поддерживаемого содержимого.')
            return dict(rule, text=caption, emoji=_emoji_records(reply, caption))
        # Require a known size for documents, and check downloaded size for photos.
        size = getattr(getattr(reply, 'file', None), 'size', None) or getattr(doc, 'size', None)
        if size and size > MAX_MEDIA:
            raise ValueError('Медиафайл превышает 12 МБ.')
        if doc and not size:
            raise ValueError('Не удалось определить размер файла.')
        if len(caption.encode('utf-16-le')) // 2 > 1024:
            raise ValueError('Подпись длиннее 1024 символов Telegram.')
        filename = uuid4().hex + '.' + ext
        dest = self._vm_dir / filename
        temp = self._vm_dir / (filename + '.part')
        try:
            result = await self._client.download_media(reply, file=str(temp))
            # The client may append an extension; use the returned local path.
            actual = Path(result) if isinstance(result, (str, os.PathLike)) else temp
            if actual.parent.resolve() != self._vm_dir.resolve() or not actual.is_file():
                raise ValueError('Не удалось скачать медиа.')
            if not 0 < actual.stat().st_size <= MAX_MEDIA:
                actual.unlink(missing_ok=True)
                raise ValueError('Медиафайл пустой или превышает 12 МБ.')
            os.replace(actual, dest)
            return dict(rule, kind=kind, text=caption, file=filename,
                        emoji=_emoji_records(reply, caption),
                        gif_source=[int(reply.chat_id), int(reply.id)] if kind == 'gif' and reply.chat_id else None)
        finally:
            temp.unlink(missing_ok=True)

    @loader.command()
    @loader.owner
    async def vmset(self, message):
        """[ID] [текст] или реплай — установить автоответ."""
        try:
            target, text = _split_args(utils.get_args_raw(message) or '')
            key, title = await self._target(message, target)
            reply = await message.get_reply_message() if not text else None
            async with self._vm_edit_lock:
                rules = self._rules()
                old = rules.get(key, {})
                if key not in rules and len(rules) >= MAX_RULES:
                    raise ValueError('Достигнут лимит в 50 групп.')
                rule = await self._make_rule(reply, text)
                if text:
                    raw = message.raw_text or ''
                    if raw.rstrip().endswith(text):
                        start = len(raw.rstrip()) - len(text)
                        rule['emoji'] = _emoji_records(message, text, len(raw[:start].encode('utf-16-le'))//2)
                rule.update(title=title, cooldown=old.get('cooldown', 15))
                rules[key] = rule
                try:
                    self.set('rules', rules)
                except Exception:
                    self._remove_file(rule)
                    raise
                self._remove_pool(old)
                self._vm_errors.pop(key, None)
                self._vm_last.pop(key, None)
            await self._say(message, f'{OK} <b>Автоответ установлен</b>\n\nЧат: <b>{html.escape(title)}</b>\nID: <code>{key}</code>\nТип: {self._kind(rule)}')
        except Exception as exc:
            await self._say(message, f'<b>Не удалось установить автоответ:</b> {html.escape(str(exc))[:500]}')

    def _remove_pool(self, rule):
        self._remove_file(rule)
        for item in (rule or {}).get('alternatives', []):
            self._remove_file(item)

    @staticmethod
    def _kind(rule):
        return {'text':'текст','photo':'фото','gif':'GIF','image':'изображение'}.get(rule.get('kind'), 'неизвестно')

    async def _toggle(self, message, enabled):
        try:
            key = await self._key(message, utils.get_args_raw(message) or '')
            async with self._vm_edit_lock:
                rules = self._rules()
                if key not in rules:
                    if key == '*' or '*' not in rules:
                        raise ValueError('Автоответ для этого чата не настроен.')
                    self._set_pref(key, reply=enabled)
                else:
                    rules[key] = dict(rules[key], enabled=enabled)
                    self.set('rules', rules)
                    if enabled: self._set_pref(key, reply=True)
            await self._say(message, f'{OK} <b>Автоответ {"включён" if enabled else "выключен"}.</b>')
        except Exception as exc:
            await self._say(message, html.escape(str(exc))[:500])

    @loader.command()
    @loader.owner
    async def vmon(self, message):
        """[ID] — включить сохранённый автоответ."""
        await self._toggle(message, True)

    @loader.command()
    @loader.owner
    async def vmoff(self, message):
        """[ID] — выключить автоответ, не удаляя его."""
        await self._toggle(message, False)

    @loader.command()
    @loader.owner
    async def vmdel(self, message):
        """[ID] — удалить настройку автоответа."""
        try:
            key = await self._key(message, utils.get_args_raw(message) or '')
            async with self._vm_edit_lock:
                rules = self._rules()
                old = rules.pop(key, None)
                if old is None:
                    raise ValueError('Автоответ не настроен.')
                self.set('rules', rules)
                self._remove_pool(old)
                self._vm_errors.pop(key, None)
                self._vm_last.pop(key, None)
            await self._say(message, f'{OK} <b>Автоответ удалён.</b>')
        except Exception as exc:
            await self._say(message, html.escape(str(exc))[:500])

    @loader.command()
    @loader.owner
    async def vmcooldown(self, message):
        """секунды [ID] — пауза между ответами в группе (5–3600)."""
        try:
            parts = (utils.get_args_raw(message) or '').split()
            if len(parts) not in (1, 2) or not parts[0].isdigit() or not 5 <= int(parts[0]) <= 3600:
                raise ValueError('Формат: .vmcooldown 15 [ID]. Допустимо 5–3600 секунд.')
            key = await self._key(message, parts[1] if len(parts) == 2 else '')
            async with self._vm_edit_lock:
                rules = self._rules()
                if key not in rules:
                    raise ValueError('Сначала настрой автоответ через .vmset.')
                rules[key] = dict(rules[key], cooldown=int(parts[0]))
                self.set('rules', rules)
            await self._say(message, f'{OK} Пауза: <b>{parts[0]} сек.</b>')
        except Exception as exc:
            await self._say(message, html.escape(str(exc))[:500])

    @loader.command()
    @loader.owner
    async def vmlist(self, message):
        """Список настроенных чатов."""
        rules = self._rules()
        if not rules:
            return await self._say(message, 'Нет настроенных автоответов.')
        pages = [f'{ICON} <b>VetkaMention — чаты ({len(rules)})</b>\n']
        for key, rule in rules.items():
            title = html.escape(str(rule.get('title', key))[:90])
            state = '🟢' if rule.get('enabled') else '⚪'
            error = self._vm_errors.get(key)
            line = f'\n{state} <b>{title}</b>\n<code>{key}</code> · {self._kind(rule)} · {rule.get("cooldown",15)} сек.'
            if error:
                line += '\n⚠️ ' + html.escape(error[:120])
            if len(pages[-1]) + len(line) > 3200:
                pages.append('<b>Продолжение списка</b>\n')
            pages[-1] += line
        await self._say(message, pages[0])
        for page in pages[1:]:
            await message.respond(page, parse_mode='html')

    def _notify_config(self):
        return dict(self.get('notify', {}) or {})

    @staticmethod
    def _public_name(entity):
        name = getattr(entity, 'username', '') or ''
        if not name:
            name = next((getattr(u, 'username', '') for u in
                         (getattr(entity, 'usernames', None) or [])
                         if getattr(u, 'active', False)), '')
        return name if isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9_]{1,64}', name) else ''

    @staticmethod
    def _message_link(message, chat):
        peer = getattr(message, 'peer_id', None)
        mid = int(message.id)
        public = VetkaMentionMod._public_name(chat)
        if public:
            return f'https://t.me/{public}/{mid}'
        if not isinstance(peer, PeerChannel):
            return None  # Старые обычные группы не имеют t.me/c ссылки.
        return f'https://t.me/c/{int(peer.channel_id)}/{mid}'

    @staticmethod
    def _native_notice_buttons(links):
        if not links:
            return None
        from herokutl import Button
        return [[Button.url(label, url)] for label, url in links]

    async def _bot_notice(self, destination, text, links):
        bot = self.inline.bot
        raw = getattr(bot, 'client', None)
        if raw is not None and callable(getattr(raw, 'send_message', None)):
            return await raw.send_message(int(destination), text, parse_mode='html',
                link_preview=False, buttons=self._native_notice_buttons(links))
        send = bot.send_message
        params = inspect.signature(send).parameters
        if 'buttons' in params:
            return await send(int(destination), text, parse_mode='html',
                link_preview=False, buttons=self._native_notice_buttons(links))
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
        rows = [[InlineKeyboardButton(text=label, url=url)] for label, url in links]
        if rows:
            try:
                markup = InlineKeyboardMarkup(inline_keyboard=rows)
            except TypeError:
                markup = InlineKeyboardMarkup()
                for row in rows:
                    markup.row(*row)
        else:
            markup = None
        preview_arg = {'disable_web_page_preview': True}
        return await send(chat_id=int(destination), text=text, parse_mode='HTML', reply_markup=markup, **preview_arg)

    @staticmethod
    def _button_rejected(exc):
        error = (type(exc).__name__ + ' ' + str(exc)).lower()
        rejected = ('buttonurlinvalid', 'button_url_invalid', 'button url invalid',
                    'user_id_invalid', 'useridinvalid', 'button_type_invalid',
                    'buttontypeinvalid', 'button_user_privacy_restricted',
                    'reply_markup_invalid', 'replymarkupinvalid', 'keyboard_invalid',
                    'keyboardbutton', 'keyboardinlinebutton', 'inlinebuttontype',
                    'copy_text', 'copytext', 'reply markup', 'button_data_invalid')
        return isinstance(exc, (TypeError, ImportError)) or any(x in error for x in rejected)

    async def _send_notice_safe(self, destination, text, links):
        # Retry only explicit keyboard rejection, never uncertain delivery.
        try:
            result = await self._bot_notice(destination, text, links)
            self._vm_button_warning = ''
            return result
        except Exception as exc:
            if not links or not self._button_rejected(exc):
                raise
        fallback = text + '\n\n<i>Кнопка недоступна в этой версии.</i>'
        for label, url in links:
            fallback += '\n<a href="' + html.escape(url, quote=True) + '">' + html.escape(label) + '</a>'
        self._vm_button_warning = 'Кнопка недоступна: используется ссылка в тексте.'
        return await self._bot_notice(destination, fallback, [])

    async def _private_destination(self, key):
        chat = await self._client.get_entity(int(key))
        if self._public_name(chat):
            raise ValueError('Для уведомлений нужна закрытая группа без публичного username.')
        if not (getattr(chat, 'megagroup', False) or getattr(chat, 'gigagroup', False) or type(chat).__name__ == 'Chat'):
            raise ValueError('Чат уведомлений должен быть группой.')
        return chat

    @loader.command()
    @loader.owner
    async def vmchatid(self, message):
        """Показать полный ID текущего чата."""
        key = getattr(message, 'chat_id', None)
        if key is None:
            return await self._say(message, 'Не удалось определить ID чата.')
        chat = await message.get_chat()
        title = getattr(chat, 'title', None) or getattr(chat, 'first_name', None) or 'Чат'
        await self._say(message, f'{ICON} <b>{html.escape(str(title))}</b>\nID: <code>{int(key)}</code>')

    @loader.command()
    @loader.owner
    async def vmnotify(self, message):
        """[ID] — назначить закрытую группу для уведомлений."""
        try:
            target, tail = _split_args(utils.get_args_raw(message) or '')
            if tail:
                raise ValueError('Формат: .vmnotify [ID группы].')
            key, title = await self._target(message, target)
            if key == '*':
                raise ValueError('Нужен ID конкретной закрытой группы.')
            await self._private_destination(key)
            async with self._vm_notify_lock:
                self._vm_button_warning = ''
                # Не отправляем тестовое сообщение с фиктивной ссылкой.
                self.set('notify', dict(chat=key, title=title, enabled=True, all=self._notify_config().get('all', True)))
                self._vm_notify_error = ''
                self._vm_notify_until = 0.0
            note = '\n' + html.escape(self._vm_button_warning) if self._vm_button_warning else ''
            await self._say(message, f'{OK} <b>Уведомления включены.</b>\nЧат: {html.escape(title)}\nID: <code>{key}</code>\n<i>Добавь inline-бота Heroku с правом отправки сообщений, если его ещё нет. Участники группы смогут видеть уведомления. Доставка проверится при первом упоминании в другой группе.</i>' + note)
        except Exception as exc:
            self._vm_notify_error = type(exc).__name__ + ': ' + str(exc)[:300]
            await self._say(message, '<b>Не удалось подключить уведомления.</b>\nПричина: ' + html.escape(self._vm_notify_error))

    @loader.command()
    @loader.owner
    async def vmnotifyoff(self, message):
        """Отключить уведомления, не трогая автоответы."""
        async with self._vm_notify_lock:
            cfg = self._notify_config()
            self.set('notify', dict(cfg, enabled=False))
        await self._say(message, f'{OK} Уведомления отключены.')

    @loader.command()
    @loader.owner
    async def vmnotifyall(self, message):
        """Переключить все группы / группы с настроенным автоответом."""
        async with self._vm_notify_lock:
            cfg = self._notify_config()
            cfg['all'] = not cfg.get('all', True)
            self.set('notify', cfg)
        scope = 'все группы' if cfg['all'] else 'только группы с настройкой автоответа'
        await self._say(message, f'{OK} Источники уведомлений: <b>{scope}</b>.')

    @loader.command()
    @loader.owner
    async def vmnotifystatus(self, message):
        """Состояние уведомлений и последняя ошибка."""
        cfg = self._notify_config()
        status = 'включены' if cfg.get('enabled') else 'выключены'
        scope = 'все группы' if cfg.get('all', True) else 'настроенные группы'
        text = f'{ICON} <b>Уведомления: {status}</b>\nЧат: <code>{html.escape(str(cfg.get("chat", "не задан")))}</code>\nИсточники: {scope}'
        stats = self._vm_stats
        text += (f'\n\nС момента загрузки:\nВходящих сообщений в отслеживаемых группах: {stats["incoming"]}'
                 f'\nУпоминаний: {stats["mentions"]}\nУведомлений отправлено: {stats["sent"]}'
                 f'\nАвтоответов: {stats["replies"]}\nОшибок: {stats["errors"]}\nПропусков уведомлений: {stats["skipped"]}'
                 '\nПоследнее событие: ' + html.escape(self._vm_last_event))
        watchers = getattr(getattr(self, 'allmodules', None), 'watchers', None)
        if isinstance(watchers, (list, tuple)):
            registered = any(getattr(w, '__self__', None) is self for w in watchers)
            text += '\nОбработчик: ' + ('зарегистрирован' if registered else 'НЕ зарегистрирован')
        text += f'\nРеакций: {stats["reactions"]}\nВ очереди: {self._vm_pending.qsize()}'
        if self._vm_react_error:
            text += '\nПоследняя ошибка реакции: ' + html.escape(str(list(self._vm_react_error.values())[-1])[:250])
        if self._vm_button_warning:
            text += '\n' + html.escape(self._vm_button_warning)
        if self._vm_notify_error:
            text += '\nПоследняя ошибка: ' + html.escape(self._vm_notify_error[:300])
        await self._say(message, text)

    async def _notify_mention(self, message, source):
        async with self._vm_notify_lock:
            cfg = self._notify_config()
            destination = cfg.get('chat')
            if not cfg.get('enabled') or not destination or source == destination:
                return
            if not self._want_notice(source):
                return
            while time.monotonic() < self._vm_notify_until:
                await asyncio.sleep(min(60, self._vm_notify_until - time.monotonic()))
            if not self._want_notice(source) or self._notify_config().get('chat') != destination:
                return
            try:
                # Не отправляем содержимое в группу, ставшую публичной.
                await self._private_destination(destination)
                chat = await message.get_chat()
                sender = await message.get_sender()
                sender_id = getattr(message, 'sender_id', None)
                username = self._public_name(sender)
                name = ' '.join(filter(None, (getattr(sender, 'first_name', None), getattr(sender, 'last_name', None)))) or getattr(sender, 'title', None) or 'Неизвестный отправитель'
                title = getattr(chat, 'title', None) or source
                date = getattr(message, 'date', None)
                stamp = date.strftime('%d.%m.%Y %H:%M UTC') if date else 'неизвестно'
                links = []
                link = self._message_link(message, chat)
                if link:
                    links.append(('💬 Перейти к сообщению', link))
                text = ('🔔 <b>Новое упоминание</b>\n\n'
                        f'Чат: <b>{html.escape(str(title)[:150])}</b>\n'
                        f'Пользователь: <b>{html.escape(str(name)[:150])}</b>\n'
                        f'Username: {html.escape("@" + username) if username else "отсутствует"}\n'
                        f'ID: <code>{html.escape(str(sender_id or "неизвестен"))}</code>\n'
                        f'ID чата: <code>{html.escape(source)}</code>\n'
                        f'Время: {stamp}\n')
                if not link:
                    text += f'ID сообщения: <code>{int(message.id)}</code> (прямая ссылка недоступна)\n'
                # Не копируем содержимое защищённых сообщений. Ссылки и метаданные остаются.
                if getattr(chat, 'noforwards', False) or getattr(message, 'noforwards', False):
                    text += '\n<i>Содержимое защищено от пересылки.</i>'
                else:
                    body = (getattr(message, 'raw_text', '') or '')[:700]
                    if body:
                        text += '\n<blockquote>' + html.escape(body) + '</blockquote>'
                if self.config['interactive_notices']:
                    form = await asyncio.wait_for(self.inline.form(text=text, message=int(destination), reply_markup=self._notice_markup(source, int(message.id), link), force_me=True, ttl=3600), 45)
                    if not form:
                        raise RuntimeError('Inline-форма не доставлена; отключи interactive_notices для обычных уведомлений.')
                else:
                    await asyncio.wait_for(self._deliver_standard(destination, text, links), 45)
                self._vm_stats['sent'] += 1
                self._count('sent')
                self._vm_last_event = 'Уведомление отправлено'
                self._vm_notify_error = ''
            except Exception as exc:
                self._vm_stats['errors'] += 1
                self._vm_last_event = 'Ошибка отправки уведомления'
                self._vm_notify_error = type(exc).__name__ + ': ' + str(exc)[:200]
                seconds = getattr(exc, 'seconds', None) or getattr(exc, 'retry_after', None)
                if isinstance(seconds, (float, int)) and seconds > 0:
                    self._vm_notify_until = time.monotonic() + seconds + 3
                    return False
                log.warning('VetkaMention: ошибка уведомления (%s)', type(exc).__name__)
            return True

    async def _deliver_standard(self, destination, text, links):
                try:
                    await self._send_notice_safe(destination, text.replace('🔔', ICON, 1), links)
                except Exception as emoji_exc:
                    error = (type(emoji_exc).__name__ + ' ' + str(emoji_exc)).lower()
                    if not any(x in error for x in ('entity', 'emoji', 'parse', 'unsupported tag', 'unsupported start tag')):
                        raise
                    await self._send_notice_safe(destination, text, links)
    @loader.watcher()
    async def watcher(self, message):
        if not getattr(message, 'is_group', False) or getattr(message, 'out', False) or getattr(message, 'sender_id', None) == self._vm_uid:
            return
        if getattr(message, 'sender_id', None) == getattr(self.inline, 'bot_id', None):
            return
        if getattr(message, 'action', None) or not getattr(message, 'id', None) or getattr(message, 'chat_id', None) is None:
            return
        key = str(message.chat_id)
        if key == self._notify_config().get('chat'):
            return
        self._vm_stats['incoming'] += 1
        if time.monotonic() >= self._vm_refresh:
            async with self._vm_lock:
                if time.monotonic() >= self._vm_refresh:
                    try:
                        self._vm_usernames = self._names(await self._client.get_me())
                    except Exception:
                        log.warning('VetkaMention: не удалось обновить username')
                    self._vm_refresh = time.monotonic() + 300
        if not _is_mention(message, self._vm_uid, self._vm_usernames):
            return
        dedup = (key, message.id)
        if dedup in self._vm_seen:
            return
        self._vm_seen[dedup] = None
        if len(self._vm_seen) > 4096:
            self._vm_seen.popitem(last=False)
        self._vm_stats['mentions'] += 1
        self._count('mentions')
        self._vm_last_event = 'Распознано упоминание в чате ' + key
        self._record(message, key)
        if self._want_notice(key):
            try:
                self._vm_pending.put_nowait((message, key))
            except asyncio.QueueFull:
                self._vm_stats['skipped'] += 1
                self._vm_notify_error = 'Очередь уведомлений переполнена (1000).'
        if not self._active(key, message):
            return
        pure = _pure_mention(message, self._vm_usernames)
        await asyncio.gather(self._auto_reply(message, key, pure), self._auto_reaction(message, key, pure))

    async def _notice_worker(self):
        while True:
            message, key = await self._vm_pending.get()
            try:
                # FloodWait retries only on a definite rate-limit rejection.
                for _ in range(3):
                    if await self._notify_mention(message, key) is not False:
                        break
                else:
                    self._vm_stats['skipped'] += 1
                    self._vm_notify_error = 'Три отклонения Telegram; уведомление не доставлено.'
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._vm_stats['errors'] += 1
                self._vm_notify_error = type(exc).__name__
            finally:
                self._vm_pending.task_done()

    async def _send_gif(self, peer, message, key, rule, path, formatting):
        # Existing Telegram document avoids new upload and duplicate saved GIFs.
        async with self._vm_gif_lock:
            source = rule.get('gif_source')
            if isinstance(source, (list, tuple)) and len(source) == 2:
                try:
                    original = await self._client.get_messages(int(source[0]), ids=int(source[1]))
                    if original and getattr(original, 'document', None) and (getattr(original, 'gif', None) or getattr(original.document, 'mime_type', '') == 'image/gif') and not getattr(original, 'noforwards', False):
                        media = tg_utils.get_input_document(original.document)
                    else:
                        media = None
                except Exception:
                    media = None
                if media is not None:
                    try:
                        return await self._client.send_file(peer, media, caption=rule.get('text',''),
                            reply_to=message.id, parse_mode=None, formatting_entities=formatting)
                    except Exception as exc:
                        # Only retry on a definite file-reference rejection, not uncertain delivery.
                        if not any(x in type(exc).__name__.lower() for x in ('filereference', 'fileidinvalid', 'documentinvalid')):
                            raise
            if not path or not path.is_file():
                raise ValueError('Исходная GIF недоступна. Установи автоответ заново.')
            saved = None
            try:
                before = await self._client(tl_functions.messages.GetSavedGifsRequest(hash=0))
                if hasattr(before, 'gifs'):
                    saved = {int(g.id) for g in before.gifs}
            except Exception:
                pass  # Never delete a GIF without knowing whether it was saved before.
            result = await self._client.send_file(peer, str(path), caption=rule.get('text',''),
                reply_to=message.id, parse_mode=None, formatting_entities=formatting,
                attributes=[DocumentAttributeAnimated()])
            doc = getattr(result, 'document', None)
            if doc:
                if saved is not None and int(doc.id) not in saved:
                    try:
                        await self._client(tl_functions.messages.SaveGifRequest(
                            id=tg_utils.get_input_document(doc), unsave=True))
                    except Exception as exc:
                        self._vm_last_event = 'GIF отправлена, очистка сохранённых: ' + type(exc).__name__
                async with self._vm_edit_lock:
                    rules = self._rules()
                    current = rules.get(key)
                    if current:
                        for item in [current] + current.get('alternatives', []):
                            if item.get('file') == rule.get('file'):
                                item['gif_source'] = [int(message.chat_id), int(result.id)]
                        self.set('rules', rules)
            return result

    async def _auto_reply(self, message, key, pure):
        if not self.config['auto_reply'] or not self._active(key, message):
            return
        opts = self._effective(key)
        if opts.get('pure_only', self.config['pure_only']) and not pure:
            return
        scope, primary = self._choose_rule(key, message)
        if not primary or not primary.get('enabled') or not opts.get('reply', True):
            return
        rule = random.choice([primary] + primary.get('alternatives', []))
        now = time.monotonic()
        sender_key = (key, getattr(message, 'sender_id', None))
        if (key in self._vm_inflight or now < self._vm_last.get(key, 0)
                or now < self._vm_sender_last.get(sender_key, 0)):
            return
        self._vm_inflight.add(key)
        self._vm_last[key] = now + max(5, int(primary.get('cooldown', 15)))
        self._vm_sender_last[sender_key] = now + int(self.config['sender_cooldown'])
        self._vm_sender_last.move_to_end(sender_key)
        if len(self._vm_sender_last) > 2048:
            self._vm_sender_last.popitem(last=False)
        try:
            delay = min(60, max(0, int(opts.get('delay', 0))))
            if delay:
                await asyncio.sleep(delay)
                if not self._active(key, message) or not self.config['auto_reply'] or not self._effective(key).get('reply', True):
                    return
                _, latest = self._choose_rule(key, message)
                if not latest or not latest.get('enabled') or rule not in [latest] + latest.get('alternatives', []):
                    return
            peer = await message.get_input_chat()
            formatting = _emoji_entities(rule)
            if rule.get('kind') == 'text':
                await self._client.send_message(peer, rule['text'], reply_to=message.id, parse_mode=None, link_preview=False, formatting_entities=formatting)
            else:
                path = self._file_path(rule)
                if rule['kind'] == 'gif':
                    await self._send_gif(peer, message, scope, rule, path, formatting)
                else:
                    if not path or not path.is_file():
                        raise ValueError('Медиафайл отсутствует. Установи автоответ заново.')
                    kwargs = {'force_document': True} if rule['kind'] == 'image' else {}
                    await self._client.send_file(peer, str(path), caption=rule.get('text', ''),
                        reply_to=message.id, parse_mode=None, formatting_entities=formatting, **kwargs)
            self._vm_stats['replies'] += 1
            self._count('replies')
            self._vm_errors.pop(key, None)
        except Exception as exc:
            seconds = getattr(exc, 'seconds', None)
            if isinstance(seconds, (int, float)) and seconds > 0:
                self._vm_last[key] = max(self._vm_last[key], time.monotonic() + seconds + 3)
            self._vm_errors[key] = type(exc).__name__ + ': ' + str(exc)[:150]
            log.warning('VetkaMention: ошибка автоответа в %s (%s)', key, type(exc).__name__)
        finally:
            self._vm_inflight.discard(key)

    def _prefs(self):
        return copy.deepcopy(self.get('prefs', {}) or {})

    def _effective(self, key):
        p = self._prefs()
        return dict(p.get('*', {}), **p.get(key, {}))

    def _set_pref(self, key, **values):
        p = self._prefs()
        p[key] = dict(p.get(key, {}), **values)
        self.set('prefs', p)

    def _want_notice(self, key):
        n = self._notify_config()
        return bool(self.config['notifications'] and n.get('enabled') and n.get('chat') and key != n.get('chat')
                    and self._effective(key).get('notice', True)
                    and (n.get('all', True) or key in self._rules() or key in self._prefs()))

    def _active(self, key, message):
        p = self._effective(key)
        if time.time() < max(float(self.get('pause_until', 0)), float(p.get('pause_until', 0))):
            return False
        sender = str(getattr(message, 'sender_id', None))
        prefs = self._prefs()
        if sender in prefs.get('*', {}).get('ignore', []) or sender in prefs.get(key, {}).get('ignore', []):
            return False
        schedule = p.get('schedule')
        if schedule:
            try:
                now = datetime.datetime.now(ZoneInfo(self.config['timezone']))
                minute = now.hour * 60 + now.minute
                a, b = schedule
                return (a <= minute < b) if a < b else (minute >= a or minute < b)
            except Exception:
                self._vm_errors[key] = 'Неверный часовой пояс или расписание.'
                return False
        return True

    def _choose_rule(self, key, message):
        rules = self._rules()
        sender = str(getattr(message, 'sender_id', None))
        for scope in (key + ':user:' + sender, '*:user:' + sender):
            if scope in rules:
                return scope, rules[scope]
        text = getattr(message, 'raw_text', '') or ''
        # Each alias must independently match a literal mention outside links.
        for alias in sorted(self._vm_usernames):
            if _is_mention(message, self._vm_uid, {alias}):
                for scope in (key + ':alias:' + alias, '*:alias:' + alias):
                    if scope in rules:
                        return scope, rules[scope]
        if key in rules:
            return key, rules[key]
        return '*', rules.get('*')

    def _count(self, name):
        today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
        stats = dict(self.get('daily', {}) or {})
        if stats.get('date') != today:
            stats = {'date': today}
        stats[name] = int(stats.get(name, 0)) + 1
        self.set('daily', stats)

    def _record(self, message, key):
        limit = int(self.config['history_limit'])
        if not limit:
            if self.get('history', []):
                self.set('history', [])
            return
        history = list(self.get('history', []) or [])
        history.append({'chat': key, 'id': int(message.id), 'sender': str(getattr(message, 'sender_id', '')), 'time': int(time.time())})
        self.set('history', history[-limit:])

    @staticmethod
    def _reaction_values(message, text):
        raw = getattr(message, 'raw_text', '') or ''
        start = len(raw.rstrip()) - len(text)
        shift = len(raw[:max(0, start)].encode('utf-16-le')) // 2
        entities = _emoji_records(message, text, shift)
        # Replace custom spans by markers before splitting normal emoji.
        data = text.encode('utf-16-le')
        result = []
        for ent in sorted(entities, key=lambda e: e['offset'], reverse=True):
            a, b = ent['offset']*2, (ent['offset']+ent['length'])*2
            result.append({'custom': int(ent['document_id']), 'emoji': data[a:b].decode('utf-16-le')})
            data = data[:a] + ' '.encode('utf-16-le') + data[b:]
        for token in data.decode('utf-16-le').split():
            # Normal reactions must be single emoji, not arbitrary text or paid stars.
            if len(token) > 16 or not any(ord(c) >= 0x2600 for c in token) or any(c.isalnum() for c in token):
                raise ValueError('Укажи эмодзи через пробел, например 🤡 👀 ❤️.')
            result.append({'emoji': token})
        if not result or len(result) > 10:
            raise ValueError('Нужно от 1 до 10 эмодзи.')
        return result

    async def _react(self, peer, mid, spec):
        cls = tl_types.ReactionCustomEmoji(document_id=int(spec['custom'])) if spec.get('custom') else tl_types.ReactionEmoji(emoticon=spec['emoji'])
        await self._client(tl_functions.messages.SendReactionRequest(peer=peer, msg_id=int(mid), reaction=[cls]))

    async def _auto_reaction(self, message, key, pure):
        p = self._effective(key)
        if not self.config['auto_react'] or not p.get('react', True) or not self._active(key, message):
            return
        if pure and not p.get('react_pure', self.config['react_pure']):
            return
        specs = p.get('reactions', [])
        text = (getattr(message, 'raw_text', '') or '').casefold()
        for word, values in p.get('keywords', {}).items():
            if word in text:
                specs = values
                break
        if not specs or time.monotonic() < self._vm_react_last.get(key, 0):
            return
        self._vm_react_last[key] = time.monotonic() + max(1, int(p.get('reaction_cooldown', self.config['reaction_cooldown'])))
        try:
            await self._react(await message.get_input_chat(), message.id, random.choice(specs))
            self._vm_stats['reactions'] += 1
            self._count('reactions')
            self._vm_react_error.pop(key, None)
        except Exception as exc:
            self._vm_react_error[key] = type(exc).__name__ + ': ' + str(exc)[:160]
            seconds = getattr(exc, 'seconds', None)
            if isinstance(seconds, (int, float)) and seconds > 0:
                self._vm_react_last[key] = time.monotonic() + seconds + 3

    @loader.command()
    @loader.owner
    async def vmreact(self, message):
        """[ID] эмодзи либо реплай на эмодзи; 0 — все группы."""
        try:
            target, text = _split_args(utils.get_args_raw(message) or '')
            key, title = await self._target(message, target)
            src = message if text else await message.get_reply_message()
            text = text or (getattr(src, 'raw_text', '') or '').strip()
            specs = self._reaction_values(src, text)
            self._set_pref(key, title=title, reactions=specs, react=True)
            self._vm_react_last.pop(key, None)
            await message.delete()
        except Exception as exc:
            await self._say(message, 'Ошибка: ' + html.escape(str(exc))[:300])

    @loader.command()
    @loader.owner
    async def vmreactoff(self, message):
        """[ID] — отключить реакции в группе (0 — глобально)."""
        try:
            key = await self._key(message, utils.get_args_raw(message) or '')
            self._set_pref(key, react=False)
            await self._say(message, 'Автореакции отключены.')
        except Exception as exc:
            await self._say(message, html.escape(str(exc)))

    @loader.command()
    @loader.owner
    async def vmadd(self, message):
        """[ID] текст или реплай — добавить случайный автоответ."""
        try:
            target, text = _split_args(utils.get_args_raw(message) or '')
            key, title = await self._target(message, target)
            async with self._vm_edit_lock:
                rules = self._rules()
                old = rules.get(key)
                if not old or len(old.get('alternatives', [])) >= 9:
                    raise ValueError('Сначала .vmset. Максимум 10 ответов на настройку.')
                item = await self._make_rule(await message.get_reply_message() if not text else None, text)
                if text:
                    raw = message.raw_text or ''
                    item['emoji'] = _emoji_records(message, text, len(raw[:len(raw.rstrip())-len(text)].encode('utf-16-le'))//2)
                rules[key] = dict(old, alternatives=list(old.get('alternatives', [])) + [item])
                try:
                    self.set('rules', rules)
                except Exception:
                    self._remove_file(item)
                    raise
            await self._say(message, 'Автоответ добавлен в случайную коллекцию.')
        except Exception as exc:
            await self._say(message, html.escape(str(exc)))

    @loader.command()
    @loader.owner
    async def vmpriority(self, message):
        """ID пользователя [текст] — отдельный ответ в текущей группе или реплай на медиа."""
        await self._special_rule(message, 'user')

    @loader.command()
    @loader.owner
    async def vmalias(self, message):
        """@username [текст] — отдельный ответ на свой активный username."""
        await self._special_rule(message, 'alias')

    async def _special_rule(self, message, kind):
        try:
            parts = (utils.get_args_raw(message) or '').split(maxsplit=1)
            if not parts:
                raise ValueError('Укажи ID или свой username.')
            token = parts[0].lstrip('@').casefold()
            if kind == 'user' and not token.isdigit() or kind == 'alias' and token not in self._vm_usernames:
                raise ValueError('Неверный ID или неактивный username.')
            key, title = await self._target(message, None)
            scope = key + ':' + kind + ':' + token
            text = parts[1] if len(parts) > 1 else ''
            async with self._vm_edit_lock:
                rules = self._rules()
                old = rules.get(scope)
                if text == '--delete':
                    if old:
                        rules.pop(scope)
                        self.set('rules', rules)
                        self._remove_pool(old)
                else:
                    if not old and len(rules) >= MAX_RULES:
                        raise ValueError('Лимит настроек достигнут.')
                    rule = await self._make_rule(await message.get_reply_message() if not text else None, text)
                    if text:
                        raw = message.raw_text or ''
                        rule['emoji'] = _emoji_records(message, text, len(raw[:len(raw.rstrip())-len(text)].encode('utf-16-le'))//2)
                    rules[scope] = dict(rule, title=title + ' / ' + token)
                    self.set('rules', rules)
                    self._remove_pool(old)
            await self._say(message, 'Индивидуальная настройка сохранена.')
        except Exception as exc:
            await self._say(message, html.escape(str(exc)))

    @loader.command()
    @loader.owner
    async def vmignore(self, message):
        """ID пользователя [ID чата] — переключить исключение автоответов и реакций."""
        try:
            parts = (utils.get_args_raw(message) or '').split()
            if len(parts) not in (1, 2) or not parts[0].isdigit():
                raise ValueError('Формат: .vmignore ID_пользователя [ID_чата или 0].')
            key = await self._key(message, parts[1] if len(parts) == 2 else '')
            p = self._prefs().get(key, {})
            ignored = set(p.get('ignore', []))
            if parts[0] in ignored:
                ignored.remove(parts[0])
            else:
                ignored.add(parts[0])
            self._set_pref(key, ignore=sorted(ignored))
            await self._say(message, 'Исключения: ' + html.escape(', '.join(sorted(ignored)) or 'нет'))
        except Exception as exc:
            await self._say(message, html.escape(str(exc)))

    @loader.command()
    @loader.owner
    async def vmoption(self, message):
        """[ID] параметр значение — настройки чата; 0 — глобально."""
        try:
            target, text = _split_args(utils.get_args_raw(message) or '')
            key, title = await self._target(message, target)
            name, val = text.split(maxsplit=1)
            if name in ('reply', 'react', 'notice', 'pure_only', 'react_pure'):
                if val not in ('on', 'off', 'default'):
                    raise ValueError('Значение: on / off / default.')
                if val == 'default':
                    p = self._prefs(); p.get(key, {}).pop(name, None); self.set('prefs', p)
                    return await self._say(message, 'Восстановлено наследование.')
                value = val == 'on'
            elif name in ('delay', 'reaction_cooldown'):
                value = int(val)
                if not (0 <= value <= 60 if name == 'delay' else 1 <= value <= 3600):
                    raise ValueError('Недопустимое время.')
            elif name == 'schedule':
                if val == 'off':
                    value = None
                else:
                    a, b = val.split('-')
                    def minute(x):
                        h, m = map(int, x.split(':'))
                        if not 0 <= h <= 23 or not 0 <= m <= 59: raise ValueError('Неверное время.')
                        return h*60+m
                    value = [minute(a), minute(b)]
                    if value[0] == value[1]: raise ValueError('Начало и конец совпадают.')
            else:
                raise ValueError('Параметры: reply, react, notice, pure_only, react_pure, delay, reaction_cooldown, schedule.')
            self._set_pref(key, title=title, **{name:value})
            await self._say(message, 'Настройка сохранена.')
        except Exception as exc:
            await self._say(message, html.escape(str(exc)))

    @loader.command()
    @loader.owner
    async def vmkeyword(self, message):
        """слово | эмодзи — реакция по слову в упоминании, в текущей группе."""
        try:
            raw = utils.get_args_raw(message) or ''
            word, text = (x.strip() for x in raw.split('|', 1))
            if not word or len(word) > 80: raise ValueError('Укажи слово до 80 символов.')
            key, title = await self._target(message, None)
            kw = dict(self._prefs().get(key, {}).get('keywords', {}))
            if text == 'off': kw.pop(word.casefold(), None)
            else: kw[word.casefold()] = self._reaction_values(message, text)
            self._set_pref(key, title=title, keywords=kw)
            await self._say(message, 'Правило реакции сохранено.')
        except Exception as exc:
            await self._say(message, html.escape(str(exc)))

    @loader.command()
    @loader.owner
    async def vmpause(self, message):
        """минуты — пауза автоответов и реакций во всех группах; 0 — отменить."""
        try:
            n = int(utils.get_args_raw(message) or '')
            if not 0 <= n <= 10080: raise ValueError('Допустимо 0–10080 минут.')
            self.set('pause_until', time.time() + n*60 if n else 0)
            await self._say(message, f'Пауза: {n} мин. Уведомления продолжают работать.')
        except Exception as exc:
            await self._say(message, html.escape(str(exc)))

    @loader.command()
    @loader.owner
    async def vmpreview(self, message):
        """[ID] — показать случайный автоответ без отправки в исходный чат."""
        try:
            if not message.is_private or int(message.chat_id) != self._vm_uid: raise ValueError('Предпросмотр запускается в Избранном.')
            key = await self._key(message, utils.get_args_raw(message) or '')
            primary = self._rules().get(key)
            if not primary: raise ValueError('Автоответ не настроен.')
            rule = random.choice([primary]+primary.get('alternatives', []))
            if rule.get('kind') == 'text':
                await self._client.send_message(message.chat_id, rule['text'], parse_mode=None, formatting_entities=_emoji_entities(rule))
            else:
                path = self._file_path(rule)
                if not path or not path.is_file(): raise ValueError('Медиа отсутствует.')
                # Use a document preview; do not create a duplicate saved GIF.
                await self._client.send_file(message.chat_id, str(path), force_document=True, caption=rule.get('text',''), parse_mode=None, formatting_entities=_emoji_entities(rule))
        except Exception as exc:
            await self._say(message, html.escape(str(exc)))

    def _notice_markup(self, source, mid, link):
        buttons = [[{'text':'Перейти к сообщению','url':link}]] if link else []
        buttons += [[{'text':'Ответить', 'input':'Введите ответ и выберите результат', 'handler':self._notice_reply_input, 'args':(source,mid)},
                     {'text':'Поставить реакцию','callback':self._notice_react_prompt,'args':(source,mid)}],
                    [{'text':'Удалить уведомление','action':'close'}]]
        return buttons

    def _owner_call(self, call):
        return getattr(getattr(call,'from_user',None),'id',None) == self._vm_uid

    async def _notice_reply_input(self, call, query, source, mid):
        if not self._owner_call(call): return
        text = query.strip()
        if not text or len(text.encode('utf-16-le'))//2 > 4096: return
        try:
            destination = self._notify_config().get('chat')
            if not destination: return
            await self._private_destination(destination)
            target = await self._client.get_messages(int(source), ids=int(mid))
            if not target or not getattr(target,'is_group',False) or not _is_mention(target,self._vm_uid,self._vm_usernames):
                raise ValueError('Исходное упоминание недоступно.')
            await self._client.send_message(int(source), text, reply_to=int(mid), parse_mode=None, link_preview=False)
            link=self._message_link(target,await target.get_chat())
            await call.edit('✅ <b>Ответ отправлен.</b>', reply_markup=([[{'text':'Перейти к сообщению','url':link}]] if link else [])+[[{'text':'Закрыть','action':'close'}]])
        except Exception as exc:
            self._vm_notify_error = 'Ответ из уведомления: ' + type(exc).__name__ + ': ' + str(exc)[:200]
            log.warning('VetkaMention: ошибка интерактивного ответа (%s)',type(exc).__name__)

    async def _notice_react_prompt(self, call, source, mid):
        if not self._owner_call(call): return await call.answer('Только владелец.', show_alert=True)
        specs = self._effective(source).get('reactions', [])
        if not specs: specs = [{'emoji':x} for x in ('👍','❤️','👀','🤡')]
        rows = [[{'text':spec['emoji'], 'callback':self._notice_react_click,'args':(source,mid,spec)} for spec in specs[i:i+4]] for i in range(0,len(specs),4)]
        rows.append([{'text':'Закрыть','action':'close'}])
        await call.edit('<b>Выбери реакцию для исходного сообщения.</b>',reply_markup=rows)

    async def _notice_react_click(self, call, source, mid, spec):
        if not self._owner_call(call): return await call.answer('Только владелец.',show_alert=True)
        try:
            target=await self._client.get_messages(int(source),ids=int(mid))
            if not target or not getattr(target,'is_group',False) or not _is_mention(target,self._vm_uid,self._vm_usernames): raise ValueError('Исходное упоминание недоступно.')
            await self._react(await self._client.get_input_entity(int(source)),mid,spec)
            await call.answer('Реакция поставлена.')
            chat=await target.get_chat(); link=self._message_link(target,chat)
            await call.edit('✅ <b>Реакция поставлена.</b>',reply_markup=([[{'text':'Перейти к сообщению','url':link}]] if link else [])+[[{'text':'Закрыть','action':'close'}]])
        except Exception as exc:
            await call.answer(str(exc)[:150],show_alert=True)

    async def _manual_source(self, message):
        if str(message.chat_id) != self._notify_config().get('chat'):
            raise ValueError('Команда доступна только в назначенном чате уведомлений.')
        await self._private_destination(str(message.chat_id))
        source, mid, text = (utils.get_args_raw(message) or '').split(maxsplit=2)
        if not re.fullmatch(r'-\d+', source) or not mid.isdigit() or not text.strip(): raise ValueError('Неверные параметры.')
        target = await self._client.get_messages(int(source), ids=int(mid))
        if not target or not getattr(target,'is_group',False) or not _is_mention(target,self._vm_uid,self._vm_usernames):
            raise ValueError('Исходное упоминание недоступно.')
        return int(source), int(mid), text

    @loader.command()
    @loader.owner
    async def vmanswer(self, message):
        """ID_чата ID_сообщения текст — ответить из группы уведомлений."""
        try:
            source, mid, text = await self._manual_source(message)
            await self._client.send_message(source, text, reply_to=mid, parse_mode=None, link_preview=False)
            await message.delete()
        except Exception as exc:
            await self._say(message, html.escape(str(exc)))

    @loader.command()
    @loader.owner
    async def vmputreact(self, message):
        """ID_чата ID_сообщения эмодзи — поставить реакцию из уведомлений."""
        try:
            source, mid, text = await self._manual_source(message)
            specs = self._reaction_values(message, text)
            if len(specs) != 1: raise ValueError('Выбери одну реакцию.')
            await self._react(await self._client.get_input_entity(source), mid, specs[0])
            await message.delete()
        except Exception as exc:
            await self._say(message, html.escape(str(exc)))

    @loader.command()
    @loader.owner
    async def vm(self, message):
        """Главное меню управления VetkaMention."""
        # Never display other groups' private settings in a public chat.
        if not message.is_private or int(message.chat_id) != self._vm_uid:
            return await self._say(message, 'Открой .vm в Избранном.')
        text, buttons = self._menu('home', '*', 0)
        await self.inline.form(text=text, message=message, reply_markup=buttons, force_me=True, ttl=600)

    def _menu(self, page, key, index):
        def btn(label, target, scope=key, i=0):
            return {'text':label,'callback':self._menu_callback,'args':(target,scope,i)}
        back = [btn('Назад','home'), {'text':'Закрыть','action':'close'}]
        daily = self.get('daily', {}) or {}
        if daily.get('date') != datetime.datetime.now(datetime.timezone.utc).date().isoformat(): daily = {}
        if page == 'home':
            text = f'{ICON} <b>VetkaMention v{_VERSION}</b>\n\nАвтоответы: {"вкл." if self.config["auto_reply"] else "выкл."}\nАвтореакции: {"вкл." if self.config["auto_react"] else "выкл."}\nУведомления: {"вкл." if self._notify_config().get("enabled") and self.config["notifications"] else "выкл."}\n\n<b>Сегодня (UTC)</b>\nУпоминания: {daily.get("mentions",0)} · ответы: {daily.get("replies",0)}\nРеакции: {daily.get("reactions",0)} · уведомления: {daily.get("sent",0)}'
            return text, [[btn('Автоответы','replies'),btn('Автореакции','reactions')],[btn('Уведомления','notify'),btn('Чаты','chats')],[btn('Исключения','ignore'),btn('История','history')],[btn('Настройки','settings')],[{'text':'Закрыть','action':'close'}]]
        if page == 'chats':
            keys = sorted(set(k for k in self._rules() if ':' not in k) | set(self._prefs()) | {'*'})
            pages = max(1,(len(keys)+5)//6); index = min(max(0,index),pages-1)
            rows = [[btn(str(self._effective(k).get('title') or self._rules().get(k,{}).get('title') or ('Все группы' if k=='*' else k))[:45],'chat',k)] for k in keys[index*6:index*6+6]]
            rows += [[btn('◀','chats','*',index-1),btn(f'{index+1}/{pages}','chats','*',index),btn('▶','chats','*',index+1)],back]
            return '<b>Настроенные чаты</b>', rows
        if page == 'chat':
            p=self._effective(key); r=self._rules().get(key,{})
            text = f'<b>{html.escape(str(p.get("title") or r.get("title") or key))}</b>\nID: <code>{html.escape(key)}</code>\nОтветов: {1+len(r.get("alternatives",[])) if r else 0}\nРеакции: '+html.escape(' '.join(x['emoji'] for x in p.get('reactions',[])) or 'нет')
            rows=[]
            for name,label,default in [('reply','Автоответы',True),('react','Автореакции',True),('notice','Уведомления',True),('pure_only','Только чистый @username',self.config['pure_only']),('react_pure','Реакция на чистый @username',self.config['react_pure'])]:
                rows.append([btn(('✅ ' if p.get(name,default) else '❌ ')+label,'toggle:'+name,key)])
            rows += [[btn('Назад','chats'),{'text':'Закрыть','action':'close'}]]
            return text,rows
        if page == 'history':
            history=list(reversed(self.get('history',[]) or [])); pages=max(1,(len(history)+7)//8); index=min(max(0,index),pages-1)
            lines=['<b>История упоминаний</b> (UTC)']
            for h in history[index*8:index*8+8]:
                stamp=datetime.datetime.fromtimestamp(h['time'],datetime.timezone.utc).strftime('%d.%m %H:%M')
                lines.append(f'{stamp} · <code>{h["chat"]}</code> / {h["id"]} · {html.escape(h["sender"])}')
            return '\n'.join(lines),[[btn('◀','history','*',index-1),btn(f'{index+1}/{pages}','history','*',index),btn('▶','history','*',index+1)],back]
        if page == 'notify':
            n=self._notify_config(); text=f'<b>Уведомления</b>\nЧат: <code>{html.escape(str(n.get("chat","не задан")))}</code>\nОчередь: {self._vm_pending.qsize()}\nОшибка: {html.escape(self._vm_notify_error or "нет")}\n<code>.vmnotify [ID]</code> — назначить группу.'
            return text,[[btn('Вкл./выкл.','notifytoggle')],back]
        instructions={'replies':'<b>Автоответы</b>\n.vmset — установить\n.vmadd — добавить случайный ответ\n.vmpreview ID — предпросмотр\n.vmset 0 текст — глобальный ответ', 'reactions':'<b>Автореакции</b>\n.vmreact 🤡 👀 — выбор реакций\n.vmreactoff — отключить\n.vmkeyword слово | ❤️ — реакция по слову\nОшибки: '+html.escape(str(self._vm_react_error)[:500]), 'ignore':'<b>Исключения</b>\n.vmignore ID [ID чата] — переключить\n.vmoption ID notice off — исключить чат из уведомлений\n'+html.escape(str({k:v.get('ignore',[]) for k,v in self._prefs().items() if v.get('ignore')})[:800]),'settings':'<b>Настройки</b>\n.cfg VetkaMention — общие параметры\n.vmoption — индивидуальные\n.vmpause — временная пауза\n.vmbackup / .vmrestore — настройки'}
        return instructions.get(page,'Настройки'),[[btn('Чаты','chats')],back]

    async def _menu_callback(self, call, page, key, index):
        if not self._owner_call(call): return await call.answer('Только владелец.',show_alert=True)
        if page.startswith('toggle:'):
            name=page.split(':',1)[1]; defaults={'pure_only':self.config['pure_only'],'react_pure':self.config['react_pure']}
            self._set_pref(key,**{name:not self._effective(key).get(name,defaults.get(name,True))}); page='chat'
        if page=='notifytoggle':
            n=self._notify_config()
            if not n.get('chat'): return await call.answer('Сначала .vmnotify',show_alert=True)
            self.set('notify',dict(n,enabled=not n.get('enabled'))); page='notify'
        text,buttons=self._menu(page,key,index)
        await call.edit(text,reply_markup=buttons)

    @loader.command()
    @loader.owner
    async def vmbackup(self, message):
        """Экспорт настроек JSON (без медиа и истории)."""
        if not message.is_private or int(message.chat_id)!=self._vm_uid: return await self._say(message,'Только в Избранном.')
        data={'version':2,'owner':self._vm_uid,'rules':self._rules(),'prefs':self._prefs(),'notify':self._notify_config(),'config':{k:self.config[k] for k in self.config}}
        f=io.BytesIO(json.dumps(data,ensure_ascii=False,indent=2).encode()); f.name='VetkaMention_settings.json'
        await self._client.send_file(message.chat_id,f,caption='Резервная копия настроек (без медиафайлов).')

    @loader.command()
    @loader.owner
    async def vmrestore(self, message):
        """Реплай на свой JSON + слово confirm — восстановить настройки."""
        try:
            if not message.is_private or int(message.chat_id)!=self._vm_uid: raise ValueError('Только в Избранном.')
            if (utils.get_args_raw(message) or '').strip()!='confirm': raise ValueError('Реплай на свою копию: .vmrestore confirm. Заменяет настройки.')
            reply=await message.get_reply_message()
            if not reply or not getattr(reply,'document',None) or not 0<reply.document.size<=1024*1024: raise ValueError('Нужен JSON до 1 МБ.')
            data=json.loads(await self._client.download_media(reply,bytes))
            if data.get('version')!=2 or data.get('owner')!=self._vm_uid: raise ValueError('Копия другого аккаунта или версии.')
            rules=data['rules']; prefs=data['prefs']; notify=data['notify']; conf=data['config']
            if not all(isinstance(x,dict) for x in (rules,prefs,notify,conf)) or len(rules)>MAX_RULES or len(prefs)>500: raise ValueError('Некорректная копия.')
            for k,r in rules.items():
                if not re.fullmatch(r'(?:\*|-\d+)(?::(?:user:\d+|alias:[a-z0-9_]+))?',k) or not isinstance(r,dict): raise ValueError('Некорректное правило.')
                for item in [r]+r.get('alternatives',[]):
                    if item.get('kind') not in ('text','gif','photo','image') or not isinstance(item.get('text'),str): raise ValueError('Некорректный ответ.')
                    if item.get('kind')!='text':
                        path=self._file_path(item)
                        if not path or not path.is_file(): raise ValueError('Медиафайл отсутствует; восстановление отменено.')
            if notify.get('enabled'): await self._private_destination(notify['chat'])
            # Validate config through the same validators used by CFG before committing.
            for k,v in conf.items():
                if k not in self.config or type(v) is not type(self.config[k]): raise ValueError('Некорректная конфигурация.')
            async with self._vm_edit_lock:
                self.set('rules',rules); self.set('prefs',prefs); self.set('notify',dict(notify,enabled=False))
                # Require explicit re-enable of notification destination after restore.
                for k,v in conf.items(): self.config[k]=v
            await self._say(message,'Настройки восстановлены. Уведомления выключены до повторной .vmnotify.')
        except Exception as exc:
            await self._say(message,html.escape(str(exc)))

    @loader.command()
    @loader.owner
    async def vmhelp(self, message):
        """Справка по командам VetkaMention."""
        await self._say(message, f'{ICON} <b>VetkaMention v{_VERSION}</b>\n\n'
            '<code>.vm</code> — меню в Избранном; <code>.cfg VetkaMention</code> — настройки.\n'
            '<code>.vmset [ID] текст</code> или реплай — установить автоответ; <code>.vmadd</code> — добавить случайный. ID 0 — все группы.\n'
            '<code>.vmon</code> / <code>.vmoff</code> / <code>.vmdel</code> / <code>.vmlist</code> — управление.\n'
            '<code>.vmreact [ID] 🤡 👀</code> или реплай на кастомный эмодзи; <code>.vmreactoff</code> — выключить.\n'
            '<code>.vmkeyword слово | ❤️</code> — реакция по слову.\n'
            '<code>.vmpriority ID текст</code> / <code>.vmalias @username текст</code> — индивидуальный ответ; вместо текста --delete для удаления.\n'
            '<code>.vmignore ID [ID чата]</code> — исключение человека.\n'
            '<code>.vmoption [ID] pure_only on</code> — режим ответа; reply/react/notice/react_pure on|off|default.\n'
            '<code>.vmoption schedule 22:00-07:00</code> — расписание; schedule off — сброс; timezone в CFG.\n'
            '<code>.vmoption delay 3</code> — задержка; reaction_cooldown 5 — пауза реакций.\n'
            '<code>.vmcooldown 15 [ID]</code> — пауза ответов. <code>.vmpause 30</code> — пауза на 30 минут (0 — снять).\n'
            '<code>.vmpreview ID</code> — предпросмотр.\n'
            '<code>.vmnotify [ID]</code> / <code>.vmnotifyoff</code> / <code>.vmnotifyall</code> / <code>.vmnotifystatus</code> — уведомления.\n'
            '<code>.vmchatid</code> — ID чата. <code>.vmbackup</code> / <code>.vmrestore confirm</code> — настройки без медиа.\n\n'
            'По умолчанию ответ только на отдельный @username; реакции на упоминания в тексте. Уведомления независимы. Платные реакции не используются.')
