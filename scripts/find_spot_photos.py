#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按坐标从 Wikimedia Commons 检索各景点实拍照片候选（地理检索优先，标题检索兜底）"""
import json, urllib.parse, urllib.request, time, io, os, re

API = 'https://commons.wikimedia.org/w/api.php'
UA = 'TripGuideBot/1.0 (personal trip planning; contact via wikimedia)'

SPOTS = [
    # key, 中文名, lat, lon, 搜索关键词
    ('tegallalang', '德格拉朗梯田', -8.4318, 115.2795, 'Tegallalang rice terrace'),
    ('ubud',        '乌布',        -8.5069, 115.2625, 'Ubud Bali'),
    ('batur',       '巴图尔火山',   -8.2422, 115.3753, 'Mount Batur'),
    ('cepung',      'Tukad Cepung 瀑布', -8.4757, 115.3689, 'Tukad Cepung waterfall'),
    ('tirta',       'Tirta Gangga 水宫', -8.4123, 115.5872, 'Tirta Gangga'),
    ('liberty',     'USS Liberty 沉船', -8.2740, 115.5930, 'USAT Liberty wreck Tulamben'),
    ('amed',        'Amed / Jemeluk 湾', -8.3350, 115.6600, 'Amed Bali Jemeluk'),
    ('kelingking',  'Kelingking 精灵坠崖', -8.7508, 115.4744, 'Kelingking Beach Nusa Penida'),
    ('broken',      '破碎海滩',     -8.7248, 115.4501, 'Broken Beach Nusa Penida Pasih Uug'),
    ('billabong',   '天使浴池',     -8.7261, 115.4487, "Angel's Billabong Nusa Penida"),
    ('crystal',     'Crystal Bay',  -8.7139, 115.4574, 'Crystal Bay Nusa Penida'),
    ('mantapen',    'Manta 魔鬼鱼',  -8.7947, 115.5011, 'Manta ray Nusa Penida'),
    ('lbj',         '拉布安巴焦',   -8.4964, 119.8877, 'Labuan Bajo'),
    ('padar',       'Padar 岛',     -8.6500, 119.5800, 'Padar Island Komodo'),
    ('pinkbeach',   '粉红沙滩',     -8.6086, 119.4936, 'Pink Beach Komodo Pantai Merah'),
    ('dragon',      '科摩多巨蜥',   -8.5847, 119.4906, 'Komodo dragon Komodo National Park'),
    ('kalong',      '蝙蝠岛 Kalong', -8.5300, 119.7200, 'Kalong Island flying fox Komodo'),
    ('gililawa',    'Gili Lawa',    -8.4500, 119.5700, 'Gili Lawa Darat Komodo'),
    ('uluwatu',     '乌鲁瓦图庙',   -8.8291, 115.0849, 'Uluwatu Temple'),
    ('kecak',       'Kecak 火舞',   -8.8291, 115.0849, 'Kecak dance Uluwatu'),
    ('jimbaran',    '金巴兰海滩',   -8.7900, 115.1650, 'Jimbaran Beach Bali'),
    ('melasti',     'Melasti 海滩', -8.8480, 115.1620, 'Melasti Beach Bali Ungasan'),
    ('padangpadang','Padang Padang', -8.8106, 115.1030, 'Padang Padang Beach Bali'),
    ('sanur',       'Sanur 海滨',   -8.6870, 115.2620, 'Sanur Beach Bali'),
]

def call(params):
    params = dict(params); params['format'] = 'json'
    url = API + '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as e:
            if attempt == 2:
                print('  !! %s' % e)
                return {}
            time.sleep(2)

def pages_to_cands(data, src):
    out = []
    for pid, pg in (data.get('query', {}).get('pages', {}) or {}).items():
        title = pg.get('title', '')
        if not re.search(r'\.(jpg|jpeg|png)$', title, re.I):
            continue
        ii = (pg.get('imageinfo') or [{}])[0]
        if not ii.get('thumburl'):
            continue
        em = ii.get('extmetadata', {}) or {}
        def g(k):
            v = em.get(k, {}).get('value', '')
            return re.sub(r'<[^>]+>', '', v).strip()
        out.append(dict(
            title=title, thumb=ii.get('thumburl'), url=ii.get('url'),
            w=ii.get('width'), h=ii.get('height'),
            desc=g('ImageDescription')[:220], artist=g('Artist')[:90],
            lic=g('LicenseShortName'), src=src,
            page='https://commons.wikimedia.org/wiki/' + urllib.parse.quote(title.replace(' ', '_')),
        ))
    return out

II = dict(prop='imageinfo', iiprop='url|extmetadata|size', iiurlwidth=760)

res = {}
for key, cn, lat, lon, kw in SPOTS:
    print('== %s (%s)' % (key, cn))
    cands = []
    d = call(dict(action='query', generator='geosearch', ggscoord='%f|%f' % (lat, lon),
                  ggsradius=1500, ggslimit=40, ggsnamespace=6, **II))
    cands += pages_to_cands(d, 'geo')
    print('   geo: %d' % len(cands))
    d2 = call(dict(action='query', generator='search', gsrsearch='filetype:bitmap ' + kw,
                   gsrnamespace=6, gsrlimit=24, **II))
    add = pages_to_cands(d2, 'search')
    have = {c['title'] for c in cands}
    cands += [c for c in add if c['title'] not in have]
    print('   +search: %d  合计 %d' % (len(add), len(cands)))
    # 横图优先、分辨率优先
    cands.sort(key=lambda c: (0 if (c['w'] or 0) >= (c['h'] or 1) else 1, -(c['w'] or 0)))
    res[key] = dict(cn=cn, lat=lat, lon=lon, kw=kw, cands=cands[:14])
    time.sleep(.4)

io.open('_trip/photo_cands.json', 'w', encoding='utf-8').write(
    json.dumps(res, ensure_ascii=False, indent=1))
print('\n景点 %d，候选合计 %d' % (len(res), sum(len(v['cands']) for v in res.values())))
