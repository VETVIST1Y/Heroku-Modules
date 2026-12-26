<h1 align="center">Vetka · Heroku Modules</h1>

<p align="center"><b>Модули для Heroku Userbot в Telegram</b></p>
<p align="center"><a href="#catalog">Каталог</a>　/　<a href="#install">Установка</a>　/　<a href="https://t.me/HerokuModulesRU">Канал Vetka</a>　/　<a href="https://github.com/VETVIST1Y">VETVIST1Y</a></p>

<a id="catalog"></a>
## Комплекты

Каждый комплект работает отдельно. Выбирай его или соответствующие отдельные модули — команды совпадают.

| Комплект | Что объединяет | Меню |
| --- | --- | --- |
| [**VetkaArchivePlus 1.0.0**](VetkaArchivePlusMod.py) | VetkaArchive, VetkaExport и VetkaTimeSearch — ZIP, TXT и поиск по истории | `.vap` |
| [**VetkaManager 1.0.0**](VetkaManagerMod.py) | VetkaModules и VetkaCheck — каталог и статический анализ кода | `.vmanager` |
| [**VetkaNotify 1.0.0**](VetkaNotifyMod.py) | VetkaWatch и VetkaMention — события чатов, упоминания и автоответы | `.vnotify` |

Перед переходом дождись окончания активных задач, сохрани резервную копию и выгрузи только модули из выбранной строки через `.unloadmod ИмяМодуля`. При первом запуске комплект копирует доступные настройки из базы Heroku. Проверь их в `.cfg`. Для VetkaNotify сохраняются прежние пути к журналу Watch и медиа Mention. При откате новые настройки автоматически обратно не переносятся.

```
.dlmod https://raw.githubusercontent.com/VETVIST1Y/Heroku-Modules/main/VetkaArchivePlusMod.py
```

```
.dlmod https://raw.githubusercontent.com/VETVIST1Y/Heroku-Modules/main/VetkaManagerMod.py
```

```
.dlmod https://raw.githubusercontent.com/VETVIST1Y/Heroku-Modules/main/VetkaNotifyMod.py
```

## Выбери модуль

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

## Уведомления VetkaWatch

Добавь инлайн-бота Heroku в закрытую группу. Все её участники увидят имена и ID из уведомлений. В этой группе отправь `.vwset`, затем `.vwtest` и `.vwon`. Первая сверка запоминает диалоги без рассылки. Исчезновение из списка подтверждается двумя полными сверками и само по себе не доказывает исключение.

В `.cfg` → **VetkaWatch** параметры `watch_*` управляют наблюдением, а `notify_*` — отправкой уведомлений. Например, отключи `notify_channels`, чтобы события каналов оставались только в журнале. Модуль хранит метаданные в SQLite без текста переписок. Команды `.vwlogs` и `.vwstats` отправляют результаты в Избранное. Остановка — `.vwoff`.

<details>
<summary>Другие модули коллекции</summary>

- [VWeather](VWeather.py) — погода на сегодня, например `.vweather Tampa`.
- [V](V.py) и [VMod](VMod.py) — информация о пользователе и мут. Выбери один из двух файлов, поскольку команды совпадают.
- [VETVISTIY](VETVISTIY.py) — ID чатов и пользователей, анимации и другие команды. Справка открывается через `.vhelp`.

</details>

---

Связаться со мной в Telegram — [@dima_vetvistiy](https://t.me/dima_vetvistiy).
