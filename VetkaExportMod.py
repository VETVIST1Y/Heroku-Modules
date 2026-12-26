# meta developer: @dima_vetvistiy
# meta banner: https://i.ibb.co/LzxQnw6b/50-F38-A00-583-B-4907-A5-E6-8-E320-E71-C9-C9.png

__version__ = (1, 0, 0)

import asyncio
import datetime as dt
import html
import re
import tempfile
import time
from pathlib import Path

from herokutl.tl.types import User
from .. import loader, utils

ICON = '<tg-emoji emoji-id="5433653135799228968">📁</tg-emoji>'
OK = '<tg-emoji emoji-id="5427009714745517609">✅</tg-emoji>'


def _target(value):
    value = value.strip()
    if re.fullmatch(r'\d{1,20}', value):
        return int(value)
    if re.fullmatch(r'@?[A-Za-z][A-Za-z0-9_]{2,31}', value):
        return '@' + value.lstrip('@')
    raise ValueError('Укажи @username или числовой ID пользователя.')


def _name(user):
    return ' '.join(filter(None, (getattr(user, 'first_name', None),
                                   getattr(user, 'last_name', None)))) or str(user.id)


def _date(value):
    if not isinstance(value, dt.datetime):
        return 'неизвестно'
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')


def _one_line(value):
    return str(value).replace('\r', ' ').replace('\n', ' ')


def _media(msg):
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


def _record(msg, own_id, own_name, other_id, other_name):
    sender = getattr(msg, 'sender_id', None)
    if getattr(msg, 'out', False) or sender == own_id:
        author = own_name + ' (я)'
    elif sender == other_id:
        author = other_name
    elif sender is not None:
        author = 'ID ' + str(sender)
    else:
        author = other_name if not getattr(msg, 'action', None) else 'Служебное сообщение'
    head = f'[{_date(getattr(msg, "date", None))}] {_one_line(author)} | ID сообщения: {msg.id}'
    lines = [head]
    if getattr(msg, 'reply_to_msg_id', None):
        lines.append(f'  Ответ на сообщение: {msg.reply_to_msg_id}')
    if getattr(msg, 'edit_date', None):
        lines.append('  Изменено: ' + _date(msg.edit_date))
    action = getattr(msg, 'action', None)
    if action:
        lines.append('  [Служебное событие: ' + type(action).__name__ + ']')
    media = _media(msg)
    if media:
        lines.append('  [' + media + ' — без вложения]')
    text = getattr(msg, 'raw_text', None) or getattr(msg, 'message', None) or ''
    if text:
        lines.extend('  ' + line for line in str(text).splitlines())
    if len(lines) == 1:
        lines.append('  [Нет доступного текста]')
    return '\n'.join(lines) + '\n\n'


@loader.tds
class VetkaExportMod(loader.Module):
    """Экспорт доступной личной переписки в TXT."""

    strings = {'name': 'VetkaExport'}

    async def client_ready(self):
        self._ve_me = await self._client.get_me()
        self._ve_job = None

    def _private_owner(self, message):
        return (bool(getattr(message, 'out', False)) and
                getattr(message, 'chat_id', None) == self._ve_me.id)

    async def _edit(self, message, text):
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
                await self._edit(message, '🔒 Используй .vexport только в Избранном.')
            return
        if self._ve_job is not None:
            return await self._edit(message, '⏳ Экспорт уже выполняется. .vexportcancel — отменить.')
        try:
            target = _target(utils.get_args_raw(message) or '')
        except ValueError as exc:
            return await self._edit(message, html.escape(str(exc)))
        # Reserve the job before the first await to prevent simultaneous exports.
        self._ve_job = asyncio.current_task()
        count = 0
        try:
            await self._edit(message, ICON + ' <b>Получаю переписку…</b>')
            entity = await self._client.get_entity(target)
            if not isinstance(entity, User) or entity.id == self._ve_me.id:
                return await self._edit(message, 'Укажи другого пользователя, а не группу, канал или себя.')
            other = _name(entity)
            own = _name(self._ve_me)
            label = re.sub(r'[^A-Za-z0-9_-]', '_', getattr(entity, 'username', None) or str(entity.id))[:48]
            filename = f'VetkaExport_{label}_{dt.datetime.now(dt.timezone.utc):%Y%m%d_%H%M%S}.txt'
            # TemporaryDirectory uses a private directory and removes the export on exit.
            with tempfile.TemporaryDirectory(prefix='vetka_export_', dir=Path(utils.get_base_dir()).resolve().parent) as tmp:
                path = Path(tmp) / filename
                progress = time.monotonic()
                with path.open('w', encoding='utf-8', newline='\n', errors='replace') as output:
                    output.write('VetkaExport v1.0.0 — личная переписка\n')
                    output.write(f'Участники: {_one_line(own)} ({self._ve_me.id}) / {_one_line(other)} ({entity.id})\n')
                    output.write(f'Экспорт начат: {_date(dt.datetime.now(dt.timezone.utc))}\n')
                    output.write('Время: UTC. Порядок: от старых сообщений к новым.\n')
                    output.write('Вложения обозначены текстом, но не скачаны.\n\n')
                    async for msg in self._client.iter_messages(entity, limit=None, reverse=True, wait_time=1):
                        output.write(_record(msg, self._ve_me.id, own, entity.id, other))
                        count += 1
                        now = time.monotonic()
                        if now - progress >= 12:
                            progress = now
                            await self._edit(message, f'{ICON} <b>Экспорт переписки</b>\nОбработано: <code>{count:,}</code>\nОтмена: <code>.vexportcancel</code>')
                    output.write(f'Всего сообщений: {count}\n')
                if not count:
                    return await self._edit(message, 'Доступная переписка с этим пользователем не найдена.')
                await self._edit(message, f'{ICON} <b>Отправляю файл…</b>\nСообщений: <code>{count:,}</code>')
                await self._client.send_file('me', str(path), force_document=True,
                                             caption=f'Переписка: {html.escape(_one_line(other))}\nСообщений: {count:,}\nВремя: UTC. Без вложений.',
                                             parse_mode='html')
            await self._edit(message, f'{OK} <b>Экспорт завершён.</b>\nСообщений: <code>{count:,}</code>')
        except asyncio.CancelledError:
            await self._edit(message, f'Экспорт отменён. Обработано: {count:,}.')
            raise
        except Exception as exc:
            # Do not show raw exception strings: they may contain private data.
            wait = getattr(exc, 'seconds', None)
            detail = f' Повтори через {int(wait)} сек.' if isinstance(wait, (int, float)) and wait > 0 else ''
            await self._edit(message, f'❌ Экспорт не завершён. Обработано: {count:,}.\nОшибка: <code>{html.escape(type(exc).__name__)}</code>.{detail}')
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
            return await self._edit(message, 'Нет активного экспорта.')
        job.cancel()
        await self._edit(message, 'Отмена экспорта запрошена.')

    @loader.command()
    @loader.owner
    async def vexporthelp(self, message):
        """Инструкция по экспорту переписки."""
        if not self._private_owner(message):
            return
        await self._edit(message, ICON + ' <b>VetkaExport v1.0.0</b>\n\n'
                         '<code>.vexport @username</code> — личная переписка в TXT.\n'
                         '<code>.vexport 123456789</code> — поиск по ID, если он доступен в сессии.\n'
                         '<code>.vexportcancel</code> — отмена.\n\n'
                         'Только в Избранном. Время UTC. Вложения отмечаются текстом. '
                         'Удалённые и недоступные сообщения не восстанавливаются.')

    async def on_unload(self):
        job = getattr(self, '_ve_job', None)
        if job is not None and not job.done():
            job.cancel()
