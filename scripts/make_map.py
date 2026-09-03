#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""行程等比例地图生成器（纯标准库，输出 SVG）

- 投影：Web Mercator（保角 → 图上方位角 = 真实方位角）
- 每幅面板内部为统一比例尺，各自标注比例尺与指北针
- 岸线：OSM natural=coastline（近海细节面板）+ Natural Earth 10m（总览面板）

用法：
  python3 make_map.py                              # 用随仓 DATA（印尼示例）；地理数据读 $TRAVEL_PLANNER_GEO_DIR 或系统临时目录
  python3 make_map.py --geo-dir DIR --out map.svg  # 指定地理数据目录 / 输出路径
  python3 make_map.py --data my-destination.json   # 用 JSON 覆盖数据层（schema 见下）
  python3 make_map.py --no-coast                   # 不读 osm_coast.json，只画 Natural Earth 陆块 + 路线（内陆目的地）
  python3 make_map.py --dump-data template.json    # 把当前生效的 DATA 导出为 JSON，作为新目的地的起始模板

先取数：python3 fetch_coastline.py --bbox <south,west,north,east> [--out DIR]
（缺文件时本脚本会报错并打印该命令；内陆目的地：fetch_coastline.py --skip-osm + make_map.py --no-coast）

引擎层（merc / haversine / bearing / dp / stitch / Panel）通用，不必改；换目的地只改 DATA 段或用 --data。

================ DATA schema（--data 的 JSON 与顶部 DATA 字典同构；顶层键浅合并，colors 按键合并）================
{
  "title":    "印尼 · 行程等比例地图",          # 标题，同时作为 SVG aria-label
  "subtitle": ["第一行", "第二行"],              # 可选，1-2 行副标题（纯文本）；缺省为通用投影/比例尺说明
  "colors":   {"paper": "#F7F2E9", ...},         # 配色。引擎必需键：paper card ink ink2 line lava deep sea sea2 land coast
                                                 # 其余键（如 jkt/ubu/div）供 stops.color / legend.color 引用；
                                                 # --data 里的 colors 与默认按键合并，只需写自己新增/改动的键
  "places":   {"CGK": [106.6559, -6.1256], ...}, # 命名坐标 [lon, lat]，供 stops.at / legs.a|b / check 引用
  "panels": [                                    # 自上而下排布，每个面板独立比例尺、独立指北针
    {
      "label": "① 总览 · …",                     # 面板标题
      "sub":   "副标题",
      "bbox":  [south, west, north, east],       # 面板包围盒，与 fetch_coastline --bbox 同序
      "rings": "ne" | "osm",                     # 陆块来源：Natural Earth（总览）/ OSM 岸线（细节）；--no-coast 时 osm 自动降为 ne
      "tol":   0.0085,                           # Douglas-Peucker 抽稀容差（度）：总览 ~0.008，细节 0.0005-0.001
      "grat_lon": [108, 111, ...],               # 经线（度）
      "grat_lat": [-6, -7, ...],                 # 纬线（度）
      "bar_km": 200,                             # 比例尺长度（km）
      "stops": [                                 # 站点。坐标用 "at": 地名键 或 "lon"/"lat"
        {"name": "雅加达 CGK", "at": "CGK", "color": "jkt", "tag": "D1 · D14",
         "anchor": "start|end|middle", "dx": 8, "dy": 4, "r": 5, "small": false}
      ],                                         # tag 可选（第二行小字）；anchor/dx/dy 控制标签位置；r 点半径
      "legs": [                                  # 航段/路段：a、b 为地名键或 [lon, lat]
        {"a": "CGK", "b": "DPS", "mode": "✈", "t": "2h", "w": 2.4, "off": -8, "frac": 0.5}
      ],                                         # mode: "✈"(或 "flight") = 航班样式；"sea": true = 船样式；其余 = 陆路
                                                 # t = 用时文字（接在公里数后）；w 线宽；off 标签偏移；frac 标签在线上的位置
                                                 # "nolabel": true 不标注；"brg": false 不标方位角
      "notes": {"x": 16, "y": 300, "w": 232, "title": "…", "lines": ["…"]}   # 可选，面板内注记框
    }
  ],
  "legend": [{"name": "✈ 航班", "color": "lava", "dash": "6 5"}, ...],   # 图例；color 为 colors 键；dash 为 SVG dasharray
  "credit": "岸线数据 OpenStreetMap / Natural Earth · 坐标实测投影",     # 右下角出处
  "check":  [["CGK", "DPS"], ...]                # 可选，生成后打印这些点对的直线距离/方位角，便于核对
}
不做成数据的部分（留在代码里）：画幅宽度/边距/面板间距等版式常量、副标题的通用说明文案、
航段"航班/陆路/船"三种线型的颜色映射（lava / ink2 / deep）与经纬刻度格式。
"""
import argparse
import json
import math
import os
import sys
import tempfile

# =====================================================================================
# DATA LAYER —— 按目的地修改（随仓为印尼示例；换目的地整段替换，或用 --data JSON 覆盖）
# =====================================================================================
DATA = {
    "title": "印尼 · 行程等比例地图",
    "colors": {
        "paper": "#F7F2E9", "card": "#FFFDF8", "ink": "#26221C", "ink2": "#6E6558",
        "line": "#E2D9C8", "lava": "#C75B39", "deep": "#1F5673", "well": "#F1EADC",
        "jkt": "#8B8578", "ubu": "#C75B39", "div": "#0E7C86", "pen": "#3E8E5A",
        "kmd": "#1F5673", "ulu": "#D98E32",
        "sea": "#DCE8EC", "sea2": "#C7DCE3", "land": "#EFE7D5", "coast": "#A9B9BE",
    },
    "places": {
        "CGK": [106.6559, -6.1256], "DPS": [115.1667, -8.7467], "LBJ": [119.8877, -8.4964],
        "UBUD": [115.2625, -8.5069], "BATUR": [115.3753, -8.2422], "TUL": [115.5928, -8.2758],
        "AMED": [115.6600, -8.3350], "SANUR": [115.2620, -8.6870], "KEL": [115.4744, -8.7508],
        "MANTA_NP": [115.5011, -8.7947], "JIM": [115.1650, -8.7900], "ULU": [115.0849, -8.8291],
        "GILI": [119.5700, -8.4500], "MANTA": [119.6350, -8.5450], "KALONG": [119.7200, -8.5300],
        "PINK": [119.4936, -8.6086], "LOHL": [119.4906, -8.5847], "PADAR": [119.5800, -8.6500],
        "RINCA": [119.7175, -8.6522],
    },
    "panels": [
        {
            "label": "① 总览 · 雅加达 → 巴厘 → 科摩多",
            "sub": "两段国内航班的真实跨度",
            "bbox": [-9.55, 105.6, -5.55, 120.6],
            "rings": "ne", "tol": 0.0085,
            "grat_lon": [108, 111, 114, 117, 120], "grat_lat": [-6, -7, -8, -9],
            "bar_km": 200,
            "stops": [
                {"name": "雅加达 CGK", "at": "CGK", "color": "jkt", "tag": "D1 · D14", "anchor": "start", "dx": 9, "dy": -6},
                {"name": "巴厘 DPS", "at": "DPS", "color": "ubu", "tag": "D2 · D13", "anchor": "end", "dx": -9, "dy": -6},
                {"name": "拉布安巴焦 LBJ", "at": "LBJ", "color": "kmd", "tag": "D8 · D12", "anchor": "end", "dx": -9, "dy": 16},
            ],
            "legs": [
                {"a": "CGK", "b": "DPS", "mode": "✈", "t": "2h", "w": 2.4, "off": -8, "frac": 0.5},
                {"a": "DPS", "b": "LBJ", "mode": "✈", "t": "1h", "w": 2.4, "off": -8, "frac": 0.52},
            ],
        },
        {
            "label": "② 巴厘岛 + 努沙佩尼达",
            "sub": "D2-D7 与 D12-D13 的全部陆上点位",
            "bbox": [-8.92, 114.40, -8.02, 115.76],
            "rings": "osm", "tol": 0.0009,
            "grat_lon": [114.5, 115.0, 115.5], "grat_lat": [-8.2, -8.5, -8.8],
            "bar_km": 20,
            "stops": [
                {"name": "DPS 机场", "at": "DPS", "color": "jkt", "anchor": "end", "dx": -12, "dy": -4, "r": 4},
                {"name": "乌布 Ubud", "at": "UBUD", "color": "ubu", "tag": "D2", "anchor": "start", "dx": 9, "dy": 4},
                {"name": "巴图尔火山 1717m", "at": "BATUR", "color": "ubu", "tag": "D3 日出", "anchor": "end", "dx": -9, "dy": -2},
                {"name": "图蓝本", "at": "TUL", "color": "div", "tag": "D4-6 潜水", "anchor": "start", "dx": 9, "dy": -2},
                {"name": "Amed", "at": "AMED", "color": "div", "anchor": "start", "dx": 8, "dy": 4, "r": 4},
                {"name": "Sanur", "at": "SANUR", "color": "pen", "tag": "D6-7", "anchor": "start", "dx": 10, "dy": -14},
                {"name": "Kelingking 精灵坠崖", "at": "KEL", "color": "pen", "tag": "D7", "anchor": "start", "dx": 9, "dy": -3},
                {"name": "Manta Point", "at": "MANTA_NP", "color": "pen", "anchor": "start", "dx": 8, "dy": 12, "r": 4},
                {"name": "金巴兰 Jimbaran", "at": "JIM", "color": "ulu", "tag": "D12", "anchor": "end", "dx": -12, "dy": 15},
                {"name": "乌鲁瓦图 Uluwatu", "at": "ULU", "color": "ulu", "tag": "D12 火舞", "anchor": "end", "dx": -10, "dy": 24},
            ],
            "legs": [
                {"a": "DPS", "b": "UBUD", "mode": "car", "t": "车1.5h", "off": -7, "frac": 0.55},
                {"a": "UBUD", "b": "BATUR", "mode": "car", "t": "车1.5h", "off": -7, "frac": 0.5},
                {"a": "BATUR", "b": "TUL", "mode": "car", "t": "车2h", "off": 15, "frac": 0.5},
                {"a": "TUL", "b": "SANUR", "mode": "car", "t": "车2.5h", "off": -7, "frac": 0.42},
                {"a": "SANUR", "b": "KEL", "mode": "boat", "t": "快艇45m+陆路", "sea": True, "off": 14, "frac": 0.5},
                {"a": "SANUR", "b": "JIM", "mode": "car", "t": "车1h", "nolabel": True},
                {"a": "JIM", "b": "ULU", "mode": "car", "t": "车30m", "nolabel": True},
            ],
            "notes": {
                "x": 16, "y": 300, "w": 232, "title": "南部短程（图上未标注）",
                "lines": ["Sanur → 金巴兰    16 km · 车 1h", "金巴兰 → 乌鲁瓦图  10 km · 车 30m"],
            },
        },
        {
            "label": "③ 科摩多国家公园",
            "sub": "D9-D11 船宿典型航线（点对点直线连接，非实际航迹）· 环线合计约 108 km",
            "bbox": [-8.79, 119.28, -8.35, 119.97],
            "rings": "osm", "tol": 0.00055,
            "grat_lon": [119.4, 119.6, 119.8], "grat_lat": [-8.4, -8.6],
            "bar_km": 10,
            "stops": [
                {"name": "拉布安巴焦 LBJ", "at": "LBJ", "color": "kmd", "tag": "D8 · D11-12", "anchor": "end", "dx": -9, "dy": -4},
                {"name": "Gili Lawa Darat", "at": "GILI", "color": "kmd", "anchor": "start", "dx": 8, "dy": 4, "r": 4},
                {"name": "Manta Point", "at": "MANTA", "color": "pen", "tag": "浮潜", "anchor": "start", "dx": 8, "dy": -9, "r": 4},
                {"name": "蝙蝠岛 Kalong", "at": "KALONG", "color": "ink2", "tag": "禁飞", "anchor": "start", "dx": 8, "dy": 14, "r": 4},
                {"name": "粉红沙滩", "at": "PINK", "color": "ulu", "anchor": "end", "dx": -8, "dy": 11, "r": 4},
                {"name": "Loh Liang 科摩多岛", "at": "LOHL", "color": "kmd", "tag": "看龙", "anchor": "end", "dx": -8, "dy": -4, "r": 4},
                {"name": "Padar 岛", "at": "PADAR", "color": "lava", "tag": "D10 日出", "anchor": "start", "dx": 8, "dy": 8},
                {"name": "Loh Buaya 林卡岛", "at": "RINCA", "color": "kmd", "tag": "看龙", "anchor": "start", "dx": 8, "dy": 4, "r": 4},
            ],
            "legs": [
                {"a": "LBJ", "b": "KALONG", "mode": "boat", "sea": True, "off": 13, "frac": 0.55, "brg": False},
                {"a": "KALONG", "b": "PADAR", "mode": "boat", "sea": True, "off": -7, "frac": 0.55, "brg": False},
                {"a": "PADAR", "b": "LOHL", "mode": "boat", "sea": True, "off": -7, "frac": 0.5, "brg": False},
                {"a": "LOHL", "b": "MANTA", "mode": "boat", "sea": True, "off": -7, "frac": 0.5, "brg": False},
                {"a": "MANTA", "b": "RINCA", "mode": "boat", "sea": True, "off": 13, "frac": 0.5, "brg": False},
                {"a": "RINCA", "b": "LBJ", "mode": "boat", "sea": True, "off": -8, "frac": 0.5, "brg": False},
            ],
        },
    ],
    "legend": [
        {"name": "✈ 航班", "color": "lava", "dash": "6 5"},
        {"name": "🚗 陆路", "color": "ink2", "dash": ""},
        {"name": "⛴ 船/快艇", "color": "deep", "dash": "3 4"},
    ],
    "credit": "岸线数据 OpenStreetMap / Natural Earth · 坐标实测投影",
    "check": [["CGK", "DPS"], ["DPS", "LBJ"], ["LBJ", "PADAR"]],
}
# ============================== DATA LAYER 结束 ==============================

# --data 可写的顶层键（subtitle 可选，随仓 DATA 未给）；引擎必需的颜色键（stops/legend 可另外引用任意自定义键）
DATA_KEYS = ('title', 'subtitle', 'colors', 'places', 'panels', 'legend', 'credit', 'check')
REQUIRED_COLORS = ('paper', 'card', 'ink', 'ink2', 'line', 'lava', 'deep', 'sea', 'sea2', 'land', 'coast')
GEO_FILES = {'osm': 'osm_coast.json', 'ne_land': 'ne_land.json', 'ne_islands': 'ne_islands.json'}

# 版式常量（引擎层）
W = 760
PAD = 22
PADL = 48
PW = W - PADL - PAD
TOP = 120     # 首个面板上沿（标题区高度）
GAP = 76      # 面板间距（含下一面板的标题两行）
FOOT = 92     # 末面板下方（含图例）

C = DATA['colors']   # 渲染时由 render() 按当前数据层重绑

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

# ---------- 数据加载（只在 main() 里调用，import 本模块无副作用） ----------
def load_osm(path):
    with open(path, encoding='utf-8') as f:
        d = json.load(f)
    ways = []
    for e in d['elements']:
        if e['type'] == 'way' and 'geometry' in e:
            ways.append([(g['lon'], g['lat']) for g in e['geometry']])
    return stitch(ways)

def load_ne(paths):
    polys = []
    for fn in paths:
        with open(fn, encoding='utf-8') as fh:
            d = json.load(fh)
        for f in d['features']:
            g = f['geometry']
            cs = [g['coordinates']] if g['type'] == 'Polygon' else g['coordinates']
            for poly in cs:
                polys.append([(p[0], p[1]) for p in poly[0]])
    return polys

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

def esc_attr(s):
    return esc(s).replace('"', '&quot;')

S = []
def add(s):
    S.append(s)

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
    # 经纬刻度（按半球标 E/W、N/S）
    for lo in grat_lon:
        px, _ = p.pt(lo, p.lat0)
        if p.x + 6 < px < p.x + p.w - 6:
            add('<text x="%.1f" y="%.1f" font-size="8" fill="%s" text-anchor="middle" '
                'font-family="ui-monospace,Menlo,monospace">%.1f°%s</text>'
                % (px, p.y + p.h + 11, C['ink2'], abs(lo), 'E' if lo >= 0 else 'W'))
    for la in grat_lat:
        _, py = p.pt(p.lon0, la)
        if p.y + 8 < py < p.y + p.h - 8:
            add('<text x="%.1f" y="%.1f" font-size="8" fill="%s" text-anchor="end" '
                'font-family="ui-monospace,Menlo,monospace">%.1f°%s</text>'
                % (p.x - 6, py + 3, C['ink2'], abs(la), 'N' if la >= 0 else 'S'))

# ---------- 数据层 → 渲染 ----------
_CN_NUM = {1: '一', 2: '两', 3: '三', 4: '四', 5: '五', 6: '六', 7: '七', 8: '八', 9: '九'}
_FLIGHT_MODES = ('✈', 'flight', 'air', 'plane')

def _fail(msg):
    raise SystemExit('🔴 数据层错误：' + msg)

def _xy(ref, places, where):
    """地名键 或 [lon, lat] → (lon, lat)"""
    if isinstance(ref, str):
        if ref not in places:
            _fail('%s 引用了未定义的地名键 %r（请在 places 里定义）' % (where, ref))
        ref = places[ref]
    try:
        lon, lat = float(ref[0]), float(ref[1])
    except Exception:
        _fail('%s 的坐标应为地名键或 [lon, lat]，得到 %r' % (where, ref))
    if not (-180 <= lon <= 180 and -85 <= lat <= 85):
        _fail('%s 坐标越界（lon %s, lat %s；注意顺序是 [lon, lat]，Web Mercator 纬度须在 ±85° 内）' % (where, lon, lat))
    return (lon, lat)

def _stop(d, places, colors, where):
    if 'at' in d:
        lon, lat = _xy(d['at'], places, where)
    else:
        lon, lat = _xy([d.get('lon'), d.get('lat')], places, where)
    col = d.get('color', 'ink')
    if col not in colors:
        _fail('%s 的 color %r 不在 colors 里' % (where, col))
    return dict(n=str(d.get('name', '')), lon=lon, lat=lat, c=colors[col], tag=str(d.get('tag', '')),
                an=d.get('anchor', 'start'), dx=d.get('dx', 8), dy=d.get('dy', 4), r=d.get('r', 5),
                sm=bool(d.get('small', False)))

def _leg(d, places, where):
    lg = dict(d)
    lg['a'] = _xy(d.get('a'), places, where + ' 的 a')
    lg['b'] = _xy(d.get('b'), places, where + ' 的 b')
    mode = str(d.get('mode', 'car'))
    lg['mode'] = '✈' if mode in _FLIGHT_MODES else mode
    return lg

def merge_data(base, override):
    """顶层键浅合并；colors 按键合并（只需写自己新增/改动的颜色）"""
    if not isinstance(override, dict):
        _fail('--data 顶层必须是 JSON 对象')
    out = dict(base)
    unknown = [k for k in override if k not in DATA_KEYS]
    if unknown:
        print('⚠️ --data 含未知顶层键，将被忽略：%s（可用：%s）' % (', '.join(unknown), ', '.join(DATA_KEYS)),
              file=sys.stderr)
    for k, v in override.items():
        if k == 'colors' and isinstance(v, dict):
            merged = dict(base.get('colors', {}))
            merged.update(v)
            out['colors'] = merged
        elif k in DATA_KEYS:
            out[k] = v
    return out

def validate_data(data):
    colors = data.get('colors')
    if not isinstance(colors, dict):
        _fail('colors 必须是对象')
    missing = [k for k in REQUIRED_COLORS if k not in colors]
    if missing:
        _fail('colors 缺少引擎必需键：%s' % ', '.join(missing))
    places = data.get('places')
    if not isinstance(places, dict):
        _fail('places 必须是对象 {地名键: [lon, lat]}')
    panels = data.get('panels')
    if not isinstance(panels, list) or not panels:
        _fail('panels 必须是非空列表')
    for i, pd in enumerate(panels):
        where = 'panels[%d]' % i
        if not isinstance(pd, dict):
            _fail(where + ' 必须是对象')
        bbox = pd.get('bbox')
        try:
            s, w, n, e = [float(x) for x in bbox]
        except Exception:
            _fail(where + ' 的 bbox 必须是 [south, west, north, east] 四个数')
        if not (-85 <= s < n <= 85 and -180 <= w < e <= 180):
            _fail(where + ' 的 bbox 需满足 -85 ≤ south < north ≤ 85、-180 ≤ west < east ≤ 180'
                  '（顺序：south, west, north, east；得到 %r）' % (bbox,))
        if pd.get('rings', 'ne') not in ('ne', 'osm'):
            _fail(where + " 的 rings 只能是 'ne' 或 'osm'")
        for j, st in enumerate(pd.get('stops', []) or []):
            _stop(st, places, colors, '%s.stops[%d]' % (where, j))
        for j, lg in enumerate(pd.get('legs', []) or []):
            _leg(lg, places, '%s.legs[%d]' % (where, j))
        notes = pd.get('notes')
        if notes and not all(k in notes for k in ('x', 'y', 'w', 'title', 'lines')):
            _fail(where + ' 的 notes 需含 x, y, w, title, lines')
    for j, it in enumerate(data.get('legend', []) or []):
        if it.get('color', 'ink') not in colors:
            _fail('legend[%d] 的 color %r 不在 colors 里' % (j, it.get('color')))
    for j, pair in enumerate(data.get('check', []) or []):
        if not (isinstance(pair, (list, tuple)) and len(pair) == 2):
            _fail('check[%d] 应为 [地名键A, 地名键B]' % j)
        _xy(pair[0], places, 'check[%d]' % j); _xy(pair[1], places, 'check[%d]' % j)

def suggest_bbox(data, kinds=('osm',)):
    """给 fetch_coastline 的建议 bbox：优先取用 OSM 岸线的面板并集，否则全部面板并集"""
    sel = [p for p in data['panels'] if p.get('rings', 'ne') in kinds] or data['panels']
    bb = [float(x) for x in sel[0]['bbox']]
    for p in sel[1:]:
        s, w, n, e = [float(x) for x in p['bbox']]
        bb = [min(bb[0], s), min(bb[1], w), max(bb[2], n), max(bb[3], e)]
    return ','.join(('%.4f' % v).rstrip('0').rstrip('.') for v in bb)

def render(data, rings_by_kind):
    """data: 校验过的数据层；rings_by_kind: {'ne': [...], 'osm': [...]}（--no-coast 时 osm 缺省为 ne）"""
    global C
    C = data['colors']
    del S[:]
    places = data['places']

    panels = []
    y = TOP
    for i, pd in enumerate(data['panels']):
        s, w, n, e = [float(x) for x in pd['bbox']]
        kind = pd.get('rings', 'ne')
        p = Panel(PADL, y, PW, w, e, s, n, rings_by_kind[kind], float(pd.get('tol', 0.001)),
                  str(pd.get('label', '')), str(pd.get('sub', '')))
        panels.append(p)
        y = p.y + p.h + GAP
    H = panels[-1].y + panels[-1].h + FOOT

    title = str(data.get('title', ''))
    add('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="100%%" '
        'font-family="-apple-system,PingFang SC,Noto Sans CJK SC,Microsoft YaHei,sans-serif" '
        'role="img" aria-label="%s">' % (W, H, esc_attr(title)))
    add('<defs>')
    for i, p in enumerate(panels):
        add('<clipPath id="cp%d"><rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="7"/></clipPath>'
            % (i, p.x, p.y, p.w, p.h))
    add('<marker id="arw" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5.5" markerHeight="5.5" '
        'orient="auto"><path d="M0,1 L9,5 L0,9 z" fill="%s"/></marker>' % C['lava'])
    add('<marker id="arwb" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" '
        'orient="auto"><path d="M0,1 L9,5 L0,9 z" fill="%s"/></marker>' % C['deep'])
    add('</defs>')
    add('<rect width="%d" height="%d" fill="%s"/>' % (W, H, C['paper']))

    # 标题
    add('<text x="%d" y="38" font-size="20" font-weight="800" fill="%s">%s</text>' % (PAD, C['ink'], esc(title)))
    sub = data.get('subtitle')
    if sub:
        lines = [esc(str(t)) for t in (sub if isinstance(sub, list) else [sub])][:2]
    else:
        n = len(panels)
        scale_note = ('每幅图内部统一比例尺（%s幅图比例尺不同，各自标注）' % _CN_NUM.get(n, str(n))
                      if n > 1 else '全图统一比例尺（见图内标注）')
        lines = ['Web Mercator 投影 · 图上方位角=真实方位角 · ' + scale_note,
                 '标注的公里数均为两点间<tspan font-weight="700">直线距离</tspan>'
                 '（按经纬度实算），陆路实际车程更长，「·」后为行程用时']
    for i, ln in enumerate(lines):
        add('<text x="%d" y="%d" font-size="%s" fill="%s">%s</text>'
            % (PAD, (58, 75)[i], ('11.5', '11')[i], C['ink2'], ln))

    for i, (p, pd) in enumerate(zip(panels, data['panels'])):
        where = 'panels[%d]' % i
        stops = [_stop(s, places, C, where) for s in (pd.get('stops') or [])]
        legs = [_leg(l, places, where) for l in (pd.get('legs') or [])]
        draw_panel(p, i, stops, legs, pd.get('grat_lon') or [], pd.get('grat_lat') or [],
                   pd.get('bar_km', 10), notes=pd.get('notes'))

    # 图例
    ly = H - 46
    add('<rect x="%d" y="%.0f" width="%d" height="34" rx="7" fill="%s" stroke="%s"/>'
        % (PADL, ly - 22, PW, C['card'], C['line']))
    lx = PADL + 16
    for it in data.get('legend') or []:
        name, col, dash = str(it.get('name', '')), C[it.get('color', 'ink')], str(it.get('dash', ''))
        add('<line x1="%.0f" y1="%.0f" x2="%.0f" y2="%.0f" stroke="%s" stroke-width="2.4" '
            'stroke-dasharray="%s" stroke-linecap="round"/>' % (lx, ly - 4, lx + 26, ly - 4, col, dash))
        add('<text x="%.0f" y="%.0f" font-size="11" fill="%s">%s</text>' % (lx + 32, ly, C['ink'], esc(name)))
        lx += 118
    if data.get('credit'):
        add('<text x="%d" y="%.0f" font-size="10" fill="%s" text-anchor="end">%s</text>'
            % (W - PAD - 8, ly, C['ink2'], esc(str(data['credit']))))
    add('</svg>')
    return '\n'.join(S), H

# ---------- CLI ----------
def default_geo_dir():
    return os.environ.get('TRAVEL_PLANNER_GEO_DIR') or tempfile.gettempdir()

def main(argv=None):
    ap = argparse.ArgumentParser(
        description='行程等比例地图生成器（纯标准库 SVG）。先跑 fetch_coastline.py 取地理数据。')
    ap.add_argument('--geo-dir', default=default_geo_dir(),
                    help='地理数据目录（osm_coast.json / ne_land.json / ne_islands.json）；'
                         '缺省 $TRAVEL_PLANNER_GEO_DIR 或系统临时目录')
    ap.add_argument('--out', default='map.svg', help='输出 SVG 路径（缺省 ./map.svg）')
    ap.add_argument('--no-coast', action='store_true',
                    help='不读 osm_coast.json：只画 Natural Earth 陆块 + 路线（内陆目的地）')
    ap.add_argument('--data', metavar='FILE', help='JSON 数据层，覆盖内置 DATA（schema 见脚本头部）')
    ap.add_argument('--dump-data', metavar='FILE', help='把当前生效的数据层导出为 JSON 后退出（新目的地模板）')
    a = ap.parse_args(argv)

    data = DATA
    if a.data:
        try:
            with open(a.data, encoding='utf-8') as f:
                override = json.load(f)
        except OSError as e:
            raise SystemExit('🔴 读不到 --data 文件：%s（%s）' % (a.data, e))
        except ValueError as e:
            raise SystemExit('🔴 --data 不是合法 JSON：%s（%s）' % (a.data, e))
        data = merge_data(DATA, override)
    validate_data(data)

    if a.dump_data:
        d = os.path.dirname(os.path.abspath(a.dump_data))
        os.makedirs(d, exist_ok=True)
        with open(a.dump_data, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print('已导出数据层模板：%s' % os.path.abspath(a.dump_data))
        return 0

    # 需要哪些地理文件：按面板声明的 rings 决定；--no-coast 把 osm 降为 ne
    geo = os.path.abspath(a.geo_dir)
    kinds = {pd.get('rings', 'ne') for pd in data['panels']}
    if a.no_coast and 'osm' in kinds:
        print('ℹ️ --no-coast：要求 OSM 岸线的面板改用 Natural Earth 陆块', file=sys.stderr)
        kinds = (kinds - {'osm'}) | {'ne'}
    need_osm = 'osm' in kinds
    need_ne = 'ne' in kinds
    paths = {k: os.path.join(geo, v) for k, v in GEO_FILES.items()}
    missing = []
    if need_osm and not os.path.isfile(paths['osm']):
        missing.append(paths['osm'])
    if need_ne and not os.path.isfile(paths['ne_land']):
        missing.append(paths['ne_land'])
    if missing:
        here = os.path.dirname(os.path.abspath(__file__))
        fetch = os.path.join(here, 'fetch_coastline.py')
        if need_osm:
            cmd = 'python3 %s --bbox %s --out %s' % (fetch, suggest_bbox(data), geo)
            hint = '内陆目的地：改用 fetch_coastline.py --skip-osm，再给 make_map.py 加 --no-coast'
        else:
            cmd = 'python3 %s --skip-osm --out %s' % (fetch, geo)
            hint = '（Natural Earth 是全球文件，不需要 bbox）'
        raise SystemExit('🔴 缺少地理数据文件：\n   ' + '\n   '.join(missing) +
                         '\n   先取数：' + cmd + '\n   ' + hint)

    rings = {}
    if need_osm:
        rings['osm'] = load_osm(paths['osm'])
    if need_ne:
        ne_paths = [paths['ne_land']]
        if os.path.isfile(paths['ne_islands']):
            ne_paths.append(paths['ne_islands'])
        else:
            print('ℹ️ 无 %s，跳过小岛图层' % paths['ne_islands'], file=sys.stderr)
        rings['ne'] = load_ne(ne_paths)
    if a.no_coast:
        rings.setdefault('osm', rings.get('ne', []))

    svg, H = render(data, rings)
    out = os.path.abspath(a.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        f.write(svg)
    print('写出 %s  %.1f KB  viewBox %dx%d' % (out, len(svg) / 1024, W, H))
    checks = []
    for pa, pb in data.get('check') or []:
        A, B = _xy(pa, data['places'], 'check'), _xy(pb, data['places'], 'check')
        checks.append('%s→%s %.0f km 方位%.0f°' % (pa, pb, haversine(A, B), bearing(A, B)))
    if checks:
        print('校验：' + ' | '.join(checks))
    return 0


if __name__ == '__main__':
    sys.exit(main())
