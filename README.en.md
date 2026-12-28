![Vetka by VETVIST1Y](docs/vetka.jpg)

# Vetka · Telegram modules for Heroku Userbot

[Русский](README.md) · [Telegram](https://t.me/HerokuModulesRU) · [Changes in Russian](CHANGELOG.md)

## Choose a bundle

Review the source first. Modules run with access to your userbot. Back up your settings, finish active jobs and unload overlapping modules with `.unloadmod ModuleName`. Send one installation command to Saved Messages. Check the imported settings in `.cfg`. Changes made in a bundle won't sync back to standalone modules.

### [VetkaNotify](VetkaNotifyMod.py)

Replaces Watch and Mention. Open `.vnotify` to check monitoring, mentions and auto-replies.

```
.dlmod https://raw.githubusercontent.com/VETVIST1Y/Heroku-Modules/main/VetkaNotifyMod.py
```

### [VetkaArchivePlus](VetkaArchivePlusMod.py)

Replaces Archive, Export and TimeSearch. Open `.vap` or try `.varchive --last 100` in a chat to estimate the archive size before export.

```
.dlmod https://raw.githubusercontent.com/VETVIST1Y/Heroku-Modules/main/VetkaArchivePlusMod.py
```

### [VetkaManager](VetkaManagerMod.py)

Replaces Modules and Check. Open `.vmods` to browse modules. `.vcheck VetkaNotify` flags code for manual review. A clean scan does not guarantee safety.

```
.dlmod https://raw.githubusercontent.com/VETVIST1Y/Heroku-Modules/main/VetkaManagerMod.py
```

## Archive preview

<p align="center"><img src="docs/archive-960.png" width="69%" alt="VetkaArchive · Desktop"> <img src="docs/archive-432.png" width="27%" alt="VetkaArchive · Mobile"></p>

[Download the sample ZIP](https://raw.githubusercontent.com/VETVIST1Y/Heroku-Modules/main/docs/archive-demo.zip), extract it and open `index.html` to explore 12 fictional messages with media. Try searching for `полосы`. Use `read.html` for a script-free view.

## Standalone modules

Download the raw Python file, send it as a document to Saved Messages and reply with `.lm`.

| Module | Purpose | Start |
| --- | --- | --- |
| [**VetkaWatch**](VetkaWatchMod.py) | Dialog and permission changes | `.vwatch` |
| [**VetkaCircle**](VetkaCircleMod.py) | Round video messages | `.circlehelp` |
| [**VetkaArchive**](VetkaArchiveMod.py) | Chat archives by date | `.vahelp` |
| [**VetkaExport**](VetkaExportMod.py) | Private chats as text from Saved Messages | `.vexporthelp` |
| [**VetkaTimeSearch**](VetkaTimeSearchMod.py) | Search by time, sender or text | `.vtimehelp` |
| [**VetkaEmoji**](VetkaEmojiMod.py) | Custom emoji collection | `.vemojihelp` |
| [**VetkaMention**](VetkaMentionMod.py) | Mentions, replies and reactions | `.vmhelp` |
| [**VetkaModules**](VetkaModulesMod.py) | Manage installed modules | `.vmods` |
| [**VetkaCheck**](VetkaCheckMod.py) | Review files, URLs or installed modules | `.vcheck` |
| [**VetkaUpload**](VetkaUploadMod.py) | Share images via ImgBB | `.upload` |
| [**VetkaIP**](VetkaIPMod.py) | Compare IPv4 and IPv6 locations in Google Maps and Apple Maps | `.vip` |

### VetkaIP 1.0.0

Enter one public IP or a pair, e.g. `.vip 8.8.8.8 2001:4860:4860::8888`. Use Saved Messages for personal IPs. IPWho.is and DB-IP receive addresses by default. Configure providers in `.cfg`. Map links share coordinates when opened. Locations are approximate network estimates. See `.viphelp`.

```
.dlmod https://raw.githubusercontent.com/VETVIST1Y/Heroku-Modules/main/VetkaIPMod.py
```

**Circle** requires FFmpeg and FFprobe. Reply to a video up to 100 MiB with `.circle`, `.circle @username` or `.circleonce @username`. It center-crops the first 59.9 seconds.

**Upload** requires your ImgBB key. Anyone with the resulting link can view the image.

**Watch and Notify** send names and IDs to everyone in the notification group. Add the Heroku inline bot to a private group and run `.vwset`, `.vwtest`, then `.vwon`. The first scan establishes a baseline. A missing dialog after two full scans does not prove a ban. Watch stores metadata in SQLite. Use `watch_*` for monitoring and `notify_*` for delivery in `.cfg`. Stop with `.vwoff`.

Also available · [VWeather](VWeather.py) for forecasts, [VETVISTIY](VETVISTIY.py) for chat utilities, and either [V](V.py) or [VMod](VMod.py) for user info and muting. Their commands overlap.
