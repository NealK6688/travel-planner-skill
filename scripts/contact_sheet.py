#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""下载候选缩略图并拼成联系表，供人工（我）逐张肉眼验真"""
import json, io, os, sys, urllib.request, hashlib, time, random
from PIL import Image, ImageDraw, ImageFont

UA = ('PersonalTripGuide/1.0 (non-commercial personal itinerary planning; '
      'respects robots policy; low volume) python-urllib/3')
CACHE = '_trip/photo_cache'
os.makedirs(CACHE, exist_ok=True)
N = int(sys.argv[1]) if len(sys.argv) > 1 else 3          # 每景点候选数
ONLY = sys.argv[2].split(',') if len(sys.argv) > 2 else None

res = json.load(open('_trip/photo_cands.json'))
try:
    FONT = ImageFont.truetype('/System/Library/Fonts/Supplemental/Arial Bold.ttf', 15)
    FS = ImageFont.truetype('/System/Library/Fonts/Supplemental/Arial.ttf', 12)
except Exception:
    FONT = FS = ImageFont.load_default()

def fetch(url):
    h = hashlib.md5(url.encode()).hexdigest()[:16]
    p = os.path.join(CACHE, h + '.img')
    if os.path.exists(p) and os.path.getsize(p) > 800:
        return p
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={
                'User-Agent': UA, 'Accept': 'image/jpeg,image/png,*/*',
                'Referer': 'https://commons.wikimedia.org/'})
            with urllib.request.urlopen(req, timeout=45) as r:
                open(p, 'wb').write(r.read())
            time.sleep(1.1 + random.random() * .4)
            return p
        except Exception as e:
            if '429' in str(e):
                time.sleep(8 + attempt * 12)
            elif attempt == 3:
                print('  x %s %s' % (url[-38:], str(e)[:60]))
                return None
            else:
                time.sleep(3)
    return None

TW, TH = 300, 200
COLS, ROWS = 6, 4
PADX, PADY = 6, 30

jobs = []
for k, v in res.items():
    if ONLY and k not in ONLY:
        continue
    for i, c in enumerate(v['cands'][:N]):
        jobs.append((k, i, c))

print('待取 %d 张' % len(jobs))
tiles = []
for k, i, c in jobs:
    p = fetch(c['thumb'])
    if not p:
        continue
    try:
        im = Image.open(p).convert('RGB')
    except Exception:
        continue
    im.thumbnail((TW, TH), Image.LANCZOS)
    canvas = Image.new('RGB', (TW, TH), (28, 26, 22))
    canvas.paste(im, ((TW - im.width) // 2, (TH - im.height) // 2))
    tiles.append((k, i, canvas))

per = COLS * ROWS
sheets = (len(tiles) + per - 1) // per
for s in range(sheets):
    part = tiles[s * per:(s + 1) * per]
    W = COLS * (TW + PADX) + PADX
    H = ROWS * (TH + PADY) + PADY
    sheet = Image.new('RGB', (W, H), (247, 242, 233))
    d = ImageDraw.Draw(sheet)
    for idx, (k, i, im) in enumerate(part):
        cx = PADX + (idx % COLS) * (TW + PADX)
        cy = PADY + (idx // COLS) * (TH + PADY)
        sheet.paste(im, (cx, cy))
        d.text((cx + 2, cy - 20), '%s #%d' % (k, i), fill=(38, 34, 28), font=FONT)
    out = '/tmp/sheet_%d.png' % s
    sheet.save(out)
    print('写出 %s  (%d 张)' % (out, len(part)))
