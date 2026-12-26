# meta developer: @dima_vetvistiy
# meta banner: https://i.ibb.co/LzxQnw6b/50-F38-A00-583-B-4907-A5-E6-8-E320-E71-C9-C9.png

__version__ = (1, 0, 0)

import asyncio
import re
import shlex
import time
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from html import escape
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from herokutl import utils as tg_utils
from .. import loader, utils

ICON = '<tg-emoji emoji-id="5431449001532594346">⚡️</tg-emoji>'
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


def _bounds(opts, tz):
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


def _date(message):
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
class VetkaTimeSearchMod(loader.Module):
    """Поиск сообщений по времени, отправителю, ссылке и похожему тексту."""
    strings = {'name': 'VetkaTimeSearch'}

    async def client_ready(self):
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
        low, high, target = _bounds(opts, tz)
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
                d = _date(m)
                if low and d < low: break
                if high and (d > high if target else d >= high): continue
                if count >= MAX_SCAN: capped = True; break
                count += 1; accept(m)
                # Yield periodically for the userbot's other tasks.
                if count % 100 == 0: await asyncio.sleep(0)
        if opts['text']:
            rows.sort(key=lambda x: (-x[1], abs((_date(x[0])-target).total_seconds()) if target else -_date(x[0]).timestamp()))
        elif target:
            rows.sort(key=lambda x: (abs((_date(x[0])-target).total_seconds()), -x[0].id))
        else: rows.sort(key=lambda x: -_date(x[0]).timestamp())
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
            result.append(dict(id=m.id, date=_date(m).astimezone(tz).strftime('%d.%m.%Y %H:%M:%S'),sender=names[sid][:90],text=text[:230]+('…' if len(text)>230 else ''),link=_link(entity,m.id),score=score))
        return result

    def _view(self, key, page):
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
        text,buttons=self._view(key,page)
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
                await self._say(message,ICON+' <b>Ищу сообщения…</b>')
                rows,count,capped=await asyncio.wait_for(self._search(entity,opts,tz,message),timeout=90)
                if not rows:
                    return await self._say(message,f'<b>Совпадений не найдено.</b>\nПроверено: {count}'+ ('\nДостигнут лимит поиска; уточни дату или время.' if capped else ''))
                records=await asyncio.wait_for(self._records(entity,rows,tz),timeout=30)
                now=time.monotonic(); self._views={k:v for k,v in self._views.items() if v['expires']>now}
                while len(self._views)>=5: self._views.pop(next(iter(self._views)))
                key=uuid4().hex
                title=getattr(entity,'title',None) or getattr(entity,'first_name',None) or str(tg_utils.get_peer_id(entity))
                self._views[key]=dict(records=records,count=count,capped=capped,title=str(title)[:120],tz=str(tz),fuzzy=bool(opts['text']),expires=now+TTL)
                text,buttons=self._view(key,0)
                try:
                    if getattr(self.inline,'init_complete',False):
                        form=await self.inline.form(text=text,message=message,reply_markup=buttons,force_me=True,ttl=TTL)
                        if form: return
                except Exception: pass
                # Plain HTML fallback with all found results accessible in pages.
                for offset in range(0,len(records),PAGE):
                    part,_=self._view(key,offset//PAGE)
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
