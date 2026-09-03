#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""下载候选缩略图并拼成联系表（PNG），供人工逐张肉眼验真后挑选。

用法：
  python3 contact_sheet.py [--cands photo_cands.json] [--out sheet.png] [--per-spot 3] [--page N] [--only 景点A 景点B …]

  --cands     find_spot_photos.py 的输出（缺省 ./photo_cands.json）
  --out       输出 PNG（缺省 ./sheet.png，自动建目录）；多页时写 sheet-1.png、sheet-2.png…，单页时就是 --out 本身
  --per-spot  每个景点取前 N 张候选（缺省 3）
  --page      只渲染第 N 页（1-based），写到 --out
  --only      只处理这些景点（匹配输出里的 key 或 name）
  --cache     缩略图缓存目录（缺省 <--out 所在目录>/photo_cache）
  --ua        User-Agent（缺省 $TRAVEL_PLANNER_UA，再缺省 travel-planner-skill/1.0 (+https://github.com/NealK6688/travel-planner-skill)）

每页 6 列 × 4 行 = 24 格，每格上方标 "key #序号"，序号即 cands 数组下标；选定后按 title/page 到 Commons 核对授权并署名。
依赖：Pillow（本仓库唯一第三方依赖，仅此脚本需要）→ pip3 install Pillow；缺失时友好报错，退出码 2。
"""
import argparse
import hashlib
import json
import os
import random
import sys
import time
import urllib.request

DEFAULT_UA = 'travel-planner-skill/1.0 (+https://github.com/NealK6688/travel-planner-skill)'
TW, TH = 300, 200
COLS, ROWS = 6, 4
PADX, PADY = 6, 30


def fetch(url, cache, ua):
    """下载到缓存并返回本地路径；失败返回 None（原因打到 stderr）"""
    h = hashlib.sha1(url.encode('utf-8')).hexdigest()[:16]
    p = os.path.join(cache, h + '.img')
    if os.path.exists(p) and os.path.getsize(p) > 800:
        return p
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={
                'User-Agent': ua, 'Accept': 'image/jpeg,image/png,*/*',
                'Referer': 'https://commons.wikimedia.org/'})
            with urllib.request.urlopen(req, timeout=45) as r:
                data = r.read()
            with open(p, 'wb') as f:
                f.write(data)
            time.sleep(1.1 + random.random() * .4)   # 对 Commons 友好的节流
            return p
        except Exception as e:
            if '429' in str(e):
                time.sleep(8 + attempt * 12)
            elif attempt == 3:
                print('  x 下载失败 %s：%s' % (url[-38:], str(e)[:80]), file=sys.stderr)
                return None
            else:
                time.sleep(3)
    print('  x 下载失败（持续 429 限流）%s' % url[-38:], file=sys.stderr)
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description='把 find_spot_photos.py 的候选图拼成联系表 PNG（需要 Pillow）')
    ap.add_argument('--cands', default='photo_cands.json', metavar='FILE', help='find_spot_photos.py 的输出（缺省 ./photo_cands.json）')
    ap.add_argument('--out', default='sheet.png', metavar='FILE', help='输出 PNG（缺省 ./sheet.png）；多页写 <stem>-<n>.png')
    ap.add_argument('--per-spot', type=int, default=3, metavar='N', help='每景点取前 N 张候选（缺省 3）')
    ap.add_argument('--page', type=int, metavar='N', help='只渲染第 N 页（1-based），写到 --out')
    ap.add_argument('--only', nargs='+', metavar='NAME', help='只处理这些景点（匹配 key 或 name）')
    ap.add_argument('--cache', metavar='DIR', help='缩略图缓存目录（缺省 <--out 目录>/photo_cache）')
    ap.add_argument('--ua', default=os.environ.get('TRAVEL_PLANNER_UA') or DEFAULT_UA,
                    help='User-Agent（缺省 $TRAVEL_PLANNER_UA，再缺省 %s）' % DEFAULT_UA)
    a = ap.parse_args(argv)
    if a.per_spot < 1:
        raise SystemExit('🔴 --per-spot 需 ≥ 1')
    if a.page is not None and a.page < 1:
        raise SystemExit('🔴 --page 从 1 起')

    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        print('🔴 需要 Pillow（本仓库唯一第三方依赖，仅 contact_sheet.py 用）：pip3 install Pillow', file=sys.stderr)
        return 2

    try:
        with open(a.cands, encoding='utf-8') as f:
            res = json.load(f)
    except OSError as e:
        raise SystemExit('🔴 读不到 --cands：%s（%s）—— 先跑 find_spot_photos.py' % (a.cands, e))
    except ValueError as e:
        raise SystemExit('🔴 --cands 不是合法 JSON：%s（%s）' % (a.cands, e))
    if not isinstance(res, dict):
        raise SystemExit('🔴 --cands 应为 find_spot_photos.py 输出的 {key: {...}} 对象')

    out = os.path.abspath(a.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    cache = os.path.abspath(a.cache) if a.cache else os.path.join(os.path.dirname(out), 'photo_cache')
    os.makedirs(cache, exist_ok=True)

    try:
        font = ImageFont.truetype('/System/Library/Fonts/Supplemental/Arial Bold.ttf', 15)
    except Exception:
        font = ImageFont.load_default()

    only = set(a.only or [])
    matched = set()
    jobs = []
    for k, v in res.items():
        names = {k, str((v or {}).get('name', '')), str((v or {}).get('cn', ''))}
        if only:
            hit = names & only
            if not hit:
                continue
            matched |= hit
        for i, c in enumerate(((v or {}).get('cands') or [])[:a.per_spot]):
            if c.get('thumb'):
                jobs.append((k, i, c))
    if only and only - matched:
        print('⚠️ --only 里没匹配到的景点：%s' % ', '.join(sorted(only - matched)), file=sys.stderr)
    if not jobs:
        print('🔴 没有可取的候选（检查 --cands 内容或 --only）', file=sys.stderr)
        return 1

    print('待取 %d 张' % len(jobs))
    resample = getattr(Image, 'LANCZOS', None) or Image.Resampling.LANCZOS
    tiles = []
    for k, i, c in jobs:
        p = fetch(c['thumb'], cache, a.ua)
        if not p:
            continue
        try:
            im = Image.open(p).convert('RGB')
        except Exception as e:
            print('  x 无法解码 %s：%s' % (p, e), file=sys.stderr)
            continue
        im.thumbnail((TW, TH), resample)
        canvas = Image.new('RGB', (TW, TH), (28, 26, 22))
        canvas.paste(im, ((TW - im.width) // 2, (TH - im.height) // 2))
        tiles.append((k, i, canvas))
    if not tiles:
        print('🔴 一张都没取到，不出联系表', file=sys.stderr)
        return 1

    per = COLS * ROWS
    pages = (len(tiles) + per - 1) // per
    if a.page is not None:
        if a.page > pages:
            raise SystemExit('🔴 --page %d 超出范围：共 %d 页（每页 %d 格）' % (a.page, pages, per))
        select = [a.page - 1]
    else:
        select = list(range(pages))

    stem, ext = os.path.splitext(out)
    for s in select:
        part = tiles[s * per:(s + 1) * per]
        W = COLS * (TW + PADX) + PADX
        H = ROWS * (TH + PADY) + PADY
        sheet = Image.new('RGB', (W, H), (247, 242, 233))
        d = ImageDraw.Draw(sheet)
        for idx, (k, i, im) in enumerate(part):
            cx = PADX + (idx % COLS) * (TW + PADX)
            cy = PADY + (idx // COLS) * (TH + PADY)
            sheet.paste(im, (cx, cy))
            d.text((cx + 2, cy - 20), '%s #%d' % (k, i), fill=(38, 34, 28), font=font)
        path = out if (a.page is not None or pages == 1) else '%s-%d%s' % (stem, s + 1, ext or '.png')
        sheet.save(path)
        print('写出 %s  (%d 张)' % (path, len(part)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
