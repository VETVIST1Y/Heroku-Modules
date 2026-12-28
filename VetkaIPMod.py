# meta developer: @dima_vetvistiy
# meta banner: https://i.ibb.co/LzxQnw6b/50-F38-A00-583-B-4907-A5-E6-8-E320-E71-C9-C9.png
# scope: heroku_only
"""VetkaIP — сравнение публичных GeoIP-баз."""
__version__ = (1, 0, 0)

import asyncio
import base64
import io
import ipaddress
import json
import math
import time
from collections import OrderedDict, Counter
from html import escape

import aiohttp
from .. import loader, utils


def public_ip(raw):
    raw = raw.strip()
    if '%' in raw or len(raw) > 45:
        raise ValueError
    addr = ipaddress.ip_address(raw)
    addr = getattr(addr, 'ipv4_mapped', None) or addr
    if not addr.is_global or addr.is_multicast or addr.is_reserved:
        raise ValueError
    return str(addr)


def clean(value):
    return ' '.join(str(value or '').split())[:70]


def show(value):
    return escape(clean(value) or '—')


def normalize(name, d, ip):
    if not isinstance(d, dict) or d.get('error') or d.get('success') is False:
        raise ValueError
    network = d.get('connection') or {}
    tz = d.get('timezone')
    country = d.get('country_code') or d.get('countryCode') or d.get('country')
    region = d.get('region') or d.get('stateProv')
    city = d.get('city')
    lat, lon = d.get('latitude', d.get('lat')), d.get('longitude', d.get('lon'))
    radius = None
    asn = network.get('asn') or d.get('asn')
    org = network.get('isp') or network.get('org') or d.get('isp') or d.get('org')
    returned = d.get('ip') or d.get('ipAddress') or d.get('query')
    flags = d.get('security') or d.get('privacy') or d
    if name == 'ipapi.is':
        loc = d.get('location') or {}
        country, region, city = loc.get('country_code'), loc.get('state'), loc.get('city')
        lat, lon, tz = loc.get('latitude'), loc.get('longitude'), loc.get('timezone')
        net = d.get('asn') or {}
        asn, org = net.get('asn'), net.get('org') or (d.get('company') or {}).get('name')
        flags = {k:d.get('is_'+k) for k in ('vpn','proxy','mobile')}
        flags['hosting'] = d.get('is_datacenter')
    elif name == 'MaxMind':
        loc = d.get('location', {})
        lat, lon = loc.get('latitude'), loc.get('longitude')
        radius, tz = loc.get('accuracy_radius'), loc.get('time_zone')
        country = d.get('country', {}).get('iso_code')
        city = d.get('city', {}).get('names', {}).get('en')
        region = (d.get('subdivisions') or [{}])[-1].get('names', {}).get('en')
        traits = d.get('traits', {})
        returned = traits.get('ip_address')
        asn, org = traits.get('autonomous_system_number'), traits.get('autonomous_system_organization')
    elif name == 'IPinfo' and d.get('loc'):
        lat, lon = d['loc'].split(',')
    elif name == 'IP-API':
        if d.get('status') != 'success':
            raise ValueError
        region, asn = d.get('regionName'), d.get('as')
    if returned and public_ip(returned) != ip:
        raise ValueError
    if not country and not city:
        raise ValueError
    point = None
    if lat is not None and lon is not None and city:
        lat, lon = float(lat), float(lon)
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            point = (lat, lon)
    if type(radius) is not int or not 0 < radius <= 20040 or not point:
        radius = None
    if isinstance(tz, dict):
        tz = tz.get('id')
    return dict(name=name, cc=clean(country).upper(), region=clean(region),
                city=clean(city), point=point, radius=radius, org=clean(org),
                asn=clean(asn), tz=clean(tz),
                flags={k: flags[k] for k in ('vpn','proxy','hosting','mobile')
                       if type(flags.get(k)) is bool})


def map_links(point, number):
    """Only validated coordinates and a generic marker label leave Telegram."""
    lat, lon = point
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError('Invalid coordinates')
    coords = f'{lat:.6f}%2C{lon:.6f}'
    return [
        {'text': f'#{number} Google Maps',
         'url': 'https://www.google.com/maps/search/?api=1&query=' + coords},
        {'text': f'#{number} Apple Maps',
         'url': f'https://maps.apple.com/?ll={coords}&q=VetkaIP%20{number}'},
    ]


def addresses(raw):
    parts = raw.replace(',', ' ').split()
    if len(parts) not in (1, 2):
        raise ValueError
    ips = sorted(map(public_ip, parts), key=lambda ip: ':' in ip)
    if len(ips) == 2 and (':' in ips[0]) == (':' in ips[1]):
        raise ValueError
    return ips


def km(a, b):
    lat, lon = map(math.radians, a)
    other, east = map(math.radians, b)
    h = math.sin((lat-other)/2)**2 + math.cos(lat)*math.cos(other)*math.sin((lon-east)/2)**2
    return 12742 * math.asin(math.sqrt(min(1, max(0, h))))


def points(data):
    return [(('IPv6' if ':' in ip else 'IPv4'), r)
            for ip, (rows, _, _) in data.items() for r in rows if r['point']]


def pairs(data):
    pts = points(data)
    for i, (_, a) in enumerate(pts):
        for j in range(i+1, len(pts)):
            yield i+1, j+1, km(a['point'], pts[j][1]['point'])


def map_file(data):
    pts = points(data)
    labels = [f"{v} · {r['name']} · {show(r['city'])}" for v, r in pts]
    index = ''.join(f'<li><button onclick="focusPoint({i})">{s}</button>'
                    + (f" · радиус {r['radius']} км" if r['radius'] else '')+'</li>'
                    for i,s in enumerate(labels) for r in [pts[i][1]])
    distances = ''.join(f'<tr><td>{a} ↔ {b}</td><td>{d:.2f} км</td></tr>' for a,b,d in pairs(data))
    payload = json.dumps([[*r['point'],r['radius'],v] for v,r in pts], allow_nan=False)
    page = """<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>VetkaIP · Сравнение</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"
integrity="sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=" crossorigin="">
<style>body{margin:0;background:#151921;color:#eceff5;font:16px system-ui}main,header{max-width:840px;margin:auto;padding:16px}
#map{height:52vh;background:#232832}b{color:#ffbd58}strong{color:#62dcd8}button{color:inherit;background:transparent;border:0;text-align:left;cursor:pointer;padding:7px;font:inherit}
.pin{border:2px solid white;border-radius:50%;color:#102030;text-align:center;font:bold 14px/28px system-ui}
td{padding:6px 20px;border-bottom:1px solid #333b45}table{width:100%}td+td{text-align:right}</style>
<header>🪐 VetkaIP　<b>● IPv4</b>　<strong>● IPv6</strong><br>Оценки сетей. Круг — радиус MaxMind. Номера соответствуют списку.</header>
<div id="map">Для карты нужен браузер с доступом к интернету.</div><main>
<ol>INDEX</ol><h3>Расстояния по прямой</h3><table>DISTANCES</table>
<p>Расстояние между оценками не показывает ошибку геолокации.</p></main>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js" integrity="sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=" crossorigin=""></script>
<script>
const pts=PAYLOAD;
const root=document.getElementById('map');
if (window.L) root.textContent='';
const map=L.map(root), bounds=L.latLngBounds([]), marks=[];
L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',
{attribution:'© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>'}).addTo(map);
pts.forEach(([lat,lon,r,v],i)=>{
 const p=[lat,lon],color=v==='IPv4'?'#ffbd58':'#62dcd8';
 bounds.extend(p);
 if(r)bounds.extend(L.circle(p,{radius:r*1000,color,fillOpacity:.17}).addTo(map).getBounds());
 const icon=L.divIcon({className:'',html:'<div class="pin" style="background:'+color+'">'+(i+1)+'</div>',iconSize:[32,32]});
 const m=L.marker(p,{icon}).addTo(map);
 const el=document.createElement('span');el.textContent=document.querySelectorAll('main button')[i].textContent;
 marks.push(m.bindPopup(el));
});
function focusPoint(i){marks[i].openPopup();map.panTo(marks[i].getLatLng())}
map.fitBounds(bounds,{padding:[25,25],maxZoom:11});
</script></html>"""
    f = io.BytesIO(page.replace('PAYLOAD',payload).replace('DISTANCES',distances or 'Только одна метка').replace('INDEX',index).encode())
    f.name = 'VetkaIP-map.html'
    return f


@loader.tds
class VetkaIPMod(loader.Module):
    """GeoIP по публичному IPv4/IPv6. Справка — .viphelp"""
    strings = {'name': 'VetkaIP'}

    def __init__(self):
        v = loader.validators
        def secret(key, doc):
            return loader.ConfigValue(key, '', doc, validator=v.Hidden(v.String()))
        self.config = loader.ModuleConfig(
            loader.ConfigValue('ipapi_is', False, 'Дополнительно передавать IP в ipapi.is', validator=v.Boolean()),
            loader.ConfigValue('ipapi_co', False, 'Дополнительно передавать IP в ipapi.co', validator=v.Boolean()),
            loader.ConfigValue('ipwho', True, 'Запрашивать ipwho.is', validator=v.Boolean()),
            loader.ConfigValue('dbip', True, 'Запрашивать DB-IP', validator=v.Boolean()),
            secret('mm_account', 'MaxMind GeoLite Web Services — Account ID'),
            secret('mm_key', 'MaxMind GeoLite Web Services — License Key'),
            secret('ipinfo_token', 'IPinfo legacy API token, нужны данные о городе'),
            secret('ipapi_key', 'IP-API Pro — ключ HTTPS'),
            loader.ConfigValue('cache_minutes', 15, 'Кеш в памяти, 0 — выключить',
                               validator=v.Integer(minimum=0, maximum=1440)),
            loader.ConfigValue('timeout', 6, 'Таймаут запроса в секундах',
                               validator=v.Integer(minimum=2, maximum=20)))
        self._cache = OrderedDict()
        self._lock = asyncio.Lock()
        self._next = 0

    async def client_ready(self):
        self._owner_id = (await self._client.get_me()).id

    def _sources(self, ip):
        c = self.config
        if c['mm_account'] and c['mm_key']:
            yield 'MaxMind', 'https://geolite.info/geoip/v2.1/city/'+ip, dict(
                headers={'Authorization':'Basic '+base64.b64encode(
                    f"{c['mm_account']}:{c['mm_key']}".encode()).decode('ascii')})
        if c['ipwho']:
            yield 'IPWho.is', 'https://ipwho.is/'+ip, {}
        if c['dbip']:
            yield 'DB-IP', 'https://api.db-ip.com/v2/free/'+ip, {}
        if c['ipapi_co']:
            yield 'ipapi.co', 'https://ipapi.co/'+ip+'/json/', {}
        if c['ipapi_is']:
            yield 'ipapi.is', 'https://api.ipapi.is/', dict(params={'q':ip})
        if c['ipinfo_token']:
            yield 'IPinfo', 'https://ipinfo.io/'+ip+'/json', dict(
                headers={'Authorization':'Bearer '+c['ipinfo_token']})
        if c['ipapi_key']:
            yield 'IP-API', 'https://pro.ip-api.com/json/'+ip, dict(params={
                'key':c['ipapi_key'], 'fields':'status,query,countryCode,regionName,city,lat,lon,timezone,isp,as,mobile,proxy,hosting'})

    async def _fetch(self, session, ip, name, url, opts):
        try:
            async with session.get(url, allow_redirects=False, **opts) as resp:
                if resp.status != 200:
                    return name, None, 'лимит' if resp.status == 429 else f'HTTP {resp.status}'
                buf = bytearray()
                async for chunk in resp.content.iter_chunked(4096):
                    buf.extend(chunk)
                    if len(buf) > 65536:
                        raise ValueError
                return name, normalize(name, json.loads(buf), ip), ''
        except asyncio.TimeoutError:
            return name, None, 'таймаут'
        except aiohttp.ClientError:
            return name, None, 'сеть'
        except Exception:
            return name, None, 'нет данных'

    async def _lookup(self, ips, force=False):
        async with self._lock:
            data, pending = {}, {}
            now = time.monotonic()
            ttl = self.config['cache_minutes'] * 60
            for key in list(self._cache):
                if now - self._cache[key][0] >= ttl:
                    del self._cache[key]
            for ip in ips:
                sources = list(self._sources(ip))
                key = ip, tuple(item[0] for item in sources)
                if not sources:
                    data[ip] = [], ['Включи источники в .cfg → VetkaIP'], False
                elif not force and key in self._cache:
                    data[ip] = (*self._cache[key][1:], True)
                else:
                    pending[ip] = key, sources
            if pending:
                if now < self._next:
                    for ip in pending:
                        data[ip] = [], ['Повтори через 3 секунды'], False
                else:
                    self._next = now + 3
                    timeout = aiohttp.ClientTimeout(total=self.config['timeout'])
                    async with aiohttp.ClientSession(timeout=timeout) as session:
                        async def query(ip, key, sources):
                            replies = await asyncio.gather(*(self._fetch(session, ip, *s) for s in sources))
                            rows = [r for _,r,_ in replies if r]
                            errors = [f'{name} · {err}' for name,_,err in replies if err]
                            if bool(self.config['mm_account']) != bool(self.config['mm_key']):
                                errors.append('MaxMind · нужны оба параметра')
                            data[ip] = rows, errors, False
                            self._cache.pop(key, None)
                            if rows and ttl:
                                self._cache[key] = time.monotonic(), rows, errors
                                if len(self._cache) > 64:
                                    self._cache.popitem(last=False)
                        await asyncio.gather(*(query(ip,*args) for ip,args in pending.items()))
            return {ip:data[ip] for ip in ips}

    def _render(self, data, mode='home'):
        lines = ['🪐 <b>VetkaIP</b> · сравнение сетей']
        pts = points(data)
        numbers = {(v,r['name']):i for i,(v,r) in enumerate(pts,1)}
        for ip,(rows,errors,cached) in data.items():
            v = 'IPv6' if ':' in ip else 'IPv4'
            if mode != 'home' and mode != v:
                continue
            lines.append(f'\n<b>{v}</b> · <code>{ip}</code>'+(' · кеш' if cached else ''))
            if rows:
                votes = Counter((r['cc'], r['region'].casefold(), r['city'].casefold())
                                for r in rows if r['city'])
                if len(votes)>1:
                    lines.append('⚠️ Базы расходятся по городу или региону')
                elif sum(votes.values())>1:
                    lines.append(f'Совпали город и регион у {sum(votes.values())} баз')
                elif votes:
                    lines.append('Город указан одной базой')
                for r in rows:
                    n = numbers.get((v,r['name']))
                    label = f'#{n}' if n else '—'
                    loc = ' / '.join(show(x[:35]) for x in (r['cc'],r['region'],r['city']) if x)
                    lines.append(f"{label} <b>{r['name']}</b> · {loc}")
                    if mode != 'home':
                        if n:
                            lat,lon = r['point']
                            lines.append(f'<code>{lat:.4f}, {lon:.4f}</code>')
                        lines.append(' · '.join(show(x[:44]) for x in (r['org'],r['asn'],r['tz']) if x))
                        flags = [k+(' ✓' if b else ' ×') for k,b in r['flags'].items()]
                        if flags:
                            lines.append(' · '.join(flags))
                    if r['radius']:
                        lines.append(f"Радиус #{n} · {r['radius']} км")
                if not any(r['radius'] for r in rows):
                    lines.append('Радиус не указан')
                if mode == 'home':
                    info = next((r for r in rows if r['asn'] or r['org']),None)
                    if info:
                        lines.append(' · '.join(show(s) for s in (info['org'],info['asn'],info['tz']) if s))
                kinds = {k for r in rows for k,b in r['flags'].items() if b}
                labels = [title for k,title in [('mobile','мобильная сеть'),('hosting','хостинг'),
                          ('vpn','VPN'),('proxy','прокси')] if k in kinds]
                lines.append('Признаки сети · '+(', '.join(labels) or 'тип не определён'))
            lines.extend(errors)
        if mode == 'home' and len(pts)>1:
            ds = list(pairs(data))
            lines.append('\n<b>Между метками по прямой</b>')
            if len(ds)<=6:
                lines.extend(f'#{a} ↔ #{b} · {d:.2f} км' for a,b,d in ds)
            else:
                lines.append(f'{min(d for a,b,d in ds):.2f}–{max(d for a,b,d in ds):.2f} км · все пары на карте')
        lines.append('\nМетки относятся к сети. Расстояние между ними не измеряет точность.')
        if any(r['name']=='DB-IP' for rows,_,_ in data.values() for r in rows):
            lines.append('<a href="https://db-ip.com/">IP Geolocation by DB-IP</a>')
        return '\n'.join(filter(lambda s:s!='',lines))

    def _buttons(self,data,mode='home'):
        def btn(label,action):
            return {'text':label,'callback':self._click,'args':(data,action)}
        buttons = []
        if mode=='home':
            buttons.append([btn('📊 '+v,v) for ip in data for v in ['IPv6' if ':' in ip else 'IPv4']])
        else:
            buttons.append([btn('◀️ Назад','home')])
        pts = points(data)
        if pts:
            for i,(v,r) in enumerate(pts,1):
                if mode in (v, 'links') or (mode == 'home' and len(pts) <= 4):
                    buttons.append(map_links(r['point'], i))
            if mode == 'home' and len(pts) > 4:
                buttons.append([btn('📍 Все метки','links')])
            if mode == 'home' and len(pts) > 1:
                buttons.append([btn('🗺 Общая карта · HTML','map')])
        buttons.append([btn('🔄 Обновить','refresh'),btn('✖️ Закрыть','close')])
        return buttons

    async def _map(self,data):
        await self._client.send_file('me', map_file(data), force_document=True,
            caption='VetkaIP · Открой HTML в браузере с интернетом. Карта использует Leaflet и OpenStreetMap. Список и расстояния доступны офлайн.')

    async def _click(self,call,data,mode):
        if call.from_user.id != self._owner_id:
            return await call.answer('Только для владельца')
        if mode=='close':
            return await call.edit('🪐 <b>VetkaIP</b> · закрыто',reply_markup=[])
        if mode=='map':
            await call.answer('Отправляю карту в Избранное')
            return await self._map(data)
        stamp = ''
        if mode=='refresh':
            await call.answer('Обновляю данные')
            fresh = await self._lookup(list(data),True)
            for ip,(rows,err,_) in fresh.items():
                if not rows and data[ip][0]:
                    fresh[ip] = data[ip][0], ['Показаны прежние данные',*err], True
            data, mode = fresh, 'home'
            stamp = '\nЗапрос · '+time.strftime('%H:%M:%S UTC',time.gmtime())
        await call.edit(self._render(data,'home' if mode=='links' else mode)+stamp,reply_markup=self._buttons(data,mode))

    @loader.command()
    async def vip(self,message):
        """<IP> или <IPv4> <IPv6> — сравнить геолокацию. Результат виден в этом чате."""
        try:
            ips = addresses(utils.get_args_raw(message))
        except ValueError:
            return await utils.answer(message,'Укажи публичный IP или пару IPv4 и IPv6. Пример · <code>.vip 8.8.8.8 2001:4860:4860::8888</code>')
        data = await self._lookup(ips)
        text = self._render(data)
        try:
            if await self.inline.form(message=message,text=text,reply_markup=self._buttons(data),ttl=600):
                return
        except Exception:
            pass
        # Plain links also work when the inline bot is unavailable.
        chunks = [text]
        for i,(_,row) in enumerate(points(data),1):
            line = ' · '.join(f'<a href="{escape(link["url"])}">{link["text"]}</a>'
                              for link in map_links(row['point'],i))
            if len(chunks[-1]) + len(line) > 3800:
                chunks.append('')
            chunks[-1] += '\n' + line
        await utils.answer(message,chunks[0],link_preview=False)
        for chunk in chunks[1:]:
            await self._client.send_message('me',chunk,parse_mode='html',link_preview=False)

    @loader.command()
    async def viphelp(self,message):
        """Справка и подключение дополнительных баз."""
        await utils.answer(message, '<b>🪐 VetkaIP 1.0.0</b>\n'
            '<code>.vip 8.8.8.8</code> · один IP\n'
            '<code>.vip 8.8.8.8 2001:4860:4860::8888</code> · сравнение двух адресов. '
            'Укажи оба вручную, порядок любой. Для личных IP используй Избранное.\n'
            'Включённые сервисы получают IP по HTTPS. По умолчанию IPWho.is и DB-IP. '
            'В .cfg → VetkaIP доступны ipapi_co и ipapi_is без ключа, с лимитами. '
            'Для радиуса нужны mm_account и mm_key от MaxMind GeoLite Web Services. '
            'IPinfo и IP-API Pro требуют отдельных ключей.\n'
            'Номер связывает результат с кнопками Google Maps и Apple Maps. При открытии сервис получает координаты. Если точек больше четырёх, нажми «Все метки». Прочерк означает отсутствие координат. '
            'В подробностях ✓ и × передают ответ конкретной базы. Тип подключения зависит от данных провайдера. '
            'Кеш в памяти до 64 адресов. Меню активно 10 минут. Без inline появятся ссылки. Общая HTML-карта доступна отдельно по кнопке для нескольких точек.')
