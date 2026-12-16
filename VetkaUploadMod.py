# meta developer: @dima_vetvistiy
# meta banner: https://i.ibb.co/LzxQnw6b/50-F38-A00-583-B-4907-A5-E6-8-E320-E71-C9-C9.png
# scope: heroku_only
import asyncio
import tempfile
import time
import secrets
from pathlib import Path
from html import escape
from urllib.parse import urlsplit
import aiohttp
from .. import loader, utils

__version__ = (1, 0, 0)

@loader.tds
class VetkaUploadMod(loader.Module):
    """Прямые ссылки на изображения через ImgBB."""
    strings = {"name": "VetkaUpload"}
    ICON = '<tg-emoji emoji-id="5431449001532594346">⚡️</tg-emoji>'
    OK = '<tg-emoji emoji-id="5427009714745517609">✅</tg-emoji>'
    WARN = '<tg-emoji emoji-id="5467928559664242360">❗️</tg-emoji>'
    FILE = '<tg-emoji emoji-id="5433653135799228968">📁</tg-emoji>'
    EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}

    def __init__(self):
        self.config = loader.ModuleConfig(
            loader.ConfigValue("imgbb_api_key", "", "API-ключ с https://api.imgbb.com/", validator=loader.validators.Hidden(loader.validators.String())),
            loader.ConfigValue("max_mb", 30, "Максимальный размер изображения, МиБ", validator=loader.validators.Integer(minimum=1, maximum=30)),
        )
        self._pending = {}
        self._lock = asyncio.Lock()

    async def client_ready(self):
        self._owner = (await self._client.get_me()).id

    def _title(self, text):
        return f"{self.ICON} <b>VetkaUpload</b> <code>v1.0.0</code>\n\n{text}"

    async def _allowed(self, call):
        if getattr(getattr(call, 'from_user', None), 'id', None) == self._owner:
            return True
        await call.answer('Только владелец.', show_alert=True)
        return False

    async def _close(self, call, token=None):
        if not await self._allowed(call):
            return
        self._pending.pop(token, None)
        try:
            if await call.delete():
                return
        except Exception:
            pass
        await call.edit(self._title('<i>Меню закрыто.</i>'), reply_markup=[])

    def _prune(self):
        now = time.monotonic()
        for key, value in list(self._pending.items()):
            if value[0] < now:
                self._pending.pop(key, None)

    @loader.command()
    async def upload(self, message):
        """Ответом на фото — прямая ссылка."""
        if not message.out:
            return
        if not self.config["imgbb_api_key"].strip():
            return await utils.answer(message, self._title('Укажи API-ключ в <code>.cfg VetkaUpload</code>. Инструкция: <code>.uploadhelp</code>.'))
        reply = await message.get_reply_message()
        if not reply or not reply.media:
            return await utils.answer(message, self._title('Ответь командой <code>.upload</code> на фото или GIF.'))
        if getattr(reply, 'noforwards', False) or getattr(await message.get_chat(), 'noforwards', False):
            return await utils.answer(message, self._title('Защищённый контент не поддерживается.'))
        if getattr(reply.media, 'ttl_seconds', None):
            return await utils.answer(message, self._title('Исчезающие файлы не поддерживаются.'))
        file = reply.file
        mime = 'image/jpeg' if reply.photo else getattr(file, 'mime_type', '')
        if mime not in self.EXT:
            return await utils.answer(message, self._title('ImgBB поддерживает изображения и GIF, но не видео.'))
        size = getattr(file, 'size', None)
        if not size or size > self.config['max_mb'] * 1024**2:
            return await utils.answer(message, self._title('Размер неизвестен или превышает установленный лимит.'))
        self._prune()
        if len(self._pending) >= 20:
            return await utils.answer(message, self._title('Слишком много открытых меню.'))
        token = secrets.token_hex(12)
        self._pending[token] = (time.monotonic()+900, reply, mime, size)
        text = self._title(f"{self.FILE} <b>Файл готов к загрузке</b>\n\n• <b>Формат:</b> <code>{escape(mime)}</code>\n• <b>Размер:</b> <code>{size/1024**2:.2f} МиБ</code>\n\n<i>Файл будет передан внешнему сервису. Любой, у кого есть ссылка, сможет его открыть.</i>")
        try:
            form = await self.inline.form(text=text, message=message, reply_markup=[[{'text':'☁️ Загрузить в ImgBB','callback':self._upload,'args':(token,)}],[{'text':'❌ Закрыть','callback':self._close,'args':(token,)}]], force_me=True, ttl=900)
            if not form:
                self._pending.pop(token,None)
        except Exception:
            self._pending.pop(token,None)
            await utils.answer(message,self._title('Не удалось открыть меню.'))

    async def _upload(self, call, token):
        if not await self._allowed(call):
            return
        self._prune()
        if token not in self._pending:
            return await call.answer('Меню устарело.', show_alert=True)
        if self._lock.locked():
            return await call.answer('Другая загрузка уже выполняется.', show_alert=True)
        _, reply, mime, size = self._pending[token]
        key = self.config['imgbb_api_key'].strip()
        if not key:
            return await call.answer('Укажи API-ключ в настройках.', show_alert=True)
        cap = min(32_000_000, self.config['max_mb']*1024**2)
        if size > cap:
            return await call.edit(self._title('Файл превышает лимит.'),reply_markup=[])
        async with self._lock:
            self._pending.pop(token, None)
            try:
                await call.edit(self._title('<i>Загрузка файла…</i>'), reply_markup=[])
                with tempfile.TemporaryDirectory(prefix='vetkaupload-') as folder:
                    path = Path(folder)/('media'+self.EXT[mime])
                    await asyncio.wait_for(self._client.download_media(reply,file=str(path)),120)
                    if not path.is_file() or not 0 < path.stat().st_size <= cap:
                        raise ValueError('Размер файла превышает лимит или файл пуст.')
                    actual = path.stat().st_size
                    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300,connect=20)) as session:
                        with path.open('rb') as stream:
                            data = aiohttp.FormData()
                            data.add_field('key', key)
                            data.add_field('image', stream, filename=path.name, content_type=mime)
                            async with session.post('https://api.imgbb.com/1/upload', data=data, allow_redirects=False) as response:
                                if response.status != 200:
                                    hint = ' Проверь API-ключ.' if response.status in (400,401,403) else ''
                                    raise ValueError(f'ImgBB: HTTP {response.status}.' + hint)
                                result = await response.json(content_type=None)
                                if not result.get('success'):
                                    raise ValueError('ImgBB отклонил загрузку.')
                                link = result.get('data', {}).get('url', '')
                    parsed = urlsplit(link)
                    if parsed.scheme != 'https' or parsed.netloc != 'i.ibb.co' or not parsed.path or any(c.isspace() for c in link):
                        raise ValueError('ImgBB не вернул корректную прямую ссылку.')
                expiry = 'Без заданного срока'
                text = self._title(f"{self.OK} <b>Файл загружен</b>\n\n• <b>Хостинг:</b> <code>ImgBB</code>\n• <b>Размер:</b> <code>{actual/1024**2:.2f} МиБ</code>\n• <b>Срок:</b> <code>{expiry}</code>\n\n<b>Прямая ссылка:</b>\n<code>{escape(link)}</code>")
                rows = [[{'text':'📋 Копировать ссылку','copy':link}],[{'text':'🌐 Открыть файл','url':link}],[{'text':'📌 Код баннера','copy':'# meta banner: '+link}],[{'text':'❌ Закрыть','callback':self._close}]]
                if not mime.startswith('image/'):
                    rows.pop(2)
                await call.edit(text,reply_markup=rows)
            except Exception as exc:
                reason = str(exc) if isinstance(exc,ValueError) else type(exc).__name__
                self._pending[token] = (time.monotonic()+900, reply, mime, size)
                await call.edit(self._title(f'{self.WARN} <b>Ошибка загрузки</b>\n<code>{escape(reason[:200])}</code>'), reply_markup=[
                    [{'text':'🔄 Повторить','callback':self._upload,'args':(token,)}],
                    [{'text':'❌ Закрыть','callback':self._close,'args':(token,)}],
                ])

    @loader.command()
    async def uploadhelp(self,message):
        """Инструкция VetkaUpload."""
        await utils.answer(message,self._title('<b>Краткая инструкция</b>\n\n<b>Первичная настройка</b>\n1. Открой <a href="https://api.imgbb.com/">api.imgbb.com</a>.\n2. Войди или зарегистрируйся в ImgBB.\n3. Нажми <b>Get API key</b> и скопируй ключ.\n4. Открой <code>.cfg VetkaUpload</code> и вставь ключ в <code>imgbb_api_key</code>.\n\n<code>.upload</code> — ответом на фото или GIF.\n<code>.cfg VetkaUpload</code> — ключ и лимит.\n\n<i>ImgBB не поддерживает видео. Файл доступен любому, у кого есть ссылка. Не публикуй свой API-ключ.</i>'))
