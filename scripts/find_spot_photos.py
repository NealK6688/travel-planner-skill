#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按坐标从 Wikimedia Commons 检索各景点实拍照片候选（地理检索优先，标题检索兜底）。

用法：
  python3 find_spot_photos.py --spots spots.json [--out photo_cands.json] [--limit 14] [--ua "…"]

--spots  JSON 列表，每项：
  {"name": "景点名", "lat": -8.43, "lon": 115.28,
   "radius_m": 1500,                       # 可选，地理检索半径（米，10–10000，缺省 1500）
   "keywords": "Tegallalang rice terrace", # 可选，标题检索词（Commons 文件名多为英文，建议给英文）；缺省用 name
   "key": "tegallalang"}                   # 可选，输出/联系表里的短键；缺省用 name
示例（印尼，节选）：
  [
    {"name": "德格拉朗梯田", "lat": -8.4318, "lon": 115.2795, "keywords": "Tegallalang rice terrace", "key": "tegallalang"},
    {"name": "巴图尔火山",   "lat": -8.2422, "lon": 115.3753, "keywords": "Mount Batur",             "key": "batur"},
    {"name": "Padar 岛",     "lat": -8.6500, "lon": 119.5800, "keywords": "Padar Island Komodo",     "radius_m": 3000},
    {"name": "科摩多巨蜥",   "lat": -8.5847, "lon": 119.4906, "keywords": "Komodo dragon Komodo National Park"}
  ]

输出（--out，缺省 ./photo_cands.json，自动建目录）：
  {key: {"name", "lat", "lon", "keywords", "cands": [...], "failed": ["geo"|"search", …]}}
  每张候选：title / thumb / url / w / h / desc / artist / lic / src(geo|search) / page ——
  横图优先、分辨率优先排序，每景点最多 --limit 张；选用前按 lic 核对授权并署名。之后用 contact_sheet.py 拼联系表人工验真。

失败可见：每个失败的请求（景点 + geo/search）打到 stderr；末行打印成功/部分失败/全部失败计数。
退出码：0 = 至少一个景点成功；2 = 全部景点失败或输入为空。
User-Agent：--ua > $TRAVEL_PLANNER_UA > travel-planner-skill/1.0 (+https://github.com/NealK6688/travel-planner-skill)
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

API = 'https://commons.wikimedia.org/w/api.php'
DEFAULT_UA = 'travel-planner-skill/1.0 (+https://github.com/NealK6688/travel-planner-skill)'
DEFAULT_RADIUS_M = 1500
DEFAULT_LIMIT = 14
II = dict(prop='imageinfo', iiprop='url|extmetadata|size', iiurlwidth=760)


def call(params, ua, label):
    """成功返回 dict；3 次失败后返回 None，并把景点/请求/原因打到 stderr"""
    params = dict(params)
    params['format'] = 'json'
    url = API + '?' + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={'User-Agent': ua})
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as e:
            last = e
            if attempt < 2:
                time.sleep(2)
    print('  🔴 %s 请求失败（重试 3 次）：%s' % (label, last), file=sys.stderr)
    return None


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


def load_spots(path):
    try:
        with open(path, encoding='utf-8') as f:
            spots = json.load(f)
    except OSError as e:
        raise SystemExit('🔴 读不到 --spots 文件：%s（%s）' % (path, e))
    except ValueError as e:
        raise SystemExit('🔴 --spots 不是合法 JSON：%s（%s）' % (path, e))
    if not isinstance(spots, list) or not spots:
        raise SystemExit('🔴 --spots 需为非空 JSON 列表，每项 {"name","lat","lon"[,"radius_m","keywords","key"]}')
    out, seen = [], set()
    for i, s in enumerate(spots, 1):
        try:
            name = str(s['name']).strip()
            lat, lon = float(s['lat']), float(s['lon'])
            if not name:
                raise ValueError
        except Exception:
            raise SystemExit('🔴 --spots 第 %d 项缺 name/lat/lon 或不是数字：%r' % (i, s))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise SystemExit('🔴 --spots 第 %d 项坐标越界（lat %s, lon %s）' % (i, lat, lon))
        radius = int(s.get('radius_m') or DEFAULT_RADIUS_M)
        if not (10 <= radius <= 10000):
            raise SystemExit('🔴 --spots 第 %d 项 radius_m 需在 10–10000 米之间（Commons geosearch 限制）' % i)
        key = str(s.get('key') or name)
        if key in seen:
            raise SystemExit('🔴 --spots 第 %d 项的 key/name 重复：%r' % (i, key))
        seen.add(key)
        out.append(dict(key=key, name=name, lat=lat, lon=lon, radius=radius,
                        kw=str(s.get('keywords') or name)))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description='按坐标从 Wikimedia Commons 检索景点照片候选（纯标准库）')
    ap.add_argument('--spots', required=True, metavar='FILE',
                    help='JSON 列表 [{"name","lat","lon"[,"radius_m","keywords","key"]}, …]')
    ap.add_argument('--out', default='photo_cands.json', metavar='FILE',
                    help='输出 JSON（缺省 ./photo_cands.json，自动建目录）')
    ap.add_argument('--limit', type=int, default=DEFAULT_LIMIT, help='每景点最多保留候选数（缺省 %d）' % DEFAULT_LIMIT)
    ap.add_argument('--ua', default=os.environ.get('TRAVEL_PLANNER_UA') or DEFAULT_UA,
                    help='User-Agent（缺省 $TRAVEL_PLANNER_UA，再缺省 %s）' % DEFAULT_UA)
    a = ap.parse_args(argv)
    if a.limit < 1:
        raise SystemExit('🔴 --limit 需 ≥ 1')

    spots = load_spots(a.spots)
    res = {}
    ok = partial = failed = 0
    for sp in spots:
        name, lat, lon = sp['name'], sp['lat'], sp['lon']
        print('== %s' % name)
        cands, errs = [], []
        d = call(dict(action='query', generator='geosearch', ggscoord='%f|%f' % (lat, lon),
                      ggsradius=sp['radius'], ggslimit=40, ggsnamespace=6, **II), a.ua, '%s / geosearch' % name)
        if d is None:
            errs.append('geo')
        else:
            cands += pages_to_cands(d, 'geo')
        print('   geo: %d' % len(cands))
        d2 = call(dict(action='query', generator='search', gsrsearch='filetype:bitmap ' + sp['kw'],
                       gsrnamespace=6, gsrlimit=24, **II), a.ua, '%s / search' % name)
        added = 0
        if d2 is None:
            errs.append('search')
        else:
            have = {c['title'] for c in cands}
            more = [c for c in pages_to_cands(d2, 'search') if c['title'] not in have]
            cands += more
            added = len(more)
        print('   +search: %d  合计 %d' % (added, len(cands)))
        # 横图优先、分辨率优先
        cands.sort(key=lambda c: (0 if (c['w'] or 0) >= (c['h'] or 1) else 1, -(c['w'] or 0)))
        res[sp['key']] = dict(name=name, lat=lat, lon=lon, keywords=sp['kw'],
                              cands=cands[:a.limit], failed=errs)
        if len(errs) == 2:
            failed += 1
        elif errs:
            partial += 1
        else:
            ok += 1
        time.sleep(.4)

    out = os.path.abspath(a.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        f.write(json.dumps(res, ensure_ascii=False, indent=1))
    total = sum(len(v['cands']) for v in res.values())
    print('\n景点 %d：成功 %d · 部分失败 %d · 全部失败 %d；候选合计 %d → %s'
          % (len(spots), ok, partial, failed, total, out))
    if failed == len(spots):
        print('🔴 所有景点的请求都失败了（网络/限流/UA 被拒？），结果文件为空壳', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
