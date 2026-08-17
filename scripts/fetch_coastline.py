#!/usr/bin/env python3
"""fetch_coastline.py — make_map.py 的地理数据前置取数（解决"单跑 make_map 开箱即错"）。

make_map.py 假定 /tmp 已有三份 JSON，自己不取。本脚本按 bbox 从公开源拉取：
  - osm_coast.json  : Overpass API 的 natural=coastline ways（近海细节面板用）
  - ne_land.json    : Natural Earth 10m land（总览陆块，可选）
  - ne_islands.json : Natural Earth 10m minor islands（可选）

用法：
  python3 fetch_coastline.py --bbox <south,west,north,east> [--out /tmp]
  例（巴厘+科摩多海域）：python3 fetch_coastline.py --bbox -9.2,114.4,-8.0,120.5

⚠️ 依赖与风险：
  - 纯标准库（urllib/json），无第三方包。
  - Overpass 有速率限制与超时；失败会重试 3 次，仍失败则报错退出（fail-loud，不静默出空图）。
  - 内陆目的地无海岸线：跳过本步，make_map 只用 Natural Earth 陆块或纯路线底图即可。
  - Natural Earth 需从 GitHub/naturalearth CDN 下载 GeoJSON；如网络受限可手动放置同名文件到 --out。
"""
import argparse
import json
import sys
import time
import urllib.request
import urllib.error

OVERPASS = "https://overpass-api.de/api/interpreter"
# Natural Earth 10m coastline/land（GeoJSON 镜像；如失效可换 naturalearthdata.com 官方）
NE_LAND = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_land.geojson"
NE_ISLANDS = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_minor_islands.geojson"

UA = "happyclaw-travel-planner/1.0 (coastline fetch; contact via workspace owner)"


def _get(url, data=None, timeout=90, retries=3):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
            wait = 2 ** i
            print(f"  取数失败({i+1}/{retries})：{e} — {wait}s 后重试", file=sys.stderr)
            time.sleep(wait)
    raise SystemExit(f"🔴 取数最终失败：{url}\n   {last}")


def fetch_overpass_coastline(bbox, out):
    s, w, n, e = bbox
    q = f'[out:json][timeout:80];(way["natural"="coastline"]({s},{w},{n},{e}););out geom;'
    print(f"→ Overpass coastline bbox=({s},{w},{n},{e}) …")
    raw = _get(OVERPASS, data=q.encode("utf-8"))
    obj = json.loads(raw)
    ways = [el for el in obj.get("elements", []) if el.get("type") == "way"]
    if not ways:
        print("  ⚠️ 该 bbox 无海岸线 way（可能是内陆）——make_map 请跳过 coastline 面板", file=sys.stderr)
    path = f"{out}/osm_coast.json"
    with open(path, "w") as f:
        json.dump(obj, f)
    print(f"  ✅ {path}（{len(ways)} ways）")
    return len(ways)


def fetch_natural_earth(out):
    for url, name in [(NE_LAND, "ne_land.json"), (NE_ISLANDS, "ne_islands.json")]:
        path = f"{out}/{name}"
        print(f"→ Natural Earth {name} …")
        try:
            raw = _get(url)
            json.loads(raw)  # 校验是合法 JSON
            with open(path, "w") as f:
                f.write(raw.decode("utf-8"))
            print(f"  ✅ {path}")
        except SystemExit:
            print(f"  ⚠️ {name} 下载失败——如需总览陆块请手动放置到 {path}；仅画路线可忽略", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bbox", required=True, help="south,west,north,east（十进制度）")
    ap.add_argument("--out", default="/tmp", help="输出目录（make_map 默认读 /tmp）")
    ap.add_argument("--skip-ne", action="store_true", help="跳过 Natural Earth（内陆或已有本地文件）")
    a = ap.parse_args()
    try:
        bbox = [float(x) for x in a.bbox.split(",")]
        assert len(bbox) == 4
    except Exception:
        raise SystemExit("🔴 --bbox 需为 south,west,north,east 四个数")
    fetch_overpass_coastline(bbox, a.out)
    if not a.skip_ne:
        fetch_natural_earth(a.out)
    print("完成。现在可跑 make_map.py（它默认读 /tmp 下这三份 JSON）。")


if __name__ == "__main__":
    main()
