#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给住宿清单每家酒店附预订链接（官网 + 携程 + Booking），并给每个地区加 Airbnb 搜索入口。

安全：hotels.json 的字段来自 web 调研（不可信来源）。所有文本字段拼进 HTML 前必须
HTML 转义（防持久型 XSS）；official URL 只允许 http/https 协议（防 javascript: 注入）。
携程 / Booking / Airbnb 只构造**搜索页** URL（关键词经 urllib.parse.quote），从不编造酒店 id 或深链。

用法：
  python3 add_booking_links.py --src <攻略.html> --data <hotels.json>                # 就地注入
  python3 add_booking_links.py --src <攻略.html> --data <hotels.json> --out <新文件>  # 另存，不动源文件

hotels.json（数组，每项对应一张住宿卡）：
  [{"place": "乌布",                                  # 住宿卡标题，须与 HTML 里
                                                      #   <div class="stay …"><div class="stay-h"><b>乌布</b> 的名字一致
    "area": "Ubud", "airbnb": "Ubud--Indonesia",      # Airbnb 展示名 / 搜索 URL 片段
    "hotels": [{"tier": "省", "name": "Sri Ratih Cottages", "price": "¥420-530",
                "official": "https://…",              # 可选；只放行 http/https
                "query": "Sri Ratih Cottages Ubud",   # 可选；携程/Booking 搜索词，缺省用 name
                "note": "认准大路边"}]}]              # 可选

行为：
  · 住宿卡匹配容忍任意空白/换行——压缩页和 prettier 格式化页（如 references/examples/indonesia-v2.html）都能跑；
    注入点 = 该卡自身的闭合 </div> 之前（按 <div> 配对计数定位，卡内已有嵌套块也不会插错层）
  · 样式插到第一个 </style> 之前；没有 <style> 就在 </head> 前新建；再没有就放 <body> 开头。
    样式带标记，重复运行只保留一份；页面已自带 .bkl 规则时也不再插
  · 同一张卡再次运行会**替换**上一次由本脚本注入的链接块（不追加、不重复）
  · 任一地区匹配不到住宿卡 → stderr「未匹配住宿卡：<名>」，退出码 1，**不写文件**
"""
import argparse
import html
import io
import json
import re
import sys
import urllib.parse

CSS_MARKER = '/* add_booking_links.py: booking-link styles */'
BLOCK_START = '<!--bkl:auto:start-->'
BLOCK_END = '<!--bkl:auto:end-->'


def esc(s):
    """任何来自数据文件的文本拼进 HTML 前必经此转义。"""
    return html.escape(str(s), quote=True)


def safe_url(u):
    """official URL 白名单：只放行 http/https，其余（javascript:/data: 等）丢弃。"""
    u = str(u or '').strip()
    return u if re.match(r'^https?://', u, re.I) else ''


def ctrip(q):
    return 'https://hotels.ctrip.com/hotels/list?keyword=' + urllib.parse.quote(q)


def booking(q):
    return 'https://www.booking.com/searchresults.zh-cn.html?ss=' + urllib.parse.quote(q)


def airbnb(area):
    return 'https://www.airbnb.cn/s/' + urllib.parse.quote(area) + '/homes'


# 设计变量（--line/--ink2/--deep/--card/--lava/--loc）来自攻略页自身的设计系统；页面没定义时用回退色，链接照样可用。
CSS = CSS_MARKER + '''
.bkl{margin-top:9px;border-top:1px dashed var(--line,#d8d3c8);padding-top:8px;display:flex;flex-direction:column;gap:6px}
.bkl-row{display:flex;flex-wrap:wrap;align-items:baseline;gap:6px;font-size:12.5px}
.bkl-row>b{font-weight:700}
.bkl-row .tier{font-family:ui-monospace,"SF Mono",Menlo,monospace;font-size:9.5px;color:#fff;background:var(--loc,#8B8578);border-radius:4px;padding:1px 5px}
.bkl-row .pr{color:var(--ink2,#6b665c);font-size:11.5px;margin-right:2px}
.bkl a{font-size:11.5px;border:1px solid var(--line,#d8d3c8);border-radius:5px;padding:2px 7px;color:var(--deep,#2b2a26);background:var(--card,#fff);white-space:nowrap;text-decoration:none}
.bkl a:hover{border-color:var(--deep,#2b2a26)}
.bkl a.off{color:var(--lava,#b8432f);font-weight:700}
.bkl-foot{font-size:11px;color:var(--ink2,#6b665c);margin-top:2px}
.bkl-row .nt{flex:1 0 100%;font-size:11px;color:var(--lava,#b8432f);margin-top:1px}
'''


def build_rows(entry):
    out = ['<div class="bkl">']
    for h in entry['hotels']:
        name = h['name']
        links = []
        off = safe_url(h.get('official'))        # 只放行 http/https
        if off:
            links.append('<a class="off" href="%s" target="_blank" rel="noopener">官网 ↗</a>' % esc(off))
        q = h.get('query') or name               # ctrip/booking 内部已 urllib.parse.quote，URL 安全
        links.append('<a href="%s" target="_blank" rel="noopener">携程</a>' % ctrip(q))
        links.append('<a href="%s" target="_blank" rel="noopener">Booking</a>' % booking(q))
        note = ('<span class="nt">%s</span>' % esc(h['note'])) if h.get('note') else ''
        out.append('<div class="bkl-row"><span class="tier">%s</span><b>%s</b>'
                   '<span class="pr">%s</span>%s%s</div>'
                   % (esc(h['tier']), esc(name), esc(h['price']), ''.join(links), note))
    out.append('<p class="bkl-foot">整套民宿/别墅可另看 '
               '<a href="%s" target="_blank" rel="noopener">Airbnb·%s</a>'
               '　官网直订常含早或可免费改期，比价后再定。</p>' % (airbnb(entry['airbnb']), esc(entry['area'])))
    out.append('</div>')
    return ''.join(out)


def insert_css(s):
    """样式插到第一个 </style> 前；无 <style> 则在 </head> 前新建；再无则放 <body> 开头。
    返回 (新文本, 是否插入)。幂等：已有标记或页面自带 .bkl 规则时不再插。"""
    if CSS_MARKER in s or re.search(r'\.bkl\s*\{', s):
        return s, False
    m = re.search(r'</style\s*>', s, re.I)
    if m:
        return s[:m.start()] + CSS + s[m.start():], True
    block = '<style>\n' + CSS + '</style>\n'
    m = re.search(r'</head\s*>', s, re.I)
    if m:
        return s[:m.start()] + block + s[m.start():], True
    m = re.search(r'<body\b[^>]*>', s, re.I)
    if m:
        return s[:m.end()] + '\n' + block + s[m.end():], True
    return block + s, True


def _name_pattern(place):
    """住宿卡标题的正则：标题内空白折叠成 \\s+（容忍 prettier 换行），并同时接受 HTML 转义形式（& → &amp;）。"""
    forms = []
    for f in (place, html.escape(place, quote=False)):
        if f.split() and f not in forms:
            forms.append(f)
    return '(?:%s)' % '|'.join(r'\s+'.join(re.escape(w) for w in f.split()) for f in forms)


def find_card(s, place):
    """定位名为 place 的住宿卡。返回 (卡起点, 卡闭合 </div> 的位置)；找不到返回 None。

    结构：<div class="stay …"> → <div class="stay-h"> → <b>NAME</b>，标签之间允许任意空白/换行。
    卡的结束位置按 <div>/</div> 配对计数得到，卡内已有嵌套 div（如上次注入的链接块）也不会误判。
    """
    if not place.split():
        return None
    head = re.compile(
        r'<div\s+class="stay(?:\s[^"]*)?"[^>]*>\s*<div\s+class="stay-h"[^>]*>\s*<b\b[^>]*>\s*%s\s*</b\s*>'
        % _name_pattern(place), re.S)
    m = head.search(s)
    if not m:
        return None
    depth = 0
    for t in re.finditer(r'<div\b|</div\s*>', s[m.start():]):
        depth += 1 if t.group().startswith('<div') else -1
        if depth == 0:
            return m.start(), m.start() + t.start()
    return None


def inject(s, entry):
    """把 entry 的链接块注入对应住宿卡末尾（闭合 </div> 之前）。已有本脚本注入的块则替换。找不到卡返回 None。"""
    found = find_card(s, entry['place'])
    if not found:
        return None
    start, close = found
    card = re.sub(re.escape(BLOCK_START) + r'.*?' + re.escape(BLOCK_END) + r'\s*', '', s[start:close], flags=re.S)
    return s[:start] + card + BLOCK_START + build_rows(entry) + BLOCK_END + s[close:]


def validate(i, entry):
    """hotels.json 结构检查；返回错误信息或 None。"""
    if not isinstance(entry, dict):
        return 'hotels.json 第 %d 项不是对象' % (i + 1)
    for k in ('place', 'area', 'airbnb', 'hotels'):
        if k not in entry:
            return 'hotels.json 第 %d 项缺字段 %s' % (i + 1, k)
    if not isinstance(entry['hotels'], list):
        return 'hotels.json 第 %d 项 hotels 须是数组' % (i + 1)
    for j, h in enumerate(entry['hotels']):
        for k in ('tier', 'name', 'price'):
            if not isinstance(h, dict) or k not in h:
                return 'hotels.json 第 %d 项 hotels[%d] 缺字段 %s' % (i + 1, j, k)
    return None


def fail(msg):
    sys.stderr.write('🔴 %s\n' % msg)
    return 1


def main():
    ap = argparse.ArgumentParser(
        description='给攻略 HTML 的住宿卡注入预订链接（携程/Booking/Airbnb 搜索页 + 可选官网）',
        epilog='hotels.json 格式与匹配规则见脚本顶部 docstring。退出码：0 成功；1 读取失败 / 数据缺字段 / 未匹配住宿卡（不写文件）。')
    ap.add_argument('--src', required=True, help='攻略 HTML 文件（不带 --out 时就地注入）')
    ap.add_argument('--data', required=True, help='hotels.json（数组，含 place/area/airbnb/hotels 字段）')
    ap.add_argument('--out', default=None, help='另存到此文件，不修改 --src')
    a = ap.parse_args()

    try:
        with io.open(a.data, encoding='utf-8') as f:
            data = json.load(f)
        with io.open(a.src, encoding='utf-8') as f:
            s = f.read()
    except (OSError, ValueError) as e:
        return fail('读取失败：%s' % e)
    if not isinstance(data, list):
        return fail('hotels.json 顶层须是数组（每项一个地区）')

    s, css_added = insert_css(s)
    missing = []
    n = 0
    for i, entry in enumerate(data):
        err = validate(i, entry)
        if err:
            return fail(err)
        r = inject(s, entry)
        if r is None:
            missing.append(str(entry['place']))
            continue
        s = r
        n += 1
    if missing:
        for p in missing:
            sys.stderr.write('🔴 未匹配住宿卡：%s\n' % p)
        sys.stderr.write('   住宿卡须形如 <div class="stay …"><div class="stay-h"><b>名称</b>…，'
                         '名称须与 hotels.json 的 place 一致（空白/换行不限）。未写入文件。\n')
        return 1

    out = a.out or a.src
    try:
        with io.open(out, 'w', encoding='utf-8') as f:
            f.write(s)
    except OSError as e:
        return fail('写入失败：%s' % e)
    print('已为 %d 个地区注入预订链接（样式%s），页面 %.0f KB → %s'
          % (n, '已插入' if css_added else '已存在，未重复插入', len(s.encode('utf-8')) / 1024, out))
    return 0


if __name__ == '__main__':
    sys.exit(main())
