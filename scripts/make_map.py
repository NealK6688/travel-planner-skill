#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""印尼行程等比例地图生成器
- 投影：Web Mercator（保角 → 图上方位角 = 真实方位角）
- 每幅图内部为统一比例尺，各自标注比例尺与指北针
- 岸线：OSM natural=coastline（细节图）+ Natural Earth 10m（总览图）
"""
import json, math, io, os

OSM = '/tmp/osm_coast.json'
NE_LAND = '/tmp/ne_land.json'
NE_ISL = '/tmp/ne_islands.json'
OUT = '印尼行程地图.svg'

C = dict(paper='#F7F2E9', card='#FFFDF8', ink='#26221C', ink2='#6E6558',
         line='#E2D9C8', lava='#C75B39', deep='#1F5673', well='#F1EADC',
         jkt='#8B8578', ubu='#C75B39', div='#0E7C86', pen='#3E8E5A',
         kmd='#1F5673', ulu='#D98E32',
         sea='#DCE8EC', sea2='#C7DCE3', land='#EFE7D5', coast='#A9B9BE')

R = 6371.0088

# ---------- 投影 ----------
def merc(lon, lat):
    x = math.radians(lon)
    y = math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    return x, y

def haversine(a, b):
    lat1, lon1 = math.radians(a[1]), math.radians(a[0])
    lat2, lon2 = math.radians(b[1]), math.radians(b[0])
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))

def bearing(a, b):
    lat1, lon1 = math.radians(a[1]), math.radians(a[0])
    lat2, lon2 = math.radians(b[1]), math.radians(b[0])
    dl = lon2 - lon1
    y = math.sin(dl) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360

# ---------- 几何工具 ----------
def dp(pts, tol):
    """Douglas-Peucker（度为单位）"""
    if len(pts) < 3:
        return pts
    def d2(p, a, b):
        if a == b:
            return (p[0] - a[0]) ** 2 + (p[1] - a[1]) ** 2
        t = ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / \
            ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2)
        t = max(0, min(1, t))
        px, py = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
        return (p[0] - px) ** 2 + (p[1] - py) ** 2
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    t2 = tol * tol
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        best, bi = -1, -1
        for k in range(i + 1, j):
            d = d2(pts[k], pts[i], pts[j])
            if d > best:
                best, bi = d, k
        if best > t2:
            keep[bi] = True
            stack.append((i, bi)); stack.append((bi, j))
    return [p for p, k in zip(pts, keep) if k]

def stitch(ways):
    """把 OSM coastline ways 拼成环；未闭合的直接首尾相连（端点都在取数框边界上）"""
    chains = [list(w) for w in ways]
    def key(p):
        return (round(p[0], 7), round(p[1], 7))
    changed = True
    while changed:
        changed = False
        heads = {}
        for idx, c in enumerate(chains):
            if c is None:
                continue
            heads.setdefault(key(c[0]), []).append(idx)
        for i, c in enumerate(chains):
            if c is None or key(c[0]) == key(c[-1]):
                continue
            cand = [j for j in heads.get(key(c[-1]), []) if j != i and chains[j] is not None]
            if cand:
                j = cand[0]
                chains[i] = c + chains[j][1:]
                chains[j] = None
                changed = True
                break
    return [c for c in chains if c]

# ---------- 数据加载 ----------
def load_osm():
    d = json.load(open(OSM))
    ways = []
    for e in d['elements']:
        if e['type'] == 'way' and 'geometry' in e:
            ways.append([(g['lon'], g['lat']) for g in e['geometry']])
    return stitch(ways)

def load_ne():
    polys = []
    for fn in (NE_LAND, NE_ISL):
        d = json.load(open(fn))
        for f in d['features']:
            g = f['geometry']
            cs = [g['coordinates']] if g['type'] == 'Polygon' else g['coordinates']
            for poly in cs:
                polys.append([(p[0], p[1]) for p in poly[0]])
    return polys

OSM_RINGS = load_osm()
NE_RINGS = load_ne()

# ---------- 地点 ----------
def P(name, lon, lat, col, tag='', sub='', anchor='start', dx=8, dy=4, r=5, small=False):
    return dict(n=name, lon=lon, lat=lat, c=col, tag=tag, sub=sub, an=anchor, dx=dx, dy=dy, r=r, sm=small)

CGK = (106.6559, -6.1256)
DPS = (115.1667, -8.7467)
LBJ = (119.8877, -8.4964)

PANEL_A_STOPS = [
    P('雅加达 CGK', *CGK, C['jkt'], 'D1 · D14', anchor='start', dx=9, dy=-6),
    P('巴厘 DPS', *DPS, C['ubu'], 'D2 · D13', anchor='end', dx=-9, dy=-6),
    P('拉布安巴焦 LBJ', *LBJ, C['kmd'], 'D8 · D12', anchor='end', dx=-9, dy=16),
]

PANEL_B_STOPS = [
    P('DPS 机场', 115.1667, -8.7467, C['jkt'], '', anchor='end', dx=-12, dy=-4, r=4),
    P('乌布 Ubud', 115.2625, -8.5069, C['ubu'], 'D2', anchor='start', dx=9, dy=4),
    P('巴图尔火山 1717m', 115.3753, -8.2422, C['ubu'], 'D3 日出', anchor='end', dx=-9, dy=-2),
    P('图蓝本', 115.5928, -8.2758, C['div'], 'D4-6 潜水', anchor='start', dx=9, dy=-2),
    P('Amed', 115.6600, -8.3350, C['div'], '', anchor='start', dx=8, dy=4, r=4),
    P('Sanur', 115.2620, -8.6870, C['pen'], 'D6-7', anchor='start', dx=10, dy=-14),
    P('Kelingking 精灵坠崖', 115.4744, -8.7508, C['pen'], 'D7', anchor='start', dx=9, dy=-3),
    P('Manta Point', 115.5011, -8.7947, C['pen'], '', anchor='start', dx=8, dy=12, r=4),
    P('金巴兰 Jimbaran', 115.1650, -8.7900, C['ulu'], 'D12', anchor='end', dx=-12, dy=15),
    P('乌鲁瓦图 Uluwatu', 115.0849, -8.8291, C['ulu'], 'D12 火舞', anchor='end', dx=-10, dy=24),
]

PANEL_C_STOPS = [
    P('拉布安巴焦 LBJ', 119.8877, -8.4964, C['kmd'], 'D8 · D11-12', anchor='end', dx=-9, dy=-4),
    P('Gili Lawa Darat', 119.5700, -8.4500, C['kmd'], '', anchor='start', dx=8, dy=4, r=4),
    P('Manta Point', 119.6350, -8.5450, C['pen'], '浮潜', anchor='start', dx=8, dy=-9, r=4),
    P('蝙蝠岛 Kalong', 119.7200, -8.5300, C['ink2'], '禁飞', anchor='start', dx=8, dy=14, r=4),
    P('粉红沙滩', 119.4936, -8.6086, C['ulu'], '', anchor='end', dx=-8, dy=11, r=4),
    P('Loh Liang 科摩多岛', 119.4906, -8.5847, C['kmd'], '看龙', anchor='end', dx=-8, dy=-4, r=4),
    P('Padar 岛', 119.5800, -8.6500, C['lava'], 'D10 日出', anchor='start', dx=8, dy=8),
    P('Loh Buaya 林卡岛', 119.7175, -8.6522, C['kmd'], '看龙', anchor='start', dx=8, dy=4, r=4),
]

# ---------- 面板 ----------
class Panel:
    def __init__(self, x, y, w, lon0, lon1, lat0, lat1, rings, tol, label, sub):
        self.x, self.y, self.w = x, y, w
        self.lon0, self.lon1, self.lat0, self.lat1 = lon0, lon1, lat0, lat1
        mx0, my0 = merc(lon0, lat0)
        mx1, my1 = merc(lon1, lat1)
        self.mx0, self.my1 = mx0, my1
        self.k = w / (mx1 - mx0)
        self.h = (my1 - my0) * self.k
        self.rings, self.tol = rings, tol
        self.label, self.sub = label, sub

    def pt(self, lon, lat):
        mx, my = merc(lon, lat)
        return (self.x + (mx - self.mx0) * self.k, self.y + (self.my1 - my) * self.k)

    def inside(self, lon, lat, pad=0.02):
        return (self.lon0 - pad <= lon <= self.lon1 + pad) and (self.lat0 - pad <= lat <= self.lat1 + pad)

    def km_per_px(self):
        latc = (self.lat0 + self.lat1) / 2
        p0 = self.pt(self.lon0, latc); p1 = self.pt(self.lon1, latc)
        return haversine((self.lon0, latc), (self.lon1, latc)) / (p1[0] - p0[0])

    def clip(self, ring):
        """Sutherland-Hodgman 裁到图幅（略放大，避免边界描边露出）"""
        dx = (self.lon1 - self.lon0) * .04
        dy = (self.lat1 - self.lat0) * .04
        x0, x1 = self.lon0 - dx, self.lon1 + dx
        y0, y1 = self.lat0 - dy, self.lat1 + dy
        def cliphalf(pts, inside, isect):
            if not pts:
                return []
            out = []
            for i in range(len(pts)):
                cur, prv = pts[i], pts[i - 1]
                ci, pi = inside(cur), inside(prv)
                if ci:
                    if not pi:
                        out.append(isect(prv, cur))
                    out.append(cur)
                elif pi:
                    out.append(isect(prv, cur))
            return out
        def ix(a, b, xv):
            t = (xv - a[0]) / (b[0] - a[0])
            return (xv, a[1] + t * (b[1] - a[1]))
        def iy(a, b, yv):
            t = (yv - a[1]) / (b[1] - a[1])
            return (a[0] + t * (b[0] - a[0]), yv)
        r = ring
        r = cliphalf(r, lambda p: p[0] >= x0, lambda a, b: ix(a, b, x0))
        r = cliphalf(r, lambda p: p[0] <= x1, lambda a, b: ix(a, b, x1))
        r = cliphalf(r, lambda p: p[1] >= y0, lambda a, b: iy(a, b, y0))
        r = cliphalf(r, lambda p: p[1] <= y1, lambda a, b: iy(a, b, y1))
        return r

    def land_paths(self):
        out = []
        for ring in self.rings:
            xs = [p[0] for p in ring]; ys = [p[1] for p in ring]
            if max(xs) < self.lon0 or min(xs) > self.lon1 or \
               max(ys) < self.lat0 or min(ys) > self.lat1:
                continue
            ring = self.clip(ring)
            if len(ring) < 3:
                continue
            r = dp(ring, self.tol)
            if len(r) < 3:
                continue
            d = []
            for i, (lo, la) in enumerate(r):
                px, py = self.pt(lo, la)
                d.append(('M' if i == 0 else 'L') + '%.1f %.1f' % (px, py))
            out.append(''.join(d) + 'Z')
        return out

def esc(s):
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

S = []
def add(s):
    S.append(s)

W = 760
PAD = 22
PADL = 48
PW = W - PADL - PAD

pa = Panel(PADL, 120, PW, 105.6, 120.6, -9.55, -5.55, NE_RINGS, 0.0085,
           '① 总览 · 雅加达 → 巴厘 → 科摩多', '两段国内航班的真实跨度')
pb = Panel(PADL, pa.y + pa.h + 76, PW, 114.40, 115.76, -8.92, -8.02, OSM_RINGS, 0.0009,
           '② 巴厘岛 + 努沙佩尼达', 'D2-D7 与 D12-D13 的全部陆上点位')
pc = Panel(PADL, pb.y + pb.h + 76, PW, 119.28, 119.97, -8.79, -8.35, OSM_RINGS, 0.00055,
           '③ 科摩多国家公园', 'D9-D11 船宿典型航线（点对点直线连接，非实际航迹）· 环线合计约 108 km')
H = pc.y + pc.h + 92

add('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="100%%" '
    'font-family="-apple-system,PingFang SC,Noto Sans CJK SC,Microsoft YaHei,sans-serif" '
    'role="img" aria-label="印尼行程等比例地图">' % (W, H))
add('<defs>')
for i, p in enumerate((pa, pb, pc)):
    add('<clipPath id="cp%d"><rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="7"/></clipPath>'
        % (i, p.x, p.y, p.w, p.h))
add('<marker id="arw" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5.5" markerHeight="5.5" '
    'orient="auto"><path d="M0,1 L9,5 L0,9 z" fill="%s"/></marker>' % C['lava'])
add('<marker id="arwb" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" '
    'orient="auto"><path d="M0,1 L9,5 L0,9 z" fill="%s"/></marker>' % C['deep'])
add('</defs>')
add('<rect width="%d" height="%d" fill="%s"/>' % (W, H, C['paper']))

# 标题
add('<text x="%d" y="38" font-size="20" font-weight="800" fill="%s">印尼 · 行程等比例地图</text>' % (PAD, C['ink']))
add('<text x="%d" y="58" font-size="11.5" fill="%s">Web Mercator 投影 · 图上方位角=真实方位角 · '
    '每幅图内部统一比例尺（三幅图比例尺不同，各自标注）</text>' % (PAD, C['ink2']))
add('<text x="%d" y="75" font-size="11" fill="%s">标注的公里数均为两点间<tspan font-weight="700">直线距离</tspan>'
    '（按经纬度实算），陆路实际车程更长，「·」后为行程用时</text>' % (PAD, C['ink2']))

def draw_panel(p, idx, stops, legs, grat_lon, grat_lat, bar_km, notes=None):
    add('<text x="%.0f" y="%.0f" font-size="13.5" font-weight="700" fill="%s">%s</text>'
        % (p.x, p.y - 26, C['ink'], esc(p.label)))
    add('<text x="%.0f" y="%.0f" font-size="11" fill="%s">%s</text>'
        % (p.x, p.y - 10, C['ink2'], esc(p.sub)))
    add('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="7" fill="%s"/>'
        % (p.x, p.y, p.w, p.h, C['sea']))
    add('<g clip-path="url(#cp%d)">' % idx)
    # 经纬网
    for lo in grat_lon:
        a = p.pt(lo, p.lat0); b = p.pt(lo, p.lat1)
        add('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width=".7" opacity=".55"/>'
            % (a[0], a[1], b[0], b[1], C['sea2']))
    for la in grat_lat:
        a = p.pt(p.lon0, la); b = p.pt(p.lon1, la)
        add('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width=".7" opacity=".55"/>'
            % (a[0], a[1], b[0], b[1], C['sea2']))
    for d in p.land_paths():
        add('<path d="%s" fill="%s" stroke="%s" stroke-width=".8" stroke-linejoin="round"/>'
            % (d, C['land'], C['coast']))
    # 航线/路线
    for lg in legs:
        a = p.pt(*lg['a']); b = p.pt(*lg['b'])
        col = C['deep'] if lg.get('sea') else (C['lava'] if lg['mode'] == '✈' else C['ink2'])
        dash = '6 5' if lg['mode'] == '✈' else ('3 4' if lg.get('sea') else '')
        add('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="%.1f" '
            'stroke-dasharray="%s" stroke-linecap="round" opacity=".9" marker-end="url(#%s)"/>'
            % (a[0], a[1], b[0], b[1], col, lg.get('w', 2.0), dash,
               'arwb' if lg.get('sea') else 'arw'))
        if lg.get('nolabel'):
            continue
        km = haversine(lg['a'], lg['b'])
        brg = bearing(lg['a'], lg['b'])
        fr = lg.get('frac', .5)
        mx, my = a[0] + (b[0] - a[0]) * fr, a[1] + (b[1] - a[1]) * fr
        txt = ('%d km' % round(km)) + (' · ' + lg['t'] if lg.get('t') else '')
        ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        if ang > 90: ang -= 180
        if ang < -90: ang += 180
        off = lg.get('off', -7)
        add('<g transform="translate(%.1f,%.1f) rotate(%.1f)">'
            '<text y="%d" font-size="10" font-weight="700" fill="%s" text-anchor="middle" '
            'font-family="ui-monospace,Menlo,monospace" paint-order="stroke" stroke="%s" '
            'stroke-width="3.5">%s</text>'
            '<text y="%d" font-size="8.5" fill="%s" text-anchor="middle" '
            'font-family="ui-monospace,Menlo,monospace" paint-order="stroke" stroke="%s" '
            'stroke-width="3">%s</text></g>'
            % (mx, my, ang, off, col, C['sea'], esc(txt), off + 10, C['ink2'], C['sea'],
               ('方位 %d°' % round(brg)) if lg.get('brg', True) else ''))
    # 站点
    for s in stops:
        if not p.inside(s['lon'], s['lat']):
            continue
        px, py = p.pt(s['lon'], s['lat'])
        add('<circle cx="%.1f" cy="%.1f" r="%.1f" fill="%s" stroke="%s" stroke-width="2"/>'
            % (px, py, s['r'], s['c'], C['card']))
        fs = 11 if not s['sm'] else 10
        add('<text x="%.1f" y="%.1f" font-size="%.1f" font-weight="700" fill="%s" text-anchor="%s" '
            'paint-order="stroke" stroke="%s" stroke-width="3.2" stroke-linejoin="round">%s</text>'
            % (px + s['dx'], py + s['dy'], fs, C['ink'], s['an'], C['sea'], esc(s['n'])))
        if s['tag']:
            add('<text x="%.1f" y="%.1f" font-size="9" fill="%s" text-anchor="%s" '
                'font-family="ui-monospace,Menlo,monospace" paint-order="stroke" stroke="%s" '
                'stroke-width="3">%s</text>'
                % (px + s['dx'], py + s['dy'] + 11.5, s['c'], s['an'], C['sea'], esc(s['tag'])))
    if notes:
        nx0, ny0, nw = notes['x'], notes['y'], notes['w']
        nh = 15 + 14.5 * len(notes['lines'])
        add('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="6" fill="%s" opacity=".93" '
            'stroke="%s"/>' % (p.x + nx0, p.y + ny0, nw, nh, C['card'], C['line']))
        add('<text x="%.1f" y="%.1f" font-size="9.5" font-weight="700" fill="%s">%s</text>'
            % (p.x + nx0 + 10, p.y + ny0 + 15, C['ink2'], esc(notes['title'])))
        for i, t in enumerate(notes['lines']):
            add('<text x="%.1f" y="%.1f" font-size="10" fill="%s" '
                'font-family="ui-monospace,Menlo,monospace">%s</text>'
                % (p.x + nx0 + 10, p.y + ny0 + 30 + i * 14.5, C['ink'], esc(t)))
    add('</g>')
    add('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="7" fill="none" stroke="%s" stroke-width="1"/>'
        % (p.x, p.y, p.w, p.h, C['line']))
    # 比例尺
    kpp = p.km_per_px()
    barpx = bar_km / kpp
    bx, by = p.x + 14, p.y + p.h - 18
    add('<g><rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="4" fill="%s" opacity=".88"/>'
        % (bx - 8, by - 20, barpx + 60, 30, C['card']))
    add('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="2.5"/>'
        % (bx, by, bx + barpx, by, C['ink']))
    for f in (0, .5, 1):
        add('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="1.6"/>'
            % (bx + barpx * f, by - 4.5, bx + barpx * f, by + 4.5, C['ink']))
    add('<text x="%.1f" y="%.1f" font-size="9.5" fill="%s" font-family="ui-monospace,Menlo,monospace">0</text>'
        % (bx - 2, by - 7, C['ink2']))
    add('<text x="%.1f" y="%.1f" font-size="9.5" font-weight="700" fill="%s" '
        'font-family="ui-monospace,Menlo,monospace">%d km</text>' % (bx + barpx + 5, by + 3.5, C['ink'], bar_km))
    add('</g>')
    # 指北针
    nx, ny = p.x + p.w - 26, p.y + 30
    add('<g><circle cx="%.1f" cy="%.1f" r="16" fill="%s" opacity=".9" stroke="%s"/>'
        % (nx, ny, C['card'], C['line']))
    add('<path d="M%.1f %.1f L%.1f %.1f L%.1f %.1f Z" fill="%s"/>'
        % (nx, ny - 11, nx - 4.5, ny + 4, nx, ny + 1, C['lava']))
    add('<path d="M%.1f %.1f L%.1f %.1f L%.1f %.1f Z" fill="%s"/>'
        % (nx, ny - 11, nx + 4.5, ny + 4, nx, ny + 1, C['ink2']))
    add('<text x="%.1f" y="%.1f" font-size="8" font-weight="700" fill="%s" text-anchor="middle">N</text>'
        % (nx, ny + 13, C['ink']))
    add('</g>')
    # 经纬刻度
    for lo in grat_lon:
        px, _ = p.pt(lo, p.lat0)
        if p.x + 6 < px < p.x + p.w - 6:
            add('<text x="%.1f" y="%.1f" font-size="8" fill="%s" text-anchor="middle" '
                'font-family="ui-monospace,Menlo,monospace">%.1f°E</text>' % (px, p.y + p.h + 11, C['ink2'], lo))
    for la in grat_lat:
        _, py = p.pt(p.lon0, la)
        if p.y + 8 < py < p.y + p.h - 8:
            add('<text x="%.1f" y="%.1f" font-size="8" fill="%s" text-anchor="end" '
                'font-family="ui-monospace,Menlo,monospace">%.1f°S</text>' % (p.x - 6, py + 3, C['ink2'], -la))

UBUD = (115.2625, -8.5069); BATUR = (115.3753, -8.2422); TUL = (115.5928, -8.2758)
SANUR = (115.2620, -8.6870); KEL = (115.4744, -8.7508); JIM = (115.1650, -8.7900)
ULU = (115.0849, -8.8291)
PADAR = (119.5800, -8.6500); LOHL = (119.4906, -8.5847); RINCA = (119.7175, -8.6522)
MANTA = (119.6350, -8.5450); GILI = (119.5700, -8.4500)
KALONG = (119.7200, -8.5300)

draw_panel(pa, 0, PANEL_A_STOPS, [
    dict(a=CGK, b=DPS, mode='✈', t='2h', w=2.4, off=-8, frac=.5),
    dict(a=DPS, b=LBJ, mode='✈', t='1h', w=2.4, off=-8, frac=.52),
], [108, 111, 114, 117, 120], [-6, -7, -8, -9], 200)

draw_panel(pb, 1, PANEL_B_STOPS, [
    dict(a=DPS, b=UBUD, mode='car', t='车1.5h', off=-7, frac=.55),
    dict(a=UBUD, b=BATUR, mode='car', t='车1.5h', off=-7, frac=.5),
    dict(a=BATUR, b=TUL, mode='car', t='车2h', off=15, frac=.5),
    dict(a=TUL, b=SANUR, mode='car', t='车2.5h', off=-7, frac=.42),
    dict(a=SANUR, b=KEL, mode='boat', t='快艇45m+陆路', sea=True, off=14, frac=.5),
    dict(a=SANUR, b=JIM, mode='car', t='车1h', nolabel=True),
    dict(a=JIM, b=ULU, mode='car', t='车30m', nolabel=True),
], [114.5, 115.0, 115.5], [-8.2, -8.5, -8.8], 20,
 notes=dict(x=16, y=300, w=232, title='南部短程（图上未标注）',
            lines=['Sanur → 金巴兰    16 km · 车 1h',
                   '金巴兰 → 乌鲁瓦图  10 km · 车 30m'])) 

draw_panel(pc, 2, PANEL_C_STOPS, [
    dict(a=LBJ, b=KALONG, mode='boat', t='', sea=True, off=13, frac=.55, brg=False),
    dict(a=KALONG, b=PADAR, mode='boat', t='', sea=True, off=-7, frac=.55, brg=False),
    dict(a=PADAR, b=LOHL, mode='boat', t='', sea=True, off=-7, frac=.5, brg=False),
    dict(a=LOHL, b=MANTA, mode='boat', t='', sea=True, off=-7, frac=.5, brg=False),
    dict(a=MANTA, b=RINCA, mode='boat', t='', sea=True, off=13, frac=.5, brg=False),
    dict(a=RINCA, b=LBJ, mode='boat', t='', sea=True, off=-8, frac=.5, brg=False),
], [119.4, 119.6, 119.8], [-8.4, -8.6], 10)

# 图例
ly = H - 46
add('<rect x="%d" y="%.0f" width="%d" height="34" rx="7" fill="%s" stroke="%s"/>'
    % (PADL, ly - 22, PW, C['card'], C['line']))
items = [('✈ 航班', C['lava'], '6 5'), ('🚗 陆路', C['ink2'], ''), ('⛴ 船/快艇', C['deep'], '3 4')]
lx = PADL + 16
for name, col, dash in items:
    add('<line x1="%.0f" y1="%.0f" x2="%.0f" y2="%.0f" stroke="%s" stroke-width="2.4" '
        'stroke-dasharray="%s" stroke-linecap="round"/>' % (lx, ly - 4, lx + 26, ly - 4, col, dash))
    add('<text x="%.0f" y="%.0f" font-size="11" fill="%s">%s</text>' % (lx + 32, ly, C['ink'], esc(name)))
    lx += 118
add('<text x="%d" y="%.0f" font-size="10" fill="%s" text-anchor="end">岸线数据 OpenStreetMap / Natural Earth '
    '· 坐标实测投影</text>' % (W - PAD - 8, ly, C['ink2']))
add('</svg>')

svg = '\n'.join(S)
io.open(OUT, 'w', encoding='utf-8').write(svg)
print('写出 %s  %.1f KB  viewBox 760x%d' % (OUT, len(svg) / 1024, H))
print('校验：CGK→DPS %.0f km 方位%.0f° | DPS→LBJ %.0f km 方位%.0f° | LBJ→Padar %.0f km'
      % (haversine(CGK, DPS), bearing(CGK, DPS), haversine(DPS, LBJ), bearing(DPS, LBJ),
         haversine(LBJ, PADAR)))
