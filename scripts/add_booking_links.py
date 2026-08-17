#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给住宿清单每家酒店附预订链接（官网 + 携程 + Booking），并给每个地区加 Airbnb 搜索入口。

安全：hotels.json 的字段来自 web 调研（不可信来源）。所有文本字段拼进 HTML 前必须
HTML 转义（防持久型 XSS）；official URL 只允许 http/https 协议（防 javascript: 注入）。
用法：python3 add_booking_links.py --src <攻略.html> --data <hotels.json>
"""
import argparse, html, io, json, re, urllib.parse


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

CSS = '''/* 预订链接 */
.bkl{margin-top:9px;border-top:1px dashed var(--line);padding-top:8px;display:flex;flex-direction:column;gap:6px}
.bkl-row{display:flex;flex-wrap:wrap;align-items:baseline;gap:6px;font-size:12.5px}
.bkl-row>b{font-weight:700}
.bkl-row .tier{font-family:ui-monospace,"SF Mono",Menlo,monospace;font-size:9.5px;color:#fff;background:var(--loc,#8B8578);border-radius:4px;padding:1px 5px}
.bkl-row .pr{color:var(--ink2);font-size:11.5px;margin-right:2px}
.bkl a{font-size:11.5px;border:1px solid var(--line);border-radius:5px;padding:2px 7px;color:var(--deep);background:var(--card);white-space:nowrap;text-decoration:none}
.bkl a:hover{border-color:var(--deep)}
.bkl a.off{color:var(--lava);font-weight:700}
.bkl-foot{font-size:11px;color:var(--ink2);margin-top:2px}
.bkl-row .nt{flex:1 0 100%;font-size:11px;color:var(--lava);margin-top:1px}
'''

def build_rows(entry):
    out = ['<div class="bkl">']
    for h in entry['hotels']:
        name = h['name']
        links = []
        off = safe_url(h.get('official'))        # 只放行 http/https
        if off:
            links.append('<a class="off" href="%s" target="_blank" rel="noopener">官网 ↗</a>' % esc(off))
        q = h.get('query', name)                 # ctrip/booking 内部已 urllib.parse.quote，URL 安全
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

def main():
    ap = argparse.ArgumentParser(description='给攻略 HTML 的住宿卡注入预订链接')
    ap.add_argument('--src', required=True, help='攻略 HTML 文件（就地注入）')
    ap.add_argument('--data', required=True, help='hotels.json（含 place/hotels/airbnb/area 字段）')
    a = ap.parse_args()
    data = json.load(open(a.data, encoding='utf-8'))
    s = io.open(a.src, encoding='utf-8').read()
    anchor = '.sh{display:flex;align-items:baseline;gap:10px;margin-bottom:6px}'
    if '.bkl{' not in s:
        assert s.count(anchor) == 1
        s = s.replace(anchor, CSS + anchor)
    n = 0
    for entry in data:
        pat = re.compile(r'(<div class="stay [a-z-]+"><div class="stay-h"><b>%s</b>.*?</p>)(</div>)'
                         % re.escape(entry['place']), re.S)
        m = pat.search(s)
        assert m, '未匹配住宿卡：' + entry['place']
        s = s[:m.end(1)] + build_rows(entry) + s[m.end(1):]
        n += 1
    io.open(a.src, 'w', encoding='utf-8').write(s)
    print('已为 %d 个地区注入预订链接，页面 %.0f KB' % (n, len(s.encode()) / 1024))

if __name__ == '__main__':
    main()
