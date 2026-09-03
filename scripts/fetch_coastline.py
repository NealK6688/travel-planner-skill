#!/usr/bin/env python3
"""fetch_coastline.py — make_map.py 的地理数据前置取数（解决"单跑 make_map 开箱即错"）。

按 bbox 从公开源拉取 make_map.py 需要的 JSON，写到同一目录：
  - osm_coast.json  : Overpass API 的 natural=coastline ways（近海细节面板，rings="osm"）
  - ne_land.json    : Natural Earth 10m land（总览陆块，rings="ne"）
  - ne_islands.json : Natural Earth 10m minor islands（可选，小岛图层）

用法：
  python3 fetch_coastline.py --bbox <south,west,north,east> [--out DIR]
  例（巴厘+科摩多海域）：python3 fetch_coastline.py --bbox -9.2,114.4,-8.0,120.5
  内陆目的地（不要岸线）：python3 fetch_coastline.py --skip-osm [--out DIR]  → 之后 make_map.py 加 --no-coast
  已有本地 Natural Earth 文件：加 --skip-ne

输出目录缺省：$TRAVEL_PLANNER_GEO_DIR，否则系统临时目录（与 make_map.py --geo-dir 的缺省一致）。
User-Agent：--ua > $TRAVEL_PLANNER_UA > travel-planner-skill/1.0 (+https://github.com/NealK6688/travel-planner-skill)。
结束时打印写出的绝对路径和下一步该跑的 make_map 命令。

⚠️ 依赖与风险：
  - 纯标准库（urllib/json），无第三方包。
  - Overpass 有速率限制与超时；失败会重试 3 次，仍失败则报错退出（fail-loud，不静默出空图）。
  - bbox 越大 Overpass 越慢、越易超时：只覆盖需要 OSM 岸线的细节面板即可，总览面板用 Natural Earth。
  - Natural Earth 从 GitHub raw 下载（全球文件，与 bbox 无关，合计约 7 MB）；网络受限可手动放同名文件到 --out。
"""
import argparse
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request

OVERPASS = "https://overpass-api.de/api/interpreter"
# Natural Earth 10m land / minor islands（GeoJSON 镜像；如失效可换 naturalearthdata.com 官方）
NE_LAND = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_land.geojson"
NE_ISLANDS = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_minor_islands.geojson"

DEFAULT_UA = "travel-planner-skill/1.0 (+https://github.com/NealK6688/travel-planner-skill)"


def default_geo_dir():
    return os.environ.get("TRAVEL_PLANNER_GEO_DIR") or tempfile.gettempdir()


def _get(url, ua, data=None, timeout=90, retries=3):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": ua})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = e
            wait = 2 ** i
            print(f"  取数失败({i+1}/{retries})：{e} — {wait}s 后重试", file=sys.stderr)
            time.sleep(wait)
    raise SystemExit(f"🔴 取数最终失败：{url}\n   {last}")


def fetch_overpass_coastline(bbox, out, ua):
    """返回 (写出的绝对路径, way 数)"""
    s, w, n, e = bbox
    q = f'[out:json][timeout:80];(way["natural"="coastline"]({s},{w},{n},{e}););out geom;'
    print(f"→ Overpass coastline bbox=({s},{w},{n},{e}) …")
    raw = _get(OVERPASS, ua, data=q.encode("utf-8"))
    try:
        obj = json.loads(raw)
    except ValueError:
        raise SystemExit("🔴 Overpass 返回的不是 JSON（可能被限流，稍后再试）：" + raw[:200].decode("utf-8", "replace"))
    ways = [el for el in obj.get("elements", []) if el.get("type") == "way"]
    if not ways:
        print("  ⚠️ 该 bbox 无海岸线 way（可能是内陆）——make_map.py 请加 --no-coast", file=sys.stderr)
    path = os.path.join(out, "osm_coast.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    print(f"  ✅ {path}（{len(ways)} ways）")
    return path, len(ways)


def fetch_natural_earth(out, ua):
    """返回 [(文件名, 绝对路径或 None)]；单个文件失败只警告，不中断"""
    got = []
    for url, name in [(NE_LAND, "ne_land.json"), (NE_ISLANDS, "ne_islands.json")]:
        path = os.path.join(out, name)
        print(f"→ Natural Earth {name} …")
        try:
            raw = _get(url, ua)
            json.loads(raw)  # 校验是合法 JSON
            with open(path, "w", encoding="utf-8") as f:
                f.write(raw.decode("utf-8"))
            print(f"  ✅ {path}")
            got.append((name, path))
        except SystemExit:
            print(f"  ⚠️ {name} 下载失败——如需总览陆块请手动放置到 {path}；仅画路线可忽略", file=sys.stderr)
            got.append((name, None))
    return got


def parse_bbox(text):
    try:
        bbox = [float(x) for x in text.split(",")]
        if len(bbox) != 4:
            raise ValueError
    except ValueError:
        raise SystemExit("🔴 --bbox 需为 south,west,north,east 四个数（十进制度）")
    s, w, n, e = bbox
    if not (-90 <= s < n <= 90 and -180 <= w < e <= 180):
        raise SystemExit("🔴 --bbox 顺序是 south,west,north,east，需满足 south < north、west < east")
    return bbox


def _q(p):
    return '"%s"' % p if any(c.isspace() for c in p) else p


def main(argv=None):
    ap = argparse.ArgumentParser(description="为 make_map.py 预取 OSM 岸线 + Natural Earth 陆块（纯标准库）")
    ap.add_argument("--bbox", help="south,west,north,east（十进制度）；--skip-osm 时可省略")
    ap.add_argument("--out", default=default_geo_dir(),
                    help="输出目录（缺省 $TRAVEL_PLANNER_GEO_DIR 或系统临时目录；make_map.py --geo-dir 同一缺省）")
    ap.add_argument("--skip-osm", action="store_true",
                    help="跳过 Overpass 岸线取数（内陆目的地）；之后 make_map.py 加 --no-coast")
    ap.add_argument("--skip-ne", action="store_true", help="跳过 Natural Earth 下载（已有本地文件）")
    ap.add_argument("--ua", default=os.environ.get("TRAVEL_PLANNER_UA") or DEFAULT_UA,
                    help="User-Agent（缺省 $TRAVEL_PLANNER_UA，再缺省 %s）" % DEFAULT_UA)
    a = ap.parse_args(argv)

    if a.skip_osm and a.skip_ne:
        raise SystemExit("🔴 --skip-osm 与 --skip-ne 同时指定，无事可做")
    bbox = None
    if not a.skip_osm:
        if not a.bbox:
            raise SystemExit("🔴 需要 --bbox south,west,north,east（内陆目的地可用 --skip-osm 跳过岸线）")
        bbox = parse_bbox(a.bbox)

    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)

    written = []
    no_coast = a.skip_osm
    if not a.skip_osm:
        path, n = fetch_overpass_coastline(bbox, out, a.ua)
        written.append("%s（%d ways）" % (path, n))
        if n == 0:
            no_coast = True
    if not a.skip_ne:
        for name, path in fetch_natural_earth(out, a.ua):
            if path:
                written.append(path)
    if not written:
        raise SystemExit("🔴 没有写出任何文件（见上方错误）")

    here = os.path.dirname(os.path.abspath(__file__))
    cmd = "python3 %s --geo-dir %s --out map.svg" % (_q(os.path.join(here, "make_map.py")), _q(out))
    if no_coast:
        cmd += " --no-coast"
    print("\n完成。已写出：\n  " + "\n  ".join(written))
    print("下一步（换目的地时再加 --data my-destination.json）：\n  " + cmd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
