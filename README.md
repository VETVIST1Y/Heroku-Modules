![Vetka by VETVIST1Y](docs/vetka.jpg)

# Vetka · Модули для Heroku Userbot

[Каталог](#catalog) · [Установка](#install) · [История обновлений](CHANGELOG.md) · [Telegram](https://t.me/HerokuModulesRU) · [English](README.en.md)

[![Проверка Python и ссылок](https://github.com/VETVIST1Y/Heroku-Modules/actions/workflows/vetka.yml/badge.svg)](https://github.com/VETVIST1Y/Heroku-Modules/actions/workflows/vetka.yml)

<a id="catalog"></a>

## С чего начать

| Задача | Установи | Открой |
| --- | --- | --- |
| Узнавать об упоминаниях и изменениях в чатах, настроить автоответы | [**VetkaNotify**](VetkaNotifyMod.py) · 1.0.0 | `.vnotify` |
| Найти сообщение по дате или сохранить переписку вместе с медиа | [**VetkaArchivePlus**](VetkaArchivePlusMod.py) · 1.0.0 | `.vap` |
| Посмотреть установленные модули и проверить их код | [**VetkaManager**](VetkaManagerMod.py) · 1.0.1 | `.vmanager` |

### Как выглядит архив

<p align="center"><img src="docs/archive-960.png" width="69%" alt="VetkaArchive · Desktop"> <img src="docs/archive-432.png" width="27%" alt="VetkaArchive · Mobile"></p>

**Попробуй без установки** · [Скачай демоархив](https://raw.githubusercontent.com/VETVIST1Y/Heroku-Modules/main/docs/archive-demo.zip), распакуй его и открой `index.html`. Внутри 12 тестовых сообщений с фото, голосовым и видео. Найди слово «полосы» или открой `read.html` для просмотра без скриптов.

<a id="install"></a>

## Установка

Открой исходник по ссылке в таблице и проверь код. Модуль запускается с доступом к юзерботу. Скопируй одну из команд ниже и отправь её в «Избранное». Префикс в примерах — точка.

> **Если уже пользуешься отдельными модулями**, дождись окончания задач, сделай резервную копию и выгрузи только те модули, которые заменяет выбранный комплект. Команда — `.unloadmod ИмяМодуля`. Иначе команды будут совпадать.

### VetkaNotify

Заменяет VetkaWatch и VetkaMention. `.vnotify` показывает, включены ли мониторинг и упоминания.

```
.dlmod https://raw.githubusercontent.com/VETVIST1Y/Heroku-Modules/main/VetkaNotifyMod.py
```

### VetkaArchivePlus

Заменяет VetkaArchive, VetkaExport и VetkaTimeSearch. `.varchive --last 100` откроет меню архива последних 100 сообщений. Перед отправкой ZIP в Избранное модуль покажет оценку размера.

```
.dlmod https://raw.githubusercontent.com/VETVIST1Y/Heroku-Modules/main/VetkaArchivePlusMod.py
```

### VetkaManager

Заменяет VetkaModules и VetkaCheck. `.vmods` открывает каталог. `.vcheck VetkaNotify` покажет участки кода для ручной проверки. Статический анализ не гарантирует безопасность.

```
.dlmod https://raw.githubusercontent.com/VETVIST1Y/Heroku-Modules/main/VetkaManagerMod.py
```

<details>
<summary>Перенос настроек и возврат к отдельным модулям</summary>

При первом запуске комплект копирует доступные настройки из базы Heroku. Проверь их в `.cfg`. VetkaNotify сохраняет пути к журналу Watch и медиа Mention. При возврате к отдельным модулям изменения автоматически обратно не переносятся.

</details>

## Отдельные модули

Нажми на название, чтобы открыть исходный код. В примерах используется префикс `.`.

| Модуль | Что умеет | Первая команда |
| --- | --- | --- |
| [**VetkaWatch**](VetkaWatchMod.py) | Сообщает об исчезновении диалогов и изменении прав через бота Heroku | `.vwatch` |
| [**VetkaCircle**](VetkaCircleMod.py) | Превращает видео в обычный или одноразовый кружок | `.circlehelp` |
| [**VetkaArchive**](VetkaArchiveMod.py) | Создаёт архив переписки за выбранный период | `.vahelp` |
| [**VetkaExport**](VetkaExportMod.py) | Сохраняет личную переписку в TXT без вложений. Запуск только из Избранного | `.vexporthelp` |
| [**VetkaTimeSearch**](VetkaTimeSearchMod.py) | Ищет сообщения по времени, автору, ссылке или тексту. Для другого чата запускай из Избранного | `.vtimehelp` |
| [**VetkaEmoji**](VetkaEmojiMod.py) | Сохраняет кастомные эмодзи и ищет их в коллекции | `.vemojihelp` |
| [**VetkaMention**](VetkaMentionMod.py) | Уведомления, автоответы, реакции и меню `.vm` в Избранном | `.vmhelp` |
| [**VetkaModules**](VetkaModulesMod.py) | Показывает установленные модули и позволяет управлять ими | `.vmods` |
| [**VetkaCheck**](VetkaCheckMod.py) | Анализирует файл, HTTPS-ссылку или установленный модуль | `.vcheck` |
| [**VetkaUpload**](VetkaUploadMod.py) | Загружает фото на ImgBB и возвращает прямую ссылку | `.upload` |
| [**VetkaIP**](VetkaIPMod.py) | Сравнивает геолокацию IPv4 и IPv6, открывает метки в Google Maps и Apple Maps | `.vip` |

### VetkaIP 1.0.0

Укажи один публичный IP или пару IPv4 и IPv6 через пробел. Например, `.vip 8.8.8.8 2001:4860:4860::8888`. Для своих адресов используй Избранное. По умолчанию IP получают IPWho.is и DB-IP. Источники можно изменить в `.cfg`. Карты получают координаты при открытии ссылки. Метки показывают примерное расположение сети. Справка — `.viphelp`.

```
.dlmod https://raw.githubusercontent.com/VETVIST1Y/Heroku-Modules/main/VetkaIPMod.py
```

### Установка из файла на примере VetkaCircle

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

### Уведомления VetkaWatch и VetkaNotify

Добавь инлайн-бота Heroku в закрытую группу. Все её участники увидят имена и ID из уведомлений. В этой группе отправь `.vwset`, затем `.vwtest` и `.vwon`. Первая сверка запоминает диалоги без рассылки. Исчезновение из списка подтверждается двумя полными сверками и само по себе не доказывает исключение.

В `.cfg` → **VetkaWatch** или **VetkaNotify** параметры `watch_*` управляют наблюдением, а `notify_*` — отправкой уведомлений. Например, отключи `notify_channels`, чтобы события каналов оставались только в журнале. Модуль хранит метаданные в SQLite без текста переписок. Команды `.vwlogs` и `.vwstats` отправляют результаты в Избранное. Остановка — `.vwoff`.

<details>
<summary>Другие модули коллекции</summary>

- [VWeather](VWeather.py) — погода на сегодня, например `.vweather Tampa`.
- [V](V.py) и [VMod](VMod.py) — информация о пользователе и мут. Выбери один из двух файлов, поскольку команды совпадают.
- [VETVISTIY](VETVISTIY.py) — ID чатов и пользователей, анимации и другие команды. Справка открывается через `.vhelp`.

</details>

---

Связаться со мной в Telegram — [@dima_vetvistiy](https://t.me/dima_vetvistiy).
