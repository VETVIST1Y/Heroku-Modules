# meta developer: @dima_vetvistiy
# meta banner: https://i.ibb.co/LzxQnw6b/50-F38-A00-583-B-4907-A5-E6-8-E320-E71-C9-C9.png
__version__ = (1, 0, 1)
import ast
import asyncio
import html
import inspect
import io
import ipaddress
import re
import socket
import sys
from urllib.parse import urlsplit
import aiohttp
from aiohttp.abc import AbstractResolver
from .. import loader, utils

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
class VetkaCheckMod(loader.Module):
    """Статическая проверка модулей без выполнения исходника."""
    strings = {'name': 'VetkaCheck'}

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
