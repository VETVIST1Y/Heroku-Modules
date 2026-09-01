# meta developer: @id7754033211
# scope: hikka_only
# requires: aiohttp

import asyncio
import html
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

import aiohttp
from telethon.tl.types import Message

from .. import loader, utils


@loader.tds
class VWeatherMod(loader.Module):
    """Погода на сегодня через Open-Meteo."""

    strings = {
        "name": "VWeather",
        "no_city": (
            "<tg-emoji emoji-id=\"5465665476971471368\">❌</tg-emoji> <b>Укажи название города.</b>\n\n"
            "Пример: <code>.vweather Tampa</code>\n"
            "Для уточнения: <code>.vweather Springfield, Illinois</code>"
        ),
        "searching": "<tg-emoji emoji-id=\"5188311512791393083\">🔎</tg-emoji> <b>Ищу город и загружаю погоду…</b>",
        "not_found": (
            "<tg-emoji emoji-id=\"5465665476971471368\">❌</tg-emoji> <b>Город не найден.</b>\n\n"
            "Попробуй указать название точнее:\n"
            "<code>.vweather город, регион</code>"
        ),
        "api_error": "<tg-emoji emoji-id=\"5465665476971471368\">❌</tg-emoji> <b>Не удалось получить погоду.</b> Попробуй немного позже.",
        "bad_unit": "<tg-emoji emoji-id=\"5465665476971471368\">❌</tg-emoji> В конфиге <code>units</code> укажи <code>celsius</code> или <code>fahrenheit</code>.",
    }

    strings_ru = strings

    def __init__(self):
        self.config = loader.ModuleConfig(
            loader.ConfigValue(
                "default_city",
                "",
                lambda: "Город по умолчанию для команды без аргументов",
                validator=loader.validators.String(),
            ),
            loader.ConfigValue(
                "units",
                "celsius",
                lambda: "Единицы температуры: celsius или fahrenheit",
                validator=loader.validators.Choice(["celsius", "fahrenheit"]),
            ),
            loader.ConfigValue(
                "delete_after",
                60,
                lambda: "Через сколько секунд удалить ответ; 0 — не удалять",
                validator=loader.validators.Integer(minimum=0, maximum=3600),
            ),
        )

    async def client_ready(self, client, db):
        self._client = client
        self._session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=15),
            headers={"User-Agent": "Hikka-VWeather/1.0"},
        )

    async def on_unload(self):
        session = getattr(self, "_session", None)
        if session and not session.closed:
            await session.close()

    @staticmethod
    def _normalize(value: str) -> str:
        value = unicodedata.normalize("NFKD", value or "")
        value = "".join(ch for ch in value if not unicodedata.combining(ch))
        return re.sub(r"\s+", " ", value).strip().casefold()

    @staticmethod
    def _weather_text(code: int, is_day: bool = True) -> Tuple[str, str]:
        weather = {
            0: ("<tg-emoji emoji-id=\"5469947168523558652\">☀️</tg-emoji>" if is_day else "<tg-emoji emoji-id=\"5208554136039073738\">🌙</tg-emoji>", "Ясно"),
            1: ("<tg-emoji emoji-id=\"5283075860188898177\">🌤</tg-emoji>", "Преимущественно ясно"),
            2: ("<tg-emoji emoji-id=\"5283197442123114023\">⛅️</tg-emoji>", "Переменная облачность"),
            3: ("<tg-emoji emoji-id=\"5274002879215067737\">☁️</tg-emoji>", "Пасмурно"),
            45: ("<tg-emoji emoji-id=\"5219935417121394505\">🌫</tg-emoji>", "Туман"),
            48: ("<tg-emoji emoji-id=\"5219935417121394505\">🌫</tg-emoji>", "Изморозь и туман"),
            51: ("<tg-emoji emoji-id=\"5283097055852503586\">🌦</tg-emoji>", "Слабая морось"),
            53: ("<tg-emoji emoji-id=\"5283097055852503586\">🌦</tg-emoji>", "Морось"),
            55: ("<tg-emoji emoji-id=\"5283243028905994049\">🌧</tg-emoji>", "Сильная морось"),
            56: ("<tg-emoji emoji-id=\"5283243028905994049\">🌧</tg-emoji>", "Слабая ледяная морось"),
            57: ("<tg-emoji emoji-id=\"5283243028905994049\">🌧</tg-emoji>", "Сильная ледяная морось"),
            61: ("<tg-emoji emoji-id=\"5283097055852503586\">🌦</tg-emoji>", "Слабый дождь"),
            63: ("<tg-emoji emoji-id=\"5283243028905994049\">🌧</tg-emoji>", "Дождь"),
            65: ("<tg-emoji emoji-id=\"5283243028905994049\">🌧</tg-emoji>", "Сильный дождь"),
            66: ("<tg-emoji emoji-id=\"5283243028905994049\">🌧</tg-emoji>", "Слабый ледяной дождь"),
            67: ("<tg-emoji emoji-id=\"5283243028905994049\">🌧</tg-emoji>", "Сильный ледяной дождь"),
            71: ("<tg-emoji emoji-id=\"5283243028905994049\">🌧</tg-emoji>", "Слабый снег"),
            73: ("<tg-emoji emoji-id=\"5283243028905994049\">🌧</tg-emoji>", "Снег"),
            75: ("<tg-emoji emoji-id=\"5431895003821513760\">❄️</tg-emoji>", "Сильный снег"),
            77: ("<tg-emoji emoji-id=\"5431895003821513760\">❄️</tg-emoji>", "Снежные зёрна"),
            80: ("<tg-emoji emoji-id=\"5283097055852503586\">🌦</tg-emoji>", "Слабые ливни"),
            81: ("<tg-emoji emoji-id=\"5283243028905994049\">🌧</tg-emoji>", "Ливни"),
            82: ("<tg-emoji emoji-id=\"5282939632416206153\">⛈</tg-emoji>", "Сильные ливни"),
            85: ("<tg-emoji emoji-id=\"5283243028905994049\">🌧</tg-emoji>", "Слабый снегопад"),
            86: ("<tg-emoji emoji-id=\"5431895003821513760\">❄️</tg-emoji>", "Сильный снегопад"),
            95: ("<tg-emoji emoji-id=\"5282939632416206153\">⛈</tg-emoji>", "Гроза"),
            96: ("<tg-emoji emoji-id=\"5282939632416206153\">⛈</tg-emoji>", "Гроза с небольшим градом"),
            99: ("<tg-emoji emoji-id=\"5282939632416206153\">⛈</tg-emoji>", "Гроза с сильным градом"),
        }
        return weather.get(int(code or -1), ("<tg-emoji emoji-id=\"5470049770997292425\">🌡</tg-emoji>", "Нет описания"))

    @staticmethod
    def _wind_direction(degrees: Optional[float]) -> str:
        if degrees is None:
            return "—"
        directions = ["С", "СВ", "В", "ЮВ", "Ю", "ЮЗ", "З", "СЗ"]
        return directions[round(float(degrees) / 45) % 8]

    @staticmethod
    def _first(data: Dict[str, Any], key: str, default: Any = "—") -> Any:
        value = data.get(key, default)
        if isinstance(value, list):
            return value[0] if value else default
        return value

    @staticmethod
    def _fmt_number(value: Any, digits: int = 0) -> str:
        try:
            number = float(value)
            if digits == 0:
                return str(round(number))
            return f"{number:.{digits}f}"
        except (TypeError, ValueError):
            return "—"

    async def _request_json(self, url: str, params: Dict[str, Any]) -> Dict[str, Any]:
        session = getattr(self, "_session", None)
        if not session or session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=15),
                headers={"User-Agent": "Hikka-VWeather/1.0"},
            )
            session = self._session

        async with session.get(url, params=params) as response:
            response.raise_for_status()
            return await response.json(content_type=None)

    def _score_location(self, location: Dict[str, Any], qualifiers: List[str]) -> float:
        score = 0.0
        population = location.get("population") or 0
        score += min(float(population), 20_000_000) / 1_000_000

        haystack = " ".join(
            str(location.get(key) or "")
            for key in ("name", "admin1", "admin2", "admin3", "country", "country_code")
        )
        normalized = self._normalize(haystack)

        for qualifier in qualifiers:
            q = self._normalize(qualifier)
            if q and q in normalized:
                score += 100.0

        return score

    async def _find_location(self, query: str) -> Optional[Dict[str, Any]]:
        parts = [part.strip() for part in query.split(",") if part.strip()]
        city = parts[0] if parts else query.strip()
        qualifiers = parts[1:]

        data = await self._request_json(
            "https://geocoding-api.open-meteo.com/v1/search",
            {
                "name": city,
                "count": 10,
                "language": "ru",
                "format": "json",
            },
        )

        results = data.get("results") or []
        if not results and city != query.strip():
            data = await self._request_json(
                "https://geocoding-api.open-meteo.com/v1/search",
                {
                    "name": query.strip(),
                    "count": 10,
                    "language": "ru",
                    "format": "json",
                },
            )
            results = data.get("results") or []

        if not results:
            return None

        return max(results, key=lambda item: self._score_location(item, qualifiers))

    async def _get_weather(self, location: Dict[str, Any]) -> Dict[str, Any]:
        unit = str(self.config["units"]).lower()
        if unit not in {"celsius", "fahrenheit"}:
            raise ValueError("bad_unit")

        return await self._request_json(
            "https://api.open-meteo.com/v1/forecast",
            {
                "latitude": location["latitude"],
                "longitude": location["longitude"],
                "current": ",".join(
                    [
                        "temperature_2m",
                        "relative_humidity_2m",
                        "apparent_temperature",
                        "is_day",
                        "precipitation",
                        "weather_code",
                        "cloud_cover",
                        "wind_speed_10m",
                        "wind_direction_10m",
                        "wind_gusts_10m",
                    ]
                ),
                "daily": ",".join(
                    [
                        "weather_code",
                        "temperature_2m_max",
                        "temperature_2m_min",
                        "apparent_temperature_max",
                        "apparent_temperature_min",
                        "sunrise",
                        "sunset",
                        "precipitation_sum",
                        "precipitation_probability_max",
                        "wind_speed_10m_max",
                        "wind_gusts_10m_max",
                        "uv_index_max",
                    ]
                ),
                "temperature_unit": unit,
                "wind_speed_unit": "mph" if unit == "fahrenheit" else "kmh",
                "precipitation_unit": "inch" if unit == "fahrenheit" else "mm",
                "timezone": "auto",
                "forecast_days": 1,
            },
        )

    def _location_title(self, location: Dict[str, Any]) -> str:
        pieces = [location.get("name"), location.get("admin1"), location.get("country")]
        unique = []
        for piece in pieces:
            if piece and piece not in unique:
                unique.append(str(piece))
        return ", ".join(unique)

    def _render(self, location: Dict[str, Any], weather: Dict[str, Any]) -> str:
        current = weather.get("current") or {}
        daily = weather.get("daily") or {}
        current_units = weather.get("current_units") or {}
        daily_units = weather.get("daily_units") or {}

        icon, condition = self._weather_text(
            int(current.get("weather_code") or self._first(daily, "weather_code", -1)),
            bool(current.get("is_day", 1)),
        )

        temp_unit = current_units.get("temperature_2m", "°C")
        wind_unit = current_units.get("wind_speed_10m", "км/ч")
        precipitation_unit = daily_units.get("precipitation_sum", "мм")

        title = html.escape(self._location_title(location))
        timezone = html.escape(str(weather.get("timezone_abbreviation") or weather.get("timezone") or ""))
        date = html.escape(str(self._first(daily, "time", "")))

        temperature = self._fmt_number(current.get("temperature_2m"))
        apparent = self._fmt_number(current.get("apparent_temperature"))
        maximum = self._fmt_number(self._first(daily, "temperature_2m_max"))
        minimum = self._fmt_number(self._first(daily, "temperature_2m_min"))
        rain_probability = self._fmt_number(self._first(daily, "precipitation_probability_max"))
        precipitation = self._fmt_number(self._first(daily, "precipitation_sum"), 1)
        humidity = self._fmt_number(current.get("relative_humidity_2m"))
        cloud_cover = self._fmt_number(current.get("cloud_cover"))
        wind = self._fmt_number(current.get("wind_speed_10m"))
        gusts = self._fmt_number(self._first(daily, "wind_gusts_10m_max"))
        wind_direction = self._wind_direction(current.get("wind_direction_10m"))
        uv = self._fmt_number(self._first(daily, "uv_index_max"), 1)

        sunrise = str(self._first(daily, "sunrise", "—"))
        sunset = str(self._first(daily, "sunset", "—"))
        sunrise = sunrise.split("T")[-1] if "T" in sunrise else sunrise
        sunset = sunset.split("T")[-1] if "T" in sunset else sunset

        return (
            f"{icon} <b>Погода сегодня — {title}</b>\n"
            f"<code>{date}</code>{f' · {timezone}' if timezone else ''}\n\n"
            f"<tg-emoji emoji-id=\"5470049770997292425\">🌡</tg-emoji> <b>Сейчас:</b> {temperature}{temp_unit}\n"
            f"<tg-emoji emoji-id=\"5373262021556967911\">🤒</tg-emoji> <b>Ощущается:</b> {apparent}{temp_unit}\n"
            f"<tg-emoji emoji-id=\"5373001317042101552\">📈</tg-emoji> <b>Максимум:</b> {maximum}{temp_unit}\n"
            f"<tg-emoji emoji-id=\"5361748661640372834\">📉</tg-emoji> <b>Минимум:</b> {minimum}{temp_unit}\n\n"
            f"{icon} <b>Состояние:</b> {condition}\n"
            f"<tg-emoji emoji-id=\"5283243028905994049\">🌧</tg-emoji> <b>Вероятность осадков:</b> {rain_probability}%\n"
            f"<tg-emoji emoji-id=\"5393512611968995988\">💧</tg-emoji> <b>Осадки за день:</b> {precipitation} {precipitation_unit}\n"
            f"<tg-emoji emoji-id=\"5460846081283740006\">💦</tg-emoji> <b>Влажность:</b> {humidity}%\n"
            f"<tg-emoji emoji-id=\"5274002879215067737\">☁️</tg-emoji> <b>Облачность:</b> {cloud_cover}%\n"
            f"<tg-emoji emoji-id=\"5217572051237228647\">💨</tg-emoji> <b>Ветер:</b> {wind} {wind_unit}, {wind_direction}\n"
            f"<tg-emoji emoji-id=\"5219804923130038865\">🏃</tg-emoji> <b>Порывы до:</b> {gusts} {wind_unit}\n"
            f"<tg-emoji emoji-id=\"5469947168523558652\">☀️</tg-emoji> <b>UV-индекс:</b> {uv}\n\n"
            f"🌅 <b>Восход:</b> {html.escape(sunrise)}\n"
            f"🌇 <b>Закат:</b> {html.escape(sunset)}\n\n"
            f"<i>Данные: Open-Meteo</i>"
        )

    async def _delete_later(self, message: Message):
        delay = int(self.config["delete_after"])
        if delay <= 0:
            return

        await asyncio.sleep(delay)
        try:
            await message.delete()
        except Exception:
            pass

    @loader.command(ru_doc="<город> — показать погоду на сегодня")
    async def vweather(self, message: Message):
        """<город> — показать погоду на сегодня"""
        query = utils.get_args_raw(message).strip() or str(self.config["default_city"]).strip()

        if not query:
            await utils.answer(message, self.strings["no_city"])
            return

        status = await utils.answer(message, self.strings["searching"])

        try:
            location = await self._find_location(query)
            if not location:
                result = await utils.answer(status, self.strings["not_found"])
                asyncio.ensure_future(self._delete_later(result))
                return

            weather = await self._get_weather(location)
            text = self._render(location, weather)
            result = await utils.answer(status, text)
            asyncio.ensure_future(self._delete_later(result))

        except ValueError as error:
            key = "bad_unit" if str(error) == "bad_unit" else "api_error"
            result = await utils.answer(status, self.strings[key])
            asyncio.ensure_future(self._delete_later(result))

        except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, TypeError):
            result = await utils.answer(status, self.strings["api_error"])
            asyncio.ensure_future(self._delete_later(result))

        except Exception:
            result = await utils.answer(status, self.strings["api_error"])
            asyncio.ensure_future(self._delete_later(result))