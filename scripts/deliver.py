#!/usr/bin/env python3
"""deliver.py — 攻略 HTML 的统一交付入口：探测飞书凭据 → 直发飞书文档 / 否则退回 HTML。

设计：HTML 文件是**中间产物**，默认交付形态是**飞书文档链接**。本脚本自动判断：
  - 探测到飞书凭据（feishu-cli / lark-cli / 环境变量任一）→ 调发布器发到妙笔BOX，打印 docx 链接
  - 探测不到 → 优雅降级：打印 HTML 绝对路径 + 一句"怎样才能直发飞书"，不报错崩溃

用法：
  python3 deliver.py <攻略.html> --title "冰岛8天攻略"           # 单页
  python3 deliver.py <blocks目录/> --title "冰岛8天攻略"          # 多块（目录含多个 *.html）
  python3 deliver.py <攻略.html> --title X --owner ou_xxxx        # 指定文档授权对象
  python3 deliver.py <攻略.html> --check                          # 只探测能力，不发布

凭据探测顺序（任一命中即可发）：
  1. 环境变量 FEISHU_APP_ID / FEISHU_APP_SECRET
  2. ~/.feishu-cli/config.yaml         （app_id / app_secret）
  3. ~/.lark-cli/config.json           （apps[0].appId / appSecret）
探测到的凭据会通过环境变量传给发布器，**不落盘、不打印 secret**。

发布器（委托，不重写 API 逻辑）：
  - 单页 → publish_feishu_box.py（妙笔BOX 单块 + 自动 perm add + 返回链接）
  - 多块 → build_feishu_doc.py（有序多块；绕开官方 index:0 倒序坑）
两者位置探测：环境变量 PUBLISH_FEISHU_BOX / 常见候选路径 / 找不到则降级。
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path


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
    """定位单页/多块发布器。返回 Path 或 None（None → 降级交付 HTML，不崩）。

    查找顺序（通用优先，宿主特定兜底）：
      1. 环境变量：单页发布器 PUBLISH_FEISHU_BOX（宿主显式指定）
      2. skill 自带（build_feishu_doc.py 在此目录）
      3. 当前工作目录
      4. 宿主特定候选目录（可选，逗号分隔环境变量 TRAVEL_PUBLISHER_DIRS）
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


def degrade(html_path, reason):
    """无凭据/无发布器时的优雅降级：交付 HTML 文件本身。"""
    p = Path(html_path).resolve()
    print(f"HTML 已就绪（未直发飞书）：{p}")
    sys.stderr.write(
        f"\nℹ️  {reason}\n"
        "   要直发飞书文档，任选其一后重跑：\n"
        "   · 装 feishu-cli 并登录（凭据落 ~/.feishu-cli/config.yaml），或\n"
        "   · 装 lark-cli（凭据落 ~/.lark-cli/config.json），或\n"
        "   · export FEISHU_APP_ID=... FEISHU_APP_SECRET=...\n"
    )
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("target", help="单个 .html 文件（单页）或含多个 .html 的目录（多块）")
    ap.add_argument("--title", default="旅游攻略")
    ap.add_argument("--owner", default=None, help="文档授权对象 open_id（缺省用发布器默认）")
    ap.add_argument("--doc", default=None, help="嵌入已有文档 id（缺省新建）")
    ap.add_argument("--check", action="store_true", help="只探测发布能力，不实际发布")
    ap.add_argument("--publish", action="store_true",
                    help="显式确认上传飞书。默认（不带此参数）只本地交付 HTML，不上传任何外部平台。")
    a = ap.parse_args()

    target = Path(a.target)
    if not target.exists():
        sys.exit(f"🔴 目标不存在：{target}")
    is_multi = target.is_dir()

    # --check：显式探测能力，此时才读凭据（探测是其本意）。
    if a.check:
        aid, sec, src = find_feishu_credentials()
        if aid:
            print(f"✅ 可直发飞书（凭据来源：{src}）")
        else:
            print("❌ 无飞书凭据，交付将退回 HTML 文件")
        pub = find_publisher("build_feishu_doc.py" if is_multi else "publish_feishu_box.py")
        if pub:
            print(f"   发布器：找到 {pub}")
        else:
            print("   发布器：未找到 → 交付将退回 HTML 文件。"
                  "\n     启用直发：设 PUBLISH_FEISHU_BOX=<单页发布器路径>"
                  " 或 TRAVEL_PUBLISHER_DIRS=<含发布器的目录>")
        return

    # 默认本地交付：未显式 --publish 一律不上传，**且完全不读取任何凭据文件**
    # （本地交付不需要凭据；避免无谓触碰 ~/.feishu-cli/config.yaml 等敏感文件）。
    if not a.publish:
        p = Path(target).resolve()
        print(f"HTML 已就绪（本地交付）：{p}")
        sys.stderr.write(
            "\nℹ️  默认不上传任何外部平台。行程含个人隐私，确认无敏感信息后，"
            "再加 --publish 显式上传飞书。\n"
        )
        return 0

    # 只有到这里（显式 --publish）才读凭据。
    aid, sec, src = find_feishu_credentials()
    if not aid:
        return degrade(target, "未探测到飞书凭据（feishu-cli / lark-cli / 环境变量都没有）")

    pub_name = "build_feishu_doc.py" if is_multi else "publish_feishu_box.py"
    pub = find_publisher(pub_name)
    if not pub:
        return degrade(target, f"探测到凭据但找不到发布器 {pub_name}")

    # 凭据传给子进程：只传 publisher 实际需要的白名单变量，不把整个 os.environ 交出去
    # （防把无关密钥/令牌一并暴露给外部 publisher 进程）。
    PASS_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "FEISHU_BASE_URL", "FEISHU_DOC_URL_PREFIX",
                "FEISHU_BOX_COMPONENT_ID", "FEISHU_OWNER_OPENID")
    env = {k: os.environ[k] for k in PASS_ENV if k in os.environ}
    env["FEISHU_APP_ID"] = aid
    env["FEISHU_APP_SECRET"] = sec

    if is_multi:
        # build_feishu_doc.py 要求 --dir（块目录）+ --title；--owner 经 FEISHU_OWNER_OPENID 环境变量传
        cmd = [sys.executable, str(pub), "--dir", str(target), "--title", a.title]
        if a.owner:
            env["FEISHU_OWNER_OPENID"] = a.owner
        sys.stderr.write(f"→ 多块发布（{pub.name}），凭据来源：{src}\n")
    else:
        cmd = [sys.executable, str(pub), str(target), "--title", a.title]
        if a.owner:
            cmd += ["--owner-openid", a.owner]
        if a.doc:
            cmd += ["--doc", a.doc]
        sys.stderr.write(f"→ 单页发布（{pub.name}），凭据来源：{src}\n")

    r = subprocess.run(cmd, env=env, capture_output=True, text=True)
    sys.stderr.write(r.stderr)
    if r.returncode != 0:
        # 发布器已把失败原因写 stderr；这里再降级保住 HTML
        return degrade(target, f"发布器返回非零（{r.returncode}），已保留本地 HTML")

    # 发布器契约：最后一行 stdout = 文档链接
    link = (r.stdout.strip().splitlines() or [""])[-1]
    if link.startswith("http"):
        print(link)
    else:
        sys.stdout.write(r.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
