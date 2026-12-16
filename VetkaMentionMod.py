# meta developer: @dima_vetvistiy
# meta banner: https://i.ibb.co/LzxQnw6b/50-F38-A00-583-B-4907-A5-E6-8-E320-E71-C9-C9.png

__version__ = (1, 0, 0)

import asyncio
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
        self._vm_dir = Path(utils.get_base_dir()).resolve().parent / 'vetka_mention_media' / str(self._vm_uid)
        self._vm_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    @staticmethod
    def _names(user):
        names = {getattr(user, 'username', '') or ''}
        names.update(getattr(x, 'username', '') for x in (getattr(user, 'usernames', None) or []) if getattr(x, 'active', True))
        return {n.casefold() for n in names if n}

    def _rules(self):
        return dict(self.get('rules', {}) or {})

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
                self._remove_file(old)
                self._vm_errors.pop(key, None)
                self._vm_last.pop(key, None)
            await self._say(message, f'{OK} <b>Автоответ установлен</b>\n\nЧат: <b>{html.escape(title)}</b>\nID: <code>{key}</code>\nТип: {self._kind(rule)}')
        except Exception as exc:
            await self._say(message, f'<b>Не удалось установить автоответ:</b> {html.escape(str(exc))[:500]}')

    @staticmethod
    def _kind(rule):
        return {'text':'текст','photo':'фото','gif':'GIF','image':'изображение'}.get(rule.get('kind'), 'неизвестно')

    async def _toggle(self, message, enabled):
        try:
            key = await self._key(message, utils.get_args_raw(message) or '')
            async with self._vm_edit_lock:
                rules = self._rules()
                if key not in rules:
                    raise ValueError('Автоответ для этого чата не настроен.')
                rules[key] = dict(rules[key], enabled=enabled)
                self.set('rules', rules)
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
                self._remove_file(old)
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
            if not cfg.get('all', True) and source not in self._rules():
                return
            if time.monotonic() < self._vm_notify_until:
                self._vm_stats['skipped'] += 1
                self._vm_last_event = 'Уведомление пропущено: ограничение Telegram'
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
                try:
                    await self._send_notice_safe(destination, text.replace('🔔', ICON, 1), links)
                except Exception as emoji_exc:
                    error = (type(emoji_exc).__name__ + ' ' + str(emoji_exc)).lower()
                    if not any(x in error for x in ('entity', 'emoji', 'parse', 'unsupported tag', 'unsupported start tag')):
                        raise
                    await self._send_notice_safe(destination, text, links)
                self._vm_stats['sent'] += 1
                self._vm_last_event = 'Уведомление отправлено'
                self._vm_notify_error = ''
            except Exception as exc:
                self._vm_stats['errors'] += 1
                self._vm_last_event = 'Ошибка отправки уведомления'
                self._vm_notify_error = type(exc).__name__ + ': ' + str(exc)[:200]
                seconds = getattr(exc, 'seconds', None) or getattr(exc, 'retry_after', None)
                if isinstance(seconds, (float, int)) and seconds > 0:
                    self._vm_notify_until = time.monotonic() + seconds + 3
                log.warning('VetkaMention: ошибка уведомления (%s)', type(exc).__name__)

    @loader.command()
    @loader.owner
    async def vmhelp(self, message):
        """Инструкция по настройке автоответов."""
        await self._say(message, f'{ICON} <b>VetkaMention v1.0.0</b>\n\n'
            '<code>.vmset текст</code> — автоответ в текущей группе.\n'
            '<code>.vmset -1001234567890 текст</code> — настройка по ID.\n'
            '<code>.vmset [ID]</code> — реплаем на текст, фото или GIF.\n'
            '<code>.vmon [ID]</code> / <code>.vmoff [ID]</code> — вкл./выкл.\n'
            '<code>.vmdel [ID]</code> — удалить.\n'
            '<code>.vmcooldown 15 [ID]</code> — пауза в секундах.\n'
            '<code>.vmlist</code> — список чатов.\n'
            '<code>.vmchatid</code> — ID текущего чата.\n'
            '<code>.vmnotify [ID]</code> — группа уведомлений.\n'
            '<code>.vmnotifyoff</code> — выключить уведомления.\n'
            '<code>.vmnotifyall</code> — переключить охват.\n'
            '<code>.vmnotifystatus</code> — состояние уведомлений.\n\n'
            '<i>Ответ только на прямое упоминание. Не на обычный реплай. '
            'Ссылки и ID не учитываются. Повтор одному человеку не чаще раза в минуту. '
            'Медиа до 12 МБ. Настройки сохраняются после перезапуска.</i>')

    @loader.watcher()
    async def watcher(self, message):
        if not getattr(message, 'is_group', False) or getattr(message, 'out', False) or getattr(message, 'sender_id', None) == self._vm_uid:
            return
        if getattr(message, 'sender_id', None) == getattr(self.inline, 'bot_id', None):
            return
        if getattr(message, 'action', None) or not getattr(message, 'id', None) or getattr(message, 'chat_id', None) is None:
            return
        key = str(message.chat_id)
        rule = self._rules().get(key)
        cfg = self._notify_config()
        notify = bool(cfg.get('enabled') and key != cfg.get('chat') and (cfg.get('all', True) or rule is not None))
        if not notify and not (rule and rule.get('enabled')):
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
        if len(self._vm_seen) > 1024:
            self._vm_seen.popitem(last=False)
        self._vm_stats['mentions'] += 1
        self._vm_last_event = 'Распознано упоминание в чате ' + key
        if notify:
            await asyncio.gather(self._auto_reply(message, key), self._bounded_notice(message, key))
        else:
            await self._auto_reply(message, key)

    async def _bounded_notice(self, message, key):
        try:
            await asyncio.wait_for(self._notify_mention(message, key), timeout=20)
        except asyncio.TimeoutError:
            self._vm_stats['errors'] += 1
            self._vm_last_event = 'Тайм-аут доставки'
            self._vm_notify_error = 'Превышено время ожидания уведомления.'

    async def _send_gif(self, peer, message, key, rule, path, formatting):
        # Existing Telegram document avoids new upload and duplicate saved GIFs.
        async with self._vm_gif_lock:
            source = rule.get('gif_source')
            if isinstance(source, (list, tuple)) and len(source) == 2:
                try:
                    original = await self._client.get_messages(int(source[0]), ids=int(source[1]))
                    if original and getattr(original, 'document', None) and not getattr(original, 'noforwards', False):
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
                    if current and current.get('file') == rule.get('file'):
                        rules[key] = dict(current, gif_source=[int(message.chat_id), int(result.id)])
                        self.set('rules', rules)
            return result

    async def _auto_reply(self, message, key):
        rule = self._rules().get(key)
        if not rule or not rule.get('enabled'):
            return
        now = time.monotonic()
        sender_key = (key, getattr(message, 'sender_id', None))
        if (key in self._vm_inflight or now < self._vm_last.get(key, 0)
                or now < self._vm_sender_last.get(sender_key, 0)):
            return
        self._vm_inflight.add(key)
        self._vm_last[key] = now + max(5, int(rule.get('cooldown', 15)))
        self._vm_sender_last[sender_key] = now + 60
        self._vm_sender_last.move_to_end(sender_key)
        if len(self._vm_sender_last) > 2048:
            self._vm_sender_last.popitem(last=False)
        try:
            peer = await message.get_input_chat()
            formatting = _emoji_entities(rule)
            if rule.get('kind') == 'text':
                await self._client.send_message(peer, rule['text'], reply_to=message.id, parse_mode=None, link_preview=False, formatting_entities=formatting)
            else:
                path = self._file_path(rule)
                if rule['kind'] == 'gif':
                    await self._send_gif(peer, message, key, rule, path, formatting)
                else:
                    if not path or not path.is_file():
                        raise ValueError('Медиафайл отсутствует. Установи автоответ заново.')
                    kwargs = {'force_document': True} if rule['kind'] == 'image' else {}
                    await self._client.send_file(peer, str(path), caption=rule.get('text', ''),
                        reply_to=message.id, parse_mode=None, formatting_entities=formatting, **kwargs)
            self._vm_stats['replies'] += 1
            self._vm_errors.pop(key, None)
        except Exception as exc:
            seconds = getattr(exc, 'seconds', None)
            if isinstance(seconds, (int, float)) and seconds > 0:
                self._vm_last[key] = max(self._vm_last[key], time.monotonic() + seconds + 3)
            self._vm_errors[key] = type(exc).__name__ + ': ' + str(exc)[:150]
            log.warning('VetkaMention: ошибка автоответа в %s (%s)', key, type(exc).__name__)
        finally:
            self._vm_inflight.discard(key)
