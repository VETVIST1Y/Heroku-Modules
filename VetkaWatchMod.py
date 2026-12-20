# meta developer: @dima_vetvistiy
# meta banner: https://i.ibb.co/LzxQnw6b/50-F38-A00-583-B-4907-A5-E6-8-E320-E71-C9-C9.png
# scope: heroku_only

"""VetkaWatch — журнал изменений доступных диалогов Heroku."""
__version__ = (1, 0, 0)

import asyncio
import contextlib
import inspect
import json
import sqlite3
import time
from collections import Counter
from html import escape
from pathlib import Path

from herokutl.tl import types as T
from .. import loader, utils

KINDS = {"private":"Личные сообщения", "groups":"Группы", "channels":"Каналы", "bots":"Боты"}
EVENTS = {
    "kick":"Исключение из группы или канала",
    "access":"Канал исчез из списка, доступ требует проверки",
    "missing":"Диалог исчез из списка",
    "empty":"В личном диалоге больше нет видимой истории",
    "bulk":"Массовое удаление сообщений в ЛС",
    "title":"Изменилось название или имя",
    "username":"Изменился юзернейм",
    "deleted":"Аккаунт помечен удалённым",
    "promoted":"Получены права администратора",
    "demoted":"Утрачены права администратора",
    "rights":"Изменились права администратора",
    "new":"Новая группа или канал в списке",
    "left":"Выход из группы или канала",
    "back":"Диалог снова в списке",
}
EXTRA = {
    "watch_archived":("Проверять архив",True),
    "notify_archived":("Присылать события из архива",True),
    "silent_mode":("Доставка без звука",False),
    "save_logs":("Хранить журнал на диске",True),
    "show_id":("Показывать ID",True),
    "show_username":("Показывать юзернейм",True),
    "premium_emoji":("Фирменные эмоджи",True),
}
ICON = '<tg-emoji emoji-id="5431449001532594346">⚡️</tg-emoji>'
def flag(key, value, doc):
    return loader.ConfigValue(key, value, doc, validator=loader.validators.Boolean())

def num(key, default, doc, low, high):
    return loader.ConfigValue(key, default, doc,
        validator=loader.validators.Integer(minimum=low, maximum=high))

def snapshot(d):
    e = d.entity
    kind = ("bots" if getattr(e,"bot",False) else "private") if d.is_user else (
        "channels" if getattr(e,"broadcast",False) else "groups")
    rights = getattr(e, "admin_rights", None)
    flags = sorted(k for k,v in rights.to_dict().items() if v is True) if rights else []
    msg = d.message
    return dict(id=d.id, kind=kind, title=(d.name or "Без имени")[:110],
        user=getattr(e,"username",None) or "", archived=bool(getattr(d,"archived",False)
        or getattr(d,"folder_id",0)==1), deleted=bool(getattr(e,"deleted",False)),
        admin=bool(rights or getattr(e,"creator",False)), rights=flags,
        last=getattr(msg,"id",0) or 0, empty=not msg or
        isinstance(getattr(msg,"action",None),T.MessageActionHistoryClear), miss=0)

def changes(a,b):
    if a["miss"] >= 2:
        return ["back"]
    if b["deleted"] and not a["deleted"]:
        return ["deleted"]
    out=[]
    if a["admin"] != b["admin"]:
        out.append("promoted" if b["admin"] else "demoted")
    elif a["rights"] != b["rights"]:
        out.append("rights")
    if a["title"] != b["title"]:
        out.append("title")
    if a["user"] != b["user"]:
        out.append("username")
    if b["kind"] in ("private","bots") and b["empty"] and not a["empty"]:
        out.append("empty")
    return out

@loader.tds
class VetkaWatchMod(loader.Module):
    """Следит за доступными диалогами. Настройка через .cfg → VetkaWatch."""
    strings = {"name":"VetkaWatch"}

    def __init__(self):
        self.config = loader.ModuleConfig(
            *[flag(prefix+k, k!="bots", label+v) for prefix,label in
              (("watch_","Отслеживать — "),("notify_","Уведомлять — ")) for k,v in KINDS.items()],
            *[flag("notify_"+k,k not in ("title","username","left"),v+" — уведомлять")
              for k,v in EVENTS.items()],
            *[flag(k,v,d) for k,(d,v) in EXTRA.items()],
            num("check_interval",300,"Интервал полной сверки в секундах",60,86400),
            num("logs_limit",500,"Лимит событий в журнале",10,5000),
            num("bulk_limit",10,"Удалений в одном обновлении ЛС для оповещения",2,100),
            num("auto_delete",0,"Удалять уведомления через N секунд, 0 — оставить",0,172800),
            loader.ConfigValue("ignore_ids",[], "ID исключённых диалогов через запятую",
                validator=loader.validators.Series(validator=loader.validators.Integer())),
        )

    async def client_ready(self):
        self.uid=(await self._client.get_me()).id
        root=Path(utils.get_base_dir()).resolve().parent/"vetka_watch"
        root.mkdir(exist_ok=True,mode=0o700)
        path=root/f"{self.uid}.sqlite3"
        self.db=sqlite3.connect(path,timeout=1)
        path.chmod(0o600)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY, data TEXT);
        CREATE TABLE IF NOT EXISTS journal(ts INTEGER, data TEXT);
        CREATE TABLE IF NOT EXISTS recent(mid INTEGER PRIMARY KEY, peer INTEGER);
        """)
        self.warned=False
        self.error=""
        self.epoch=getattr(self,"epoch",0)+1
        self.last_check=0
        self.delay=0
        self.wake=asyncio.Event()
        self.tasks=set()
        self.queue=asyncio.Queue(maxsize=200)
        self.worker=asyncio.create_task(self._poll())
        self.sender=asyncio.create_task(self._deliver())

    async def on_unload(self):
        jobs=[self.worker,self.sender,*self.tasks]
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs,return_exceptions=True)
        self.db.close()

    def _allowed(self,x):
        c=self.config
        return (x["id"] not in (self.uid,self.get("chat",0)) and
            x["id"] not in c["ignore_ids"] and c["watch_"+x["kind"]] and
            (not x["archived"] or c["watch_archived"]))

    def _notify(self,x,event):
        return (self._allowed(x) and self.config["notify_"+x["kind"]] and
            self.config["notify_"+event] and (not x["archived"] or self.config["notify_archived"]))

    def _state(self):
        return {i:json.loads(s) for i,s in self.db.execute("SELECT id,data FROM state")}

    def _event(self,x,event,n=0):
        if not self.get("enabled",False) or not self._allowed(x):
            return
        item=(int(time.time()),x,event,n)
        if self.config["save_logs"]:
            with self.db:
                self.db.execute("INSERT INTO journal VALUES(?,?)",(item[0],json.dumps(item[1:],ensure_ascii=False)))
                self.db.execute("DELETE FROM journal WHERE rowid NOT IN (SELECT rowid FROM journal ORDER BY rowid DESC LIMIT ?)",(self.config["logs_limit"],))
        if self._notify(x,event):
            try:
                self.queue.put_nowait((self.get("chat"),*item))
            except asyncio.QueueFull:
                self.error="Переполнена очередь уведомлений"

    def _render(self,ts,x,event,n):
        stamp=time.strftime("%d.%m %H:%M UTC",time.gmtime(ts))
        label=escape(x["title"])
        if x["user"] and self.config["show_username"]:
            label+=" @"+escape(x["user"])
        if self.config["show_id"]:
            label+=f' · <code>{x["id"]}</code>'
        count=f" ({n})" if n else ""
        return f"<b>{EVENTS[event]}{count}</b>\n{label}\n<i>{stamp}</i>"

    async def _send(self,dest,body,expire=False):
        bot=self.inline.bot
        raw=getattr(bot,"client",None)
        if not callable(getattr(raw,"send_message",None)):
            raw=bot
        send=raw.send_message
        native="buttons" in inspect.signature(send).parameters
        silent=self.config["silent_mode"]
        kw=dict(silent=silent,link_preview=False) if native else dict(
            disable_notification=silent,disable_web_page_preview=True)
        icon=ICON if self.config["premium_emoji"] else "⚡️"
        text=f"{icon} <b>VetkaWatch</b>\n\n{body}"
        try:
            result=await send(dest,text,parse_mode="html",**kw)
        except Exception as exc:
            if icon!=ICON or not any(k in str(exc).lower() for k in ("emoji","parse entities","unsupported start tag")):
                raise
            result=await send(dest,text.replace(ICON,"⚡️"),parse_mode="html",**kw)
        if expire and self.config["auto_delete"]:
            task=asyncio.create_task(self._erase(result,self.config["auto_delete"]))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def _erase(self,result,seconds):
        await asyncio.sleep(seconds)
        with contextlib.suppress(Exception):
            await result.delete()

    async def _deliver(self):
        while True:
            dest,ts,x,event,n=await self.queue.get()
            if not self.get("enabled") or dest!=self.get("chat") or not self._notify(x,event):
                continue
            try:
                await self._send(dest,self._render(ts,x,event,n),True)
            except Exception as exc:
                self.error="Бот: "+type(exc).__name__+" · проверь .vwtest"
                if not self.warned:
                    self.warned=True
                    with contextlib.suppress(Exception):
                        await self._send(self.uid,"Не удалось доставить событие. Проверь .vwtest и права бота.")
                await asyncio.sleep(max(5,int(getattr(exc,"seconds",0) or getattr(exc,"retry_after",0) or 0)))
            await asyncio.sleep(1.1)

    async def _scan(self):
        epoch=self.epoch
        old=self._state()
        now={}
        present=set()
        async for d in self._client.iter_dialogs(ignore_migrated=True):
            if not self.get("enabled") or epoch!=self.epoch:
                return
            present.add(d.id)
            x=snapshot(d)
            if self._allowed(x):
                now[d.id]=x
        if not self.get("enabled") or epoch!=self.epoch:
            return
        baseline=self.get("baseline","")
        events=[]
        for i,x in now.items():
            if i in old:
                events.extend((x,k) for k in changes(old[i],x))
            elif x["kind"] in ("groups","channels") and x["kind"] in baseline and (
                not x["archived"] or "archive" in baseline):
                events.append((x,"new"))
        for i,x in old.items():
            if i in present or not self._allowed(x):
                continue
            x["miss"]=min(3,x["miss"]+1)
            if x["miss"]==2:
                events.append((x,"access" if x["kind"]=="channels" else "missing"))
            now[i]=x
        with self.db:
            self.db.execute("DELETE FROM state")
            self.db.executemany("INSERT INTO state VALUES(?,?)",
                ((i,json.dumps(x,ensure_ascii=False)) for i,x in now.items()))
            self.db.executemany("INSERT OR REPLACE INTO recent VALUES(?,?)",
                ((x["last"],i) for i,x in now.items() if i>0 and x["last"] and not x["miss"]))
            self.db.execute("DELETE FROM recent WHERE peer NOT IN (SELECT id FROM state)")
            self.db.execute("DELETE FROM recent WHERE mid NOT IN (SELECT mid FROM recent ORDER BY mid DESC LIMIT 10000)")
        self.set("baseline",[k for k in KINDS if self.config["watch_"+k]]+
                 (["archive"] if self.config["watch_archived"] else []))
        self.last_check=int(time.time())
        for x,k in events:
            self._event(x,k)

    async def _poll(self):
        while True:
            self.wake.clear()
            if self.get("enabled") and time.monotonic()>=self.delay:
                try:
                    await self._scan()
                except Exception as exc:
                    self.error="Сверка: "+type(exc).__name__
                    self.delay=time.monotonic()+max(60,int(getattr(exc,"seconds",0) or 0))
            try:
                await asyncio.wait_for(self.wake.wait(),timeout=self.config["check_interval"])
            except asyncio.TimeoutError:
                pass

    def _row(self,i):
        row=self.db.execute("SELECT data FROM state WHERE id=?",(i,)).fetchone()
        return json.loads(row[0]) if row else None

    @loader.raw_handler(T.UpdateNewMessage,T.UpdateDeleteMessages,T.UpdateChannelParticipant,
                        T.UpdateChatParticipantDelete)
    async def _updates(self,u):
        if not self.get("enabled",False):
            return
        if isinstance(u,T.UpdateDeleteMessages):
            if len(u.messages)<self.config["bulk_limit"]:
                return
            hits=Counter()
            with self.db:
                for mid in set(u.messages):
                    row=self.db.execute("SELECT peer FROM recent WHERE mid=?",(mid,)).fetchone()
                    if row:
                        hits[row[0]]+=1
                        self.db.execute("DELETE FROM recent WHERE mid=?",(mid,))
            for i,n in hits.items():
                x=self._row(i)
                if x and n>=self.config["bulk_limit"]:
                    self._event(x,"bulk",n)
            return
        if isinstance(u,T.UpdateNewMessage):
            m=u.message
            action=getattr(m,"action",None)
            peer=getattr(m,"peer_id",None)
            if isinstance(action,T.MessageActionChatDeleteUser) and action.user_id==self.uid:
                if isinstance(peer,T.PeerChat):
                    self._departure(-peer.chat_id,getattr(getattr(m,"from_id",None),"user_id",None))
            elif isinstance(peer,T.PeerUser):
                i=peer.user_id if getattr(m,"out",False) else getattr(getattr(m,"from_id",None),"user_id",None) or peer.user_id
                x=self._row(i)
                if x and self._allowed(x):
                    with self.db:
                        self.db.execute("INSERT OR REPLACE INTO recent VALUES(?,?)",(m.id,i))
            return
        if u.user_id!=self.uid:
            return
        if isinstance(u,T.UpdateChatParticipantDelete):
            self.wake.set()
            return
        participant=u.new_participant
        banned=getattr(getattr(participant,"banned_rights",None),"view_messages",False)
        if banned or isinstance(participant,T.ChannelParticipantLeft) or (
            participant is None and u.prev_participant is not None):
            self._departure(-1000000000000-u.channel_id,u.actor_id)

    def _departure(self,i,actor):
        x=self._row(i)
        if not actor or not x or x["miss"]>=2:
            return
        x["miss"]=2
        with self.db:
            self.db.execute("UPDATE state SET data=? WHERE id=?",(json.dumps(x),i))
        self._event(x,"left" if actor==self.uid else "kick")

    async def _test(self,m,dest,setting=False):
        if not dest:
            await utils.answer(m,"Сначала отправь .vwset в закрытой группе с ботом Heroku.")
            return False
        try:
            await self._send(dest,"Чат уведомлений выбран. Для запуска — <code>.vwon</code>."
                             if setting else "✅ Проверка доставки прошла успешно.")
        except Exception as exc:
            self.error="Бот: "+type(exc).__name__
            await utils.answer(m,"Бот не смог написать. Проверь членство и права отправки. "
                               f"<code>{type(exc).__name__}</code>")
            return False
        self.warned=False
        self.error=""
        return True

    @loader.command()
    @loader.owner
    async def vwset(self,message):
        """Назначить эту группу для уведомлений. Все участники увидят события."""
        if not message.is_group:
            return await utils.answer(message,"Вызови в закрытой группе, куда добавлен инлайн-бот Heroku.")
        if getattr(await message.get_chat(),"username",None):
            return await utils.answer(message,"Для личных уведомлений выбери непубличную группу.")
        if await self._test(message,message.chat_id,True):
            self.set("chat",message.chat_id)
            with contextlib.suppress(Exception):
                await message.delete()

    @loader.command()
    @loader.owner
    async def vwtest(self,message):
        """Тест отправки через штатного бота."""
        if await self._test(message,self.get("chat")):
            await utils.answer(message,"✅ Бот отправил тест в выбранную группу.")

    @loader.command()
    @loader.owner
    async def vwon(self,message):
        """Запустить мониторинг."""
        if not self.get("chat"):
            return await utils.answer(message,"Сначала .vwset в группе с ботом.")
        if not self.get("enabled"):
            self.set("enabled",True)
            self.wake.set()
        await utils.answer(message,"🟢 VetkaWatch включён. Результат сверки — .vwstats")

    @loader.command()
    @loader.owner
    async def vwoff(self,message):
        """Остановить мониторинг. При следующем запуске начать с чистой сверки."""
        self._stop()
        await utils.answer(message,"⚪ VetkaWatch выключен. Журнал сохранён.")

    def _stop(self):
        self.set("enabled",False)
        self.set("baseline",[])
        with self.db:
            self.db.execute("DELETE FROM state")
            self.db.execute("DELETE FROM recent")
        while not self.queue.empty():
            self.queue.get_nowait()
        self.epoch=getattr(self,"epoch",0)+1
        self.last_check=0
        self.wake.set()

    @loader.command()
    @loader.owner
    async def vwignore(self,message):
        """Добавить текущий диалог в исключения или вернуть его."""
        ids=set(self.config["ignore_ids"])
        ids.symmetric_difference_update([message.chat_id])
        self.config["ignore_ids"]=sorted(ids)
        await utils.answer(message,"Диалог исключён." if message.chat_id in ids else "Исключение снято.")

    def _summary(self):
        status="🟢 Включён" if self.get("enabled") else "⚪ Выключен"
        stamp=time.strftime("%d.%m %H:%M UTC",time.gmtime(self.last_check)) if self.last_check else "ещё нет"
        return (f"<b>VetkaWatch · 1.0.0</b>\n{status} · Сверка: {stamp}\n"
                "<code>.vwset</code> — выбрать группу с ботом\n"
                "<code>.vwtest</code> — проверить доставку\n"
                "<code>.vwon</code> / <code>.vwoff</code> — запуск и остановка\n"
                "<code>.vwignore</code> — исключить чат или вернуть\n"
                "<code>.vwstats</code> · <code>.vwlogs</code> — в Избранное\n"
                "<code>.cfg</code> → VetkaWatch — настройки")

    @loader.command()
    @loader.owner
    async def vwatch(self,message):
        """Меню мониторинга."""
        with contextlib.suppress(Exception):
            if await self.inline.form(text=self._summary(),message=message,
                    reply_markup=self._buttons(),force_me=True,manual_security=True,ttl=1800):
                return
        await utils.answer(message,self._summary())

    def _buttons(self):
        def button(label,key):
            return {"text":label,"callback":self._toggle,"args":(key,)}
        items=[button(("🔔 " if self.config["notify_"+k] else "🔕 ")+v,k)
               for k,v in KINDS.items()]
        return [items[:2],items[2:],
                [button("Выключить" if self.get("enabled") else "Включить","power"),
                 button("Закрыть","close")]]

    async def _toggle(self,call,key):
        if getattr(getattr(call,"from_user",None),"id",None)!=self.uid:
            return await call.answer("Только для владельца.",show_alert=True)
        if key=="close":
            return await call.delete()
        if key=="power":
            if not self.get("chat"):
                return await call.answer("Сначала .vwset в группе с ботом.",show_alert=True)
            if self.get("enabled"):
                self._stop()
            else:
                self.set("enabled",True)
                self.wake.set()
        elif key in KINDS:
            opt="notify_"+key
            self.config[opt]=not self.config[opt]
        await call.answer("Настройки обновлены")
        await call.edit(self._summary(),reply_markup=self._buttons())

    @loader.command()
    @loader.owner
    async def vwconfig(self,message):
        """Как настроить уведомления."""
        await utils.answer(message,"<b>.cfg → VetkaWatch</b>\n"
            "watch_ — какие диалоги отслеживать.\nnotify_ — какие уведомления отправлять. "
            "Например, отключи <code>notify_channels</code>, чтобы оставить каналы только в журнале.\n"
            "save_logs — журнал. auto_delete — срок уведомления в секундах. "
            "Для смены группы вызови .vwset в новой группе.")

    @loader.command()
    @loader.owner
    async def vwstats(self,message):
        """Статистика последней сверки в Избранном."""
        counts=Counter(x["kind"] for x in self._state().values() if not x["miss"])
        body=self._summary()+"\n\n"+"\n".join(f"{v} — {counts[k]}" for k,v in KINDS.items())
        body+=f"\nГруппа: {self.get('chat') or 'не выбрана'}\nПоследняя ошибка: {escape(self.error or 'нет')}"
        await self._client.send_message("me",body,parse_mode="html")

    @loader.command()
    @loader.owner
    async def vwlogs(self,message):
        """[страница] — по пять последних событий в Избранное."""
        arg=utils.get_args_raw(message).strip()
        page=int(arg) if arg.isdecimal() and len(arg)<=4 else 1
        rows=self.db.execute("SELECT ts,data FROM journal ORDER BY rowid DESC LIMIT 5 OFFSET ?",
                             (max(0,page-1)*5,)).fetchall()
        body="\n\n".join(self._render(ts,*json.loads(data)) for ts,data in rows)
        await self._client.send_message("me","<b>VetkaWatch · Журнал</b>\n\n"+(body or "Нет записей."),
                                        parse_mode="html",link_preview=False)
