<h1 align="center">Vetka · Heroku Modules</h1>

<p align="center"><b>Модули для Heroku Userbot в Telegram</b></p>
<p align="center"><a href="#catalog">Каталог</a>　/　<a href="#install">Установка</a>　/　<a href="https://t.me/HerokuModulesRU">Канал Vetka</a>　/　<a href="https://github.com/VETVIST1Y">VETVIST1Y</a></p>

<a id="catalog"></a>
## Выбери модуль

Нажми на название, чтобы открыть исходный код. В примерах используется префикс `.`.

| Модуль | Что умеет | Первая команда |
| --- | --- | --- |
| [**VetkaCircle**](VetkaCircleMod.py) | Превращает видео в обычный или одноразовый кружок | `.circlehelp` |
| [**VetkaArchive**](VetkaArchiveMod.py) | Создаёт архив переписки за выбранный период | `.vahelp` |
| [**VetkaEmoji**](VetkaEmojiMod.py) | Сохраняет кастомные эмодзи и ищет их в коллекции | `.vemojihelp` |
| [**VetkaMention**](VetkaMentionMod.py) | Настраивает уведомления и автоответы на упоминания | `.vmhelp` |
| [**VetkaModules**](VetkaModulesMod.py) | Показывает установленные модули и позволяет управлять ими | `.vmods` |
| [**VetkaCheck**](VetkaCheckMod.py) | Анализирует файл, HTTPS-ссылку или установленный модуль | `.vcheck` |
| [**VetkaUpload**](VetkaUploadMod.py) | Загружает фото на ImgBB и возвращает прямую ссылку | `.upload` |

<a id="install"></a>
## Установка на примере VetkaCircle

1. Открой [VetkaCircleMod.py](VetkaCircleMod.py), проверь код и скачай файл через **Download raw file**.
2. Отправь файл документом в «Избранное» в Telegram и ответь на него командой `.lm`.
3. После загрузки отправь туда же короткое видео и ответь на него командой `.circle`. Кружок появится в том же чате.

Другие модули устанавливаются так же. Для конвертации видео на сервере нужны FFmpeg и FFprobe.

| Ответь на видео | Куда придёт кружок |
| --- | --- |
| `.circle` | В текущий чат |
| `.circle @username` | В личку получателю |
| `.circleonce @username` | В личку на один просмотр |

VetkaCircle берёт первые 59,9 секунды и обрезает кадр по центру. Максимальный размер исходника — 100 МиБ.

> **Перед загрузкой фото** укажи свой ключ ImgBB в настройках VetkaUpload. Команда `.upload` отправляет изображение на сторонний сервис. Фото смогут открыть люди, у которых есть ссылка.

<details>
<summary>Другие модули коллекции</summary>

- [VWeather](VWeather.py) — погода на сегодня, например `.vweather Tampa`.
- [V](V.py) и [VMod](VMod.py) — информация о пользователе и мут. Выбери один из двух файлов, поскольку команды совпадают.
- [VETVISTIY](VETVISTIY.py) — ID чатов и пользователей, анимации и другие команды. Справка открывается через `.vhelp`.

</details>

---

Связаться со мной в Telegram — [@dima_vetvistiy](https://t.me/dima_vetvistiy).
