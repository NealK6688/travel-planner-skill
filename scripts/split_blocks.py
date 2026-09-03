#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把长滚动单页攻略拆成多个自带完整 <style> 的独立 HTML 块，供逐块嵌入飞书文档（每块可单独评论）。

用法：
  python3 split_blocks.py --src 攻略.html --out blocks/ [--map-url https://…/map.svg]

  --src      长单页 HTML（如 references/examples/indonesia-v2.html）
  --out      输出目录（自动创建）：NN-名称.html × N，外加 blocks_manifest.txt（名称<TAB>标题，供 build_feishu_doc 排序）
  --map-url  地图图片 URL，替换地图块里的 <img src>；也可用环境变量 TRIP_MAP_IMG_URL；
             缺省是占位地址 https://example.invalid/trip-map.svg（发布前务必换成真实地址）

⚠️ 本脚本是**模板**，不是通用拆分器：下方 SECTION_IDS / build_blocks() 里的分块清单按随仓印尼范例的
section id（glance / nofly / map / days / prep / food / budget / safety）和 <article class="day…" id="dN"> 结构写死。
换一份攻略页面，需按新页面的 id 与日期分组改这两处（定位靠内容正则而非行号，页面内部增删行不影响）。
定位失败会报错指出是哪个 id，不会静默输出残缺块。
"""
import argparse
import os
import re
import sys

MAP_URL_DEFAULT = 'https://example.invalid/trip-map.svg'
# ---- 模板段 ①：按页面改 —— 需要整段搬走的 <section id="…"> ----
SECTION_IDS = ('glance', 'nofly', 'map', 'prep', 'food', 'budget', 'safety')


class Source:
    """按内容定位行号（1-based），避免硬编码行号在源文件改动后串位"""

    def __init__(self, text):
        self.L = text.split('\n')

    def seg(self, a, b):
        return '\n'.join(self.L[a - 1:b])

    def line_of(self, pat, start=1):
        rx = re.compile(pat)
        for i in range(start, len(self.L) + 1):
            if rx.search(self.L[i - 1]):
                return i
        raise SystemExit('🔴 定位失败：%s —— 本脚本的分块清单是按随仓范例写的模板，换页面请改 SECTION_IDS / build_blocks()' % pat)

    def section(self, sid):
        a = self.line_of(r'<section id="%s"' % sid)
        b = self.line_of(r'</section>', a)
        return a, b

    def article(self, day):
        """取日卡：从 <article class="day…" id="dN"> 到其 </article>"""
        st = None
        for i, ln in enumerate(self.L, 1):
            if 'id="%s"' % day in ln and '<article class="day' in ln:
                st = i
                break
        if not st:
            raise SystemExit('🔴 定位失败：<article class="day…" id="%s"> —— 换页面请改 build_blocks() 的日期分组' % day)
        for j in range(st, len(self.L) + 1):
            if self.L[j - 1].strip() == '</article>':
                return self.seg(st, j)
        raise SystemExit('🔴 定位失败：id="%s" 的 </article> 没找到' % day)


def page(title, css, body, extra_js=''):
    return ('<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="UTF-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            '<title>%s</title>\n<style>\n%s\n'
            'body{padding:14px 0 18px}\n'
            '.blk{max-width:680px;margin:0 auto}\n'
            '.blktag{font-family:ui-monospace,"SF Mono",Menlo,monospace;font-size:10px;'
            'letter-spacing:.16em;color:var(--ink2);padding:0 16px 6px}\n'
            'section{padding:0}\n'
            '</style>\n</head>\n<body>\n<div class="blk">\n%s\n</div>\n%s\n</body>\n</html>'
            % (title, css, body, extra_js))


def daysec(inner, tag):
    return ('<p class="blktag">%s</p><section><div class="wrap"><div class="tl">%s</div></div></section>'
            % (tag, inner))


def build_blocks(src, map_url):
    """---- 模板段 ②：按页面改 —— 返回 [(文件名, 标题, 正文 HTML[, 附带 <script>])] ----"""
    text = '\n'.join(src.L)
    h0 = src.line_of(r'<header class="hero">')
    hero = src.seg(h0, src.line_of(r'^\s*</header>\s*$', h0))   # 从 hero 起找，避开日卡里的 <header>
    sec = {k: src.section(k) for k in SECTION_IDS}

    # 预订清单的 localStorage 脚本（行前块要带上）；范例里若已脱敏则为空串
    scripts = re.findall(r'<script>.*?</script>', text, re.S)
    book_js = next((s for s in scripts if 'indo2026-booking' in s), '')
    deck_js = next((s for s in scripts if 'deck' in s and 'indo2026' not in s), '')

    # 「一屏一天」总览：取 days 段开头（含 sh 标题 + slead + deckwrap），去掉跳转按钮
    d0 = src.line_of(r'<section id="days"')
    d1 = src.line_of(r'<div class="tl">', d0) - 1
    days_head = src.seg(d0, d1)
    days_head = re.sub(r'<button class="dcgo"[^>]*>.*?</button>', '', days_head)
    days_head = re.sub(r'<div class="sh"><em>0?4</em>', '<div class="sh"><em>04</em>', days_head)
    deck_block = days_head + '</div></section>'

    # 地图块：把原 mapbox 换成指向 --map-url 的 <img> 外壳
    map_img = ('<div class="mapbox"><div class="mapscroll">'
               '<img src="%s" alt="行程等比例地图" '
               'style="display:block;width:100%%;height:auto">'
               '</div><p class="maphint">三幅图各自独立比例尺 · 岸线取自 OpenStreetMap / Natural Earth · '
               '<a href="%s" target="_blank" rel="noopener" '
               'style="color:var(--deep);font-weight:700">打开大图 ↗</a></p></div>') % (map_url, map_url)
    mapsec = re.sub(r'<div class="mapbox">.*?</div>\s*</div>\s*</section>',
                    map_img + '</div></section>', src.seg(*sec['map']), flags=re.S)

    art = src.article
    return [
        ('01-封面与速览', '印尼行程 · 封面与速览', hero + src.seg(*sec['glance'])),
        ('02-安全时间轴', '印尼行程 · 安全时间轴（禁飞铁律）', src.seg(*sec['nofly'])),
        ('03-等比例地图', '印尼行程 · 等比例地图', mapsec),
        ('04-逐日行程总览', '印尼行程 · 逐日行程总览（一屏一天）', deck_block, deck_js),
        ('05-D1-D2-抵达与乌布', 'D1-D2 · 抵达雅加达 + 乌布',
         daysec(art('d1') + '<div class="gap"></div>' + art('d2'), 'DAY 1-2')),
        ('06-D3-巴图尔火山', 'D3 · 巴图尔火山日出', daysec(art('d3'), 'DAY 3')),
        ('07-D4-D6-图蓝本潜水', 'D4-D6 · 图蓝本潜水三日', daysec(art('d4'), 'DAY 4-6')),
        ('08-D7-佩尼达', 'D7 · 佩尼达精灵坠崖', daysec(art('d7'), 'DAY 7')),
        ('09-D8-拉布安巴焦', 'D8 · 拉布安巴焦', daysec(art('d8'), 'DAY 8')),
        ('10-D9-D11-科摩多船宿', 'D9-D11 · 科摩多船宿', daysec(art('d9'), 'DAY 9-11')),
        ('11-D12-乌鲁瓦图', 'D12 · 乌鲁瓦图火舞与金巴兰', daysec(art('d12'), 'DAY 12')),
        ('12-D13-D14-收尾回国', 'D13-D14 · 海滩收尾与回国',
         daysec(art('d13') + '<div class="gap"></div>' + art('d14'), 'DAY 13-14')),
        ('13-出发前与住宿', '印尼行程 · 出发前清单与住宿', src.seg(*sec['prep']), book_js),
        ('14-美食', '印尼行程 · 美食速查', src.seg(*sec['food'])),
        ('15-预算', '印尼行程 · 预算', src.seg(*sec['budget'])),
        ('16-救命卡', '印尼行程 · 救命卡', src.seg(*sec['safety'])),
    ]


def main(argv=None):
    ap = argparse.ArgumentParser(description='把长单页攻略拆成独立 HTML 块（模板：分块清单需按页面改）')
    ap.add_argument('--src', required=True, metavar='FILE', help='长单页 HTML')
    ap.add_argument('--out', required=True, metavar='DIR', help='输出目录（自动创建）')
    ap.add_argument('--map-url', default=os.environ.get('TRIP_MAP_IMG_URL') or MAP_URL_DEFAULT,
                    help='地图图片 URL（缺省 $TRIP_MAP_IMG_URL，再缺省占位 %s）' % MAP_URL_DEFAULT)
    a = ap.parse_args(argv)

    try:
        with open(a.src, encoding='utf-8') as f:
            src = Source(f.read())
    except OSError as e:
        raise SystemExit('🔴 读不到 --src：%s（%s）' % (a.src, e))
    if a.map_url == MAP_URL_DEFAULT:
        print('⚠️ 地图块用的是占位地址 %s，发布前用 --map-url 或 TRIP_MAP_IMG_URL 换成真实地址' % MAP_URL_DEFAULT,
              file=sys.stderr)

    css_a, css_b = src.line_of(r'<style>') + 1, src.line_of(r'</style>') - 1
    css = src.seg(css_a, css_b)
    blocks = build_blocks(src, a.map_url)

    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    man = []
    for item in blocks:
        name, title, body = item[0], item[1], item[2]
        js = item[3] if len(item) > 3 else ''
        html = page(title, css, body, js)
        p = os.path.join(out, name + '.html')
        with open(p, 'w', encoding='utf-8') as f:
            f.write(html)
        kb = len(html.encode('utf-8')) / 1024
        man.append((name, title, kb))
        print('%-24s %6.1f KB  %s' % (name, kb, title))
    manifest = os.path.join(out, 'blocks_manifest.txt')
    with open(manifest, 'w', encoding='utf-8') as f:
        f.write('\n'.join('%s\t%s' % (n, t) for n, t, _ in man))
    print('\n共 %d 块，最大 %.1f KB → %s（清单 %s）' % (len(man), max(k for _, _, k in man), out, manifest))
    return 0


if __name__ == '__main__':
    sys.exit(main())
