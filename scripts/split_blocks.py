import os
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 v2 攻略拆成多个独立 HTML 块，供逐块嵌入飞书文档（每块可单独评论）"""
import io, os, re

SRC = '印尼潜水攻略-v2.html'
OUT = '_trip/feishu_blocks'
os.makedirs(OUT, exist_ok=True)
L = io.open(SRC, encoding='utf-8').read().split('\n')          # 1-based 用 L[i-1]

def seg(a, b):
    return '\n'.join(L[a - 1:b])

def line_of(pat, start=1):
    """按内容定位行号（1-based），避免硬编码行号在源文件改动后串位"""
    rx = re.compile(pat)
    for i in range(start, len(L) + 1):
        if rx.search(L[i - 1]):
            return i
    raise AssertionError('定位失败: ' + pat)

def section(sid):
    a = line_of(r'<section id="%s"' % sid)
    b = line_of(r'</section>', a)
    return a, b

CSS_A, CSS_B = line_of(r'<style>') + 1, line_of(r'</style>') - 1
CSS = seg(CSS_A, CSS_B)
HERO = seg(line_of(r'<header class="hero">'), line_of(r'^</header>'))
SEC = {k: section(k) for k in ('glance', 'nofly', 'map', 'prep', 'food', 'budget', 'safety')}

# 取日卡：从 <article ... id="dN"> 到其 </article>
def article(day):
    st = None
    for i, ln in enumerate(L, 1):
        if 'id="%s"' % day in ln and '<article class="day' in ln:
            st = i; break
    assert st, day
    for j in range(st, len(L) + 1):
        if L[j - 1].strip() == '</article>':
            return seg(st, j)
    raise AssertionError(day)

# 预订清单的 localStorage 脚本（行前块要带上）
scripts = re.findall(r'<script>.*?</script>', '\n'.join(L), re.S)
BOOK_JS = next((s for s in scripts if 'indo2026-booking' in s), '')
DECK_JS = next((s for s in scripts if 'deck' in s and 'indo2026' not in s), '')

# 「一屏一天」总览：取 days 段开头（含 sh 标题 + slead + deckwrap），去掉跳转按钮
_d0 = line_of(r'<section id="days"')
_d1 = line_of(r'<div class="tl">', _d0) - 1
_days_head = seg(_d0, _d1)
_days_head = re.sub(r'<button class="dcgo"[^>]*>.*?</button>', '', _days_head)
_days_head = re.sub(r'<div class="sh"><em>0?4</em>', '<div class="sh"><em>04</em>', _days_head)
DECK_BLOCK = _days_head + '</div></section>'

# 地图图片 URL 由环境变量 TRIP_MAP_IMG_URL 提供（本脚本是模板参考，section-id/结构耦合
# 原始攻略，换攻略需按新模板改；此处仅示意"地图块"外壳）。缺省用占位域名。
_MAP_URL = os.environ.get('TRIP_MAP_IMG_URL', 'https://example.invalid/trip-map.svg')
MAP_IMG = ('<div class="mapbox"><div class="mapscroll">'
           '<img src="%s" alt="行程等比例地图" '
           'style="display:block;width:100%%;height:auto">'
           '</div><p class="maphint">三幅图各自独立比例尺 · 岸线取自 OpenStreetMap / Natural Earth · '
           '<a href="%s" target="_blank" rel="noopener" '
           'style="color:var(--deep);font-weight:700">打开大图 ↗</a></p></div>') % (_MAP_URL, _MAP_URL)

def page(title, body, extra_js=''):
    return ('<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="UTF-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            '<title>%s</title>\n<style>\n%s\n'
            'body{padding:14px 0 18px}\n'
            '.blk{max-width:680px;margin:0 auto}\n'
            '.blktag{font-family:ui-monospace,"SF Mono",Menlo,monospace;font-size:10px;'
            'letter-spacing:.16em;color:var(--ink2);padding:0 16px 6px}\n'
            'section{padding:0}\n'
            '</style>\n</head>\n<body>\n<div class="blk">\n%s\n</div>\n%s\n</body>\n</html>'
            % (title, CSS, body, extra_js))

def daysec(inner, tag):
    return ('<p class="blktag">%s</p><section><div class="wrap"><div class="tl">%s</div></div></section>'
            % (tag, inner))

MAPSEC = re.sub(r'<div class="mapbox">.*?</div>\s*</div>\s*</section>',
                MAP_IMG + '</div></section>', seg(*SEC['map']), flags=re.S)

BLOCKS = [
    ('01-封面与速览', '印尼行程 · 封面与速览', HERO + seg(*SEC['glance'])),
    ('02-安全时间轴', '印尼行程 · 安全时间轴（禁飞铁律）', seg(*SEC['nofly'])),
    ('03-等比例地图', '印尼行程 · 等比例地图', MAPSEC),
    ('04-逐日行程总览', '印尼行程 · 逐日行程总览（一屏一天）', DECK_BLOCK, DECK_JS),
    ('05-D1-D2-抵达与乌布', 'D1-D2 · 抵达雅加达 + 乌布',
     daysec(article('d1') + '<div class="gap"></div>' + article('d2'), 'DAY 1-2')),
    ('06-D3-巴图尔火山', 'D3 · 巴图尔火山日出',
     daysec(article('d3'), 'DAY 3')),
    ('07-D4-D6-图蓝本潜水', 'D4-D6 · 图蓝本潜水三日',
     daysec(article('d4'), 'DAY 4-6')),
    ('08-D7-佩尼达', 'D7 · 佩尼达精灵坠崖',
     daysec(article('d7'), 'DAY 7')),
    ('09-D8-拉布安巴焦', 'D8 · 拉布安巴焦',
     daysec(article('d8'), 'DAY 8')),
    ('10-D9-D11-科摩多船宿', 'D9-D11 · 科摩多船宿',
     daysec(article('d9'), 'DAY 9-11')),
    ('11-D12-乌鲁瓦图', 'D12 · 乌鲁瓦图火舞与金巴兰',
     daysec(article('d12'), 'DAY 12')),
    ('12-D13-D14-收尾回国', 'D13-D14 · 海滩收尾与回国',
     daysec(article('d13') + '<div class="gap"></div>' + article('d14'), 'DAY 13-14')),
    ('13-出发前与住宿', '印尼行程 · 出发前清单与住宿', seg(*SEC['prep']), BOOK_JS),
    ('14-美食', '印尼行程 · 美食速查', seg(*SEC['food'])),
    ('15-预算', '印尼行程 · 预算', seg(*SEC['budget'])),
    ('16-救命卡', '印尼行程 · 救命卡', seg(*SEC['safety'])),
]

man = []
for item in BLOCKS:
    name, title, body = item[0], item[1], item[2]
    js = item[3] if len(item) > 3 else ''
    html = page(title, body, js)
    p = os.path.join(OUT, name + '.html')
    io.open(p, 'w', encoding='utf-8').write(html)
    kb = len(html.encode()) / 1024
    man.append((name, title, kb))
    print('%-24s %6.1f KB  %s' % (name, kb, title))
io.open('_trip/blocks_manifest.txt', 'w', encoding='utf-8').write(
    '\n'.join('%s\t%s' % (n, t) for n, t, _ in man))
print('\n共 %d 块，最大 %.1f KB' % (len(man), max(k for _, _, k in man)))
