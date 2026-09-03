#!/usr/bin/env python3
"""deliver.py — 攻略 HTML 的统一交付入口。默认**本地交付**（只打印 HTML 路径），只有 `--publish` 才上传飞书。

设计：HTML 单页是核心产物，本身即可交付。是否推到飞书由用户显式决定：
  · 默认（不带 --publish）：只打印 HTML 绝对路径。不读任何凭据文件、不联网、不上传。
  · --publish：显式确认后才探测凭据 → 调发布器发到飞书妙笔BOX → 最后一行 stdout 打印 docx 链接。
  · --check：只探测能力（凭据来源标签 / 发布器 / FEISHU_BOX_COMPONENT_ID），不发布，恒退出 0。

用法：
  python3 deliver.py <攻略.html> --title "冰岛8天攻略"                  # 默认：本地交付
  python3 deliver.py <攻略.html> --title "冰岛8天攻略" --publish        # 单页上传飞书
  python3 deliver.py <blocks目录/> --title "冰岛8天攻略" --publish       # 多块（目录含多个 *.html，按文件名排序）
  python3 deliver.py <攻略.html> --title X --publish --owner ou_xxxx     # 指定文档授权对象
  python3 deliver.py <攻略.html> --check                                  # 只探测能力

退出码：
  0  本地交付完成 / 发布成功（最后一行 stdout = 文档链接）/ --check
  2  要求发布但无法进行：无凭据 / 无发布器 / 缺 FEISHU_BOX_COMPONENT_ID / --doc 在该路线不可用。已打印指引并保留本地 HTML
  3  发布器已运行但失败（其 stderr 原样转出）。已保留本地 HTML
  1  目标不存在等参数错误

凭据探测顺序（仅 --publish / --check 时读取；任一命中即可）：
  1. 环境变量 FEISHU_APP_ID / FEISHU_APP_SECRET
  2. ~/.feishu-cli/config.yaml         （app_id / app_secret）
  3. ~/.lark-cli/config.json           （apps[0].appId / appSecret）
凭据只经白名单环境变量传给发布器子进程，**不落盘、不打印 secret**。

发布器（委托，不重写 API 逻辑；绝不从当前工作目录加载，防同名恶意脚本窃取密钥）：
  · 多块 → 随 skill 附带的 build_feishu_doc.py（有序追加；需 FEISHU_BOX_COMPONENT_ID，租户特定，由租户管理员提供）
  · 单页 → 优先宿主单页发布器 publish_feishu_box.py（由 PUBLISH_FEISHU_BOX 或 TRAVEL_PUBLISHER_DIRS 指定，
           约定：`<html> --title T [--owner-openid ou_x] [--doc id]`，最后一行 stdout = 文档链接）；
           找不到就把单页复制到临时目录、经 build_feishu_doc.py 发布（同样需要 FEISHU_BOX_COMPONENT_ID；不支持 --doc）
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# 传给发布器子进程的环境变量白名单：只给它实际需要的，不把整个 os.environ 交出去
# （防把无关密钥/令牌一并暴露给外部 publisher 进程）。
PASS_ENV = (
    "PATH", "HOME", "LANG", "LC_ALL",
    "FEISHU_BASE_URL", "FEISHU_DOC_URL_PREFIX", "FEISHU_BOX_COMPONENT_ID", "FEISHU_OWNER_OPENID",
    # 企业代理 / 自定义 CA（缺了发布器在代理环境连不上飞书，报错难懂）
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY",
    "http_proxy", "https_proxy", "no_proxy", "all_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE",
    # 临时目录 / Windows 下子进程运行必需
    "TEMP", "TMP", "TMPDIR", "SYSTEMROOT", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
)
_URL = re.compile(r'https?://[^\s<>"\']+')


def find_feishu_credentials():
    """返回 (app_id, app_secret, 来源标签) 或 (None, None, None)。不打印 secret。"""
    aid = os.environ.get("FEISHU_APP_ID")
    sec = os.environ.get("FEISHU_APP_SECRET")
    if aid and sec:
        return aid, sec, "环境变量"

    yaml_path = Path("~/.feishu-cli/config.yaml").expanduser()
    if yaml_path.is_file():
        txt = yaml_path.read_text(encoding="utf-8", errors="ignore")
        m_id = re.search(r'app_id:\s*"?([\w-]+)', txt)
        m_sec = re.search(r'app_secret:\s*"?([\w-]+)', txt)
        if m_id and m_sec:
            return m_id.group(1), m_sec.group(1), "feishu-cli"

    json_path = Path("~/.lark-cli/config.json").expanduser()
    if json_path.is_file():
        try:
            apps = json.loads(json_path.read_text(encoding="utf-8")).get("apps", [])
            for a in apps:
                if a.get("appId") and a.get("appSecret"):
                    return a["appId"], a["appSecret"], "lark-cli"
        except (json.JSONDecodeError, OSError):
            pass

    return None, None, None


def find_publisher(name):
    """定位单页/多块发布器。返回 Path 或 None。

    查找顺序（通用优先，宿主特定兜底）：
      1. 环境变量：单页发布器 PUBLISH_FEISHU_BOX（宿主显式指定）
      2. skill 自带（build_feishu_doc.py 在此目录）
      3. 宿主特定候选目录（可选，逗号分隔环境变量 TRAVEL_PUBLISHER_DIRS）
    """
    # 安全：发布器会收到飞书 app secret，绝不能从**当前工作目录**加载（攻击者可在 CWD
    # 放同名恶意脚本窃取密钥）。只信任两个来源：① 宿主显式设的环境变量（宿主责任边界内）
    # ② skill 自带目录。CWD 候选已移除。
    if name == "publish_feishu_box.py":
        env = os.environ.get("PUBLISH_FEISHU_BOX")
        if env and Path(env).is_file():
            return Path(env)          # 宿主显式指定路径（应指向可信脚本）
    here = Path(__file__).resolve().parent
    candidates = [here / name]        # skill 自带（build_feishu_doc.py 在此）
    for d in os.environ.get("TRAVEL_PUBLISHER_DIRS", "").split(","):
        if d.strip():                 # 宿主显式声明的可信目录
            candidates.append(Path(d.strip()).expanduser() / name)
    for c in candidates:
        if c.is_file():
            return c
    return None


def resolve_route(is_multi):
    """决定发布路线。返回 (route, path)：
    route = "box"（宿主单页发布器 publish_feishu_box.py）或 "doc"（skill 自带 build_feishu_doc.py）；
    path = None 表示该路线的发布器找不到。"""
    if not is_multi:
        p = find_publisher("publish_feishu_box.py")
        if p:
            return "box", p
    return "doc", find_publisher("build_feishu_doc.py")


def degrade(html_path, reason, code=2, hint=True):
    """要求发布却无法完成：明确报错（不静默），保住本地 HTML，返回退出码（2 = 前置条件缺失，3 = 发布器失败）。"""
    p = Path(html_path).resolve()
    print(f"HTML 已就绪（未发布飞书）：{p}")
    sys.stderr.write(f"\n🔴 {reason}\n")
    if hint:
        sys.stderr.write(
            "   补齐后重跑（先用 --check 逐项核对）：\n"
            "   · 凭据：装 feishu-cli 并登录（~/.feishu-cli/config.yaml）/ 装 lark-cli（~/.lark-cli/config.json）"
            "/ export FEISHU_APP_ID=... FEISHU_APP_SECRET=...\n"
            "   · export FEISHU_BOX_COMPONENT_ID=<妙笔BOX 组件 id>（租户特定，向租户管理员获取）\n"
            "   · 单页可另设 PUBLISH_FEISHU_BOX=<宿主单页发布器路径>（可选，有则优先）\n"
        )
    return code


def check(is_multi):
    """--check：只探测能力，恒退出 0。凭据只报来源标签，不打印 secret。"""
    aid, _sec, src = find_feishu_credentials()
    route, pub = resolve_route(is_multi)
    has_component = bool(os.environ.get("FEISHU_BOX_COMPONENT_ID"))

    print(f"✅ 飞书凭据：{src}" if aid else "❌ 飞书凭据：未探测到（feishu-cli / lark-cli / 环境变量都没有）")
    if pub is None:
        print("❌ 发布器：未找到 build_feishu_doc.py（应随 skill 位于 scripts/）；"
              "单页也可设 PUBLISH_FEISHU_BOX=<宿主单页发布器路径>")
    elif route == "box":
        print(f"✅ 发布器（单页，宿主 publish_feishu_box.py）：{pub}")
    else:
        kind = "多块" if is_multi else "单页 → 复制到临时目录后经 build_feishu_doc.py 发布"
        print(f"✅ 发布器（{kind}）：{pub}")
    if has_component:
        print("✅ FEISHU_BOX_COMPONENT_ID：已设")
    else:
        extra = "" if route == "doc" else "；当前单页走宿主发布器，可由其自身配置提供"
        print("❌ FEISHU_BOX_COMPONENT_ID：未设 → export FEISHU_BOX_COMPONENT_ID=<妙笔BOX 组件 id>"
              f"（租户特定，由租户管理员提供；build_feishu_doc.py 发布必需{extra}）")

    ok = bool(aid) and pub is not None and (has_component or route == "box")
    print("结论：" + ("✅ 可发布（加 --publish）" if ok
                     else "❌ 暂不可发布——--publish 会以退出码 2 退出并保留本地 HTML"))
    return 0


def extract_link(stdout):
    """从发布器 stdout 取文档链接：优先「文档: <url>」行（build_feishu_doc.py），否则最后一个含 URL 的行（宿主发布器契约）。"""
    url_lines = [ln for ln in stdout.splitlines() if _URL.search(ln)]
    if not url_lines:
        return None
    for ln in url_lines:
        if ln.strip().startswith("文档:"):
            return _URL.search(ln).group(0)
    return _URL.search(url_lines[-1]).group(0)


def run_publisher(cmd, env, target):
    try:
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
    except OSError as e:
        return degrade(target, f"发布器无法启动：{e}", code=3, hint=False)
    sys.stderr.write(r.stderr)
    if r.returncode != 0:
        # 发布器已把失败原因写 stderr；这里明确报失败并保住本地 HTML
        return degrade(target, f"发布器返回非零（{r.returncode}），未发布成功", code=3, hint=False)
    if r.stdout:
        sys.stdout.write(r.stdout if r.stdout.endswith("\n") else r.stdout + "\n")
    link = extract_link(r.stdout)
    if not link:
        return degrade(target, "发布器退出 0 但没有输出文档链接，无法确认发布结果", code=3, hint=False)
    lines = r.stdout.strip().splitlines()
    if not lines or lines[-1].strip() != link:
        print(link)                   # 契约：最后一行 stdout = 文档链接
    return 0


def publish(target, is_multi, a):
    route, pub = resolve_route(is_multi)
    if pub is None:
        return degrade(target, "找不到发布器：build_feishu_doc.py 应随 skill 位于 scripts/（单页也可设 PUBLISH_FEISHU_BOX）")
    if a.doc and route != "box":
        return degrade(target, "--doc（嵌入已有文档）只有宿主单页发布器 publish_feishu_box.py 支持；"
                               "build_feishu_doc.py 只能新建文档。去掉 --doc，或为单页设 PUBLISH_FEISHU_BOX。",
                       hint=False)

    # 只有到这里（显式 --publish、路线已定）才读凭据。
    aid, sec, src = find_feishu_credentials()
    if not aid:
        return degrade(target, "未探测到飞书凭据（feishu-cli / lark-cli / 环境变量都没有）")
    if route == "doc" and not os.environ.get("FEISHU_BOX_COMPONENT_ID"):
        return degrade(target, "未设 FEISHU_BOX_COMPONENT_ID（妙笔BOX 组件 id，租户特定），build_feishu_doc.py 无法创建 BOX 块")

    env = {k: os.environ[k] for k in PASS_ENV if k in os.environ}
    env["FEISHU_APP_ID"] = aid
    env["FEISHU_APP_SECRET"] = sec

    if route == "box":
        cmd = [sys.executable, str(pub), str(target), "--title", a.title]
        if a.owner:
            cmd += ["--owner-openid", a.owner]
        if a.doc:
            cmd += ["--doc", a.doc]
        sys.stderr.write(f"→ 单页发布（{pub.name}），凭据来源：{src}\n")
        return run_publisher(cmd, env, target)

    # build_feishu_doc.py 要求 --dir（块目录）+ --title；--owner 经 FEISHU_OWNER_OPENID 环境变量传
    if a.owner:
        env["FEISHU_OWNER_OPENID"] = a.owner
    if is_multi:
        sys.stderr.write(f"→ 多块发布（{pub.name}），凭据来源：{src}\n")
        return run_publisher([sys.executable, str(pub), "--dir", str(target), "--title", a.title], env, target)

    # 单页兜底：没有宿主单页发布器 → 复制到临时目录，经 build_feishu_doc.py（N=1）发布
    if target.suffix.lower() != ".html":
        return degrade(target, "单页经 build_feishu_doc.py 发布时文件须以 .html 结尾", hint=False)
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copy2(str(target), os.path.join(tmp, target.name))
        sys.stderr.write(f"→ 单页发布（未找到宿主单页发布器，改经 {pub.name} 临时目录 N=1），凭据来源：{src}\n")
        return run_publisher([sys.executable, str(pub), "--dir", tmp, "--title", a.title], env, target)


def main():
    ap = argparse.ArgumentParser(
        description="攻略 HTML 统一交付入口：默认只本地交付（打印路径，不联网）；--publish 才上传飞书；--check 只探测能力",
        epilog="退出码：0 成功/本地交付；2 要求发布但前置条件缺失（无凭据/无发布器/缺 FEISHU_BOX_COMPONENT_ID/--doc 不可用）；"
               "3 发布器运行失败；1 目标不存在。详见脚本顶部 docstring。")
    ap.add_argument("target", help="单个 .html 文件（单页）或含多个 .html 的目录（多块）")
    ap.add_argument("--title", default="旅游攻略")
    ap.add_argument("--owner", default=None, help="文档授权对象 open_id（缺省用发布器默认）")
    ap.add_argument("--doc", default=None,
                    help="嵌入已有文档 id（缺省新建）。仅宿主单页发布器支持；多块 / build_feishu_doc.py 路线会明确报错退出 2")
    ap.add_argument("--check", action="store_true", help="只探测发布能力（凭据来源/发布器/FEISHU_BOX_COMPONENT_ID），不发布，恒退出 0")
    ap.add_argument("--publish", action="store_true",
                    help="显式确认上传飞书。默认（不带此参数）只本地交付 HTML，不上传任何外部平台。")
    a = ap.parse_args()

    target = Path(a.target)
    if not target.exists():
        sys.stderr.write(f"🔴 目标不存在：{target}\n")
        return 1
    is_multi = target.is_dir()
    if is_multi and not any(p.suffix.lower() == ".html" for p in target.iterdir()):
        sys.stderr.write(f"🔴 目录内无 *.html（多块交付需要目录含至少一个 .html 块）：{target}\n")
        return 1

    # --check：显式探测能力，此时才读凭据（探测是其本意）。
    if a.check:
        return check(is_multi)

    # 默认本地交付：未显式 --publish 一律不上传，**且完全不读取任何凭据文件**
    # （本地交付不需要凭据；避免无谓触碰 ~/.feishu-cli/config.yaml 等敏感文件）。
    if not a.publish:
        print(f"HTML 已就绪（本地交付）：{target.resolve()}")
        sys.stderr.write(
            "\nℹ️  默认不上传任何外部平台。行程含个人隐私，确认无敏感信息后，"
            "再加 --publish 显式上传飞书（--check 可先探测能力）。\n"
        )
        return 0

    return publish(target, is_multi, a)


if __name__ == "__main__":
    sys.exit(main())
