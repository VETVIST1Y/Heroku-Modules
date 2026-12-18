# meta developer: @dima_vetvistiy
# meta banner: https://i.ibb.co/LzxQnw6b/50-F38-A00-583-B-4907-A5-E6-8-E320-E71-C9-C9.png
# scope: heroku_only

"""VetkaCircle • Обычные и одноразовые кружки для Heroku."""
__version__ = (1, 0, 0)

import re
import asyncio
import json
import os
import secrets
import shutil
import tempfile

try:
    from herokutl import functions, types
except ImportError:
    from telethon import functions, types
from .. import loader, utils


@loader.tds
class VetkaCircleMod(loader.Module):
    """Обычные кружки в чате или ЛС и одноразовые в ЛС."""

    strings = {"name": "VetkaCircle"}

    async def _run(self, *args):
        process = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=180
            )
        except (asyncio.TimeoutError, asyncio.CancelledError):
            if process.returncode is None:
                process.kill()
                await process.wait()
            raise
        if process.returncode:
            raise RuntimeError(
                stderr.decode(errors="replace").strip()[-500:]
                or "Ошибка обработки видео"
            )
        return stdout

    _busy = False

    async def _status(self, message, text, icon="5465665476971471368", emoji="❌"):
        return await utils.answer(
            message,
            f'<tg-emoji emoji-id="{icon}">{emoji}</tg-emoji> <b>VetkaCircle</b>\n{text}',
        )

    @loader.command()
    @loader.owner
    async def circlehelp(self, message):
        """Инструкция и проверка зависимостей."""
        deps = ", ".join(x for x in ("ffmpeg", "ffprobe") if not shutil.which(x))
        await self._status(
            message,
            "Ответь на видео одной из команд:\n<code>.circle</code> — обычный кружок сюда.\n<code>.circle @username</code> — обычный кружок в ЛС.\n<code>.circleonce @username</code> — на один просмотр в ЛС.\n"
            "Центр кадра обрезается до квадрата. "
            "Берутся первые 59,9 с. Лимит исходника — 100 МиБ.\n"
            + ("Не найдено: " + deps if deps else "FFmpeg и FFprobe найдены."),
            "5226512880362332956", "📖",
        )

    @loader.command()
    @loader.owner
    async def circleonce(self, message):
        """@username — ответом на видео отправить кружок на один просмотр в ЛС."""
        await self._process(message, once=True)

    @loader.command()
    @loader.owner
    async def circle(self, message):
        """[@username] — ответом на видео отправить обычный кружок в ЛС или без аргументов в текущий чат."""
        await self._process(message, once=False)

    async def _process(self, message, *, once):
        if self._busy:
            return await self._status(message, "Уже обрабатываю видео. Дождись завершения.")
        self._busy = True
        try:
            await self._convert(message, once)
        finally:
            self._busy = False

    async def _convert(self, message, once):

        reply = await message.get_reply_message()
        doc = getattr(reply, "document", None)
        if not doc or not (
            (getattr(doc, "mime_type", "") or "").startswith("video/")
            or any(isinstance(a, types.DocumentAttributeVideo) for a in doc.attributes)
        ):
            return await self._status(message, "Ответь командой на обычное видео.")

        if getattr(getattr(reply, "media", None), "ttl_seconds", None) or getattr(reply, "noforwards", False):
            return await self._status(message, "Используй обычное видео без ограничений.")

        if getattr(doc, "size", 0) > 100 * 1024 * 1024:
            return await self._status(message, "Выбери видео до 100 МиБ.")

        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            return await self._status(message, "На хосте нужны ffmpeg и ffprobe.")

        target = utils.get_args_raw(message).strip()
        if once and not target:
            return await self._status(message, "Используй .circleonce @username")
        if target and not re.fullmatch(r"@?[A-Za-z][A-Za-z0-9_]{2,31}", target):
            return await self._status(message, "Укажи один юзернейм в формате @username.")
        client = message.client

        try:
            if target:
                peer = await client.get_input_entity("@" + target.lstrip("@"))

                me = await client.get_me()
                if not isinstance(peer, types.InputPeerUser) or peer.user_id == me.id:
                    return await self._status(
                        message, "Укажи личный аккаунт другого пользователя."
                    )
                recipient = await client.get_entity(peer)
                if getattr(recipient, "bot", False) or getattr(recipient, "deleted", False):
                    return await self._status(message, "Выбери личный аккаунт, не бота.")

            else:
                peer = await message.get_input_chat()

            if shutil.disk_usage(".").free < (doc.size or 0) + 64 * 1024**2:
                return await self._status(message, "Недостаточно места на диске.")
            await self._status(message, "Готовлю кружок…", "5451732530048802485", "⏳")
            with tempfile.TemporaryDirectory(prefix=".vetkacircle_", dir=".") as tmp:
                source = os.path.join(tmp, "input.mp4")
                output = os.path.join(tmp, "circle.mp4")
                # Telegram's downloader may change the requested filename.
                downloaded = await client.download_media(reply, file=source)
                if isinstance(downloaded, (str, os.PathLike)):
                    source = os.fspath(downloaded)
                if not os.path.isfile(source) or os.path.getsize(source) == 0:
                    raise RuntimeError("Видео не удалось скачать.")
                await self._run(
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-nostdin", "-protocol_whitelist", "file", "-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,flv,mpeg,mpegts", "-threads", "1", "-filter_threads", "1", "-i", source, "-t", "59.9",
                    "-map", "0:v:0", "-map", "0:a:0?",
                    "-vf", "crop=min(iw\\,ih):min(iw\\,ih),scale=384:384,setsar=1",
                    "-r", "30", "-c:v", "libx264", "-preset", "fast",
                    "-map_metadata", "-1", "-maxrate", "2M", "-bufsize", "4M", "-crf", "23", "-pix_fmt", "yuv420p", "-threads", "1",
                    "-c:a", "aac", "-b:a", "96k",
                    "-movflags", "+faststart", output,
                )
                probe = json.loads(await self._run(
                    "ffprobe", "-v", "error", "-show_entries",
                    "format=duration:stream=codec_type", "-of", "json", output,
                ))
                duration = float(probe["format"]["duration"])
                has_audio = any(
                    stream.get("codec_type") == "audio"
                    for stream in probe.get("streams", [])
                )
                if not 0 < duration <= 60 or not any(
                    stream.get("codec_type") == "video" for stream in probe["streams"]
                ):
                    raise RuntimeError("Некорректная длительность или нет видеодорожки.")
                uploaded = await client.upload_file(output)
                media = types.InputMediaUploadedDocument(
                    file=uploaded,
                    mime_type="video/mp4",
                    attributes=[
                        types.DocumentAttributeVideo(
                            duration=int(max(1, min(60, round(duration)))),
                            w=384,
                            h=384,
                            round_message=True,
                            supports_streaming=True,
                        ),
                    ],
                    nosound_video=not has_audio,
                    ttl_seconds=0x7FFFFFFF if once else None,
                )
                await client(functions.messages.SendMediaRequest(
                    peer=peer,
                    reply_to=None if target else types.InputReplyToMessage(reply_to_msg_id=reply.id),
                    media=media,
                    message="",
                    random_id=secrets.randbits(63),
                ))
        except asyncio.TimeoutError:
            return await self._status(message, "Время ожидания истекло. Проверь диалог перед повтором.")
        except (ValueError, TypeError, RuntimeError, OSError) as exc:
            return await self._status(
                message, f"Проверь юзернейм, формат видео и место на диске. Код: <code>{type(exc).__name__}</code>."
            )
        except Exception as exc:
            name = type(exc).__name__
            hint = {
                "UserPrivacyRestrictedError": "Получатель ограничил сообщения.",
                "VoiceMessagesForbiddenError": "Получатель запретил голосовые и кружки.",
                "FloodWaitError": "Telegram просит подождать. Повтори позже.",
                "TtlMediaInvalidError": "Telegram отклонил одноразовое видео.",
            }.get(name, "Не удалось подтвердить отправку. Проверь диалог перед повтором.")
            return await self._status(message, f"{hint} <code>{name}</code>")

        await self._status(message, "Кружок на один просмотр отправлен." if once else "Обычный кружок отправлен.", "5427009714745517609", "✅")
