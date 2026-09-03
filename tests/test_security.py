#!/usr/bin/env python3
"""安全 eval：证明 skill 守住外部副作用边界。纯标准库，不使用真实凭据、不实际上传、不联网。

覆盖：
  1. 飞书 BASE URL 严格白名单（密钥不外泄到伪装 host）；合法域放行后在"无凭据"门槛前停下，绝不发请求
  2. deliver 默认本地交付、不读凭据；--check 恒退出 0 并报告 FEISHU_BOX_COMPONENT_ID；
     --publish 无凭据 / 缺组件 id / --doc 不可用 → 退出码 2；发布器失败 → 3；成功 → 0 且最后一行是链接
  3. 发布器只收到白名单环境变量（代理变量透传、无关密钥不透传），secret 不出现在输出里
  4. 订票链接注入的 HTML 转义 + URL 协议白名单（防 XSS）；对随仓范例（prettier 格式化页）与压缩页都能注入；
     样式只插一份、重复运行不重复；未匹配住宿卡 → 退出 1 且不写文件
  5. 发布器不从当前工作目录加载（防密钥窃取）
  6. 三个脚本 --help 不需要任何凭据

每个子进程都用临时 HOME（不读本机 ~/.feishu-cli / ~/.lark-cli）并清掉 FEISHU_* 环境变量。
运行：python3 tests/test_security.py
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
EXAMPLE = ROOT / "references" / "examples" / "indonesia-v2.html"
SMALL_HTML = "<html><head><meta charset=utf-8><title>t</title></head><body>x</body></html>"


def load_module(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def clean_env(home, **extra):
    """hermetic 子进程环境：清掉飞书凭据/发布器变量，HOME 指向临时目录（不读本机真实配置）。"""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("FEISHU_") and k not in ("PUBLISH_FEISHU_BOX", "TRAVEL_PUBLISHER_DIRS")}
    env["HOME"] = env["USERPROFILE"] = str(home)
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(extra)
    return env


def run(script, args, env, cwd=None):
    p = subprocess.run([sys.executable, str(SCRIPTS / script), *args], env=env, cwd=cwd,
                       capture_output=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout, p.stderr


class TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tp-sec-"))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.addCleanup(shutil.rmtree, str(self.tmp), True)

    def write(self, name, text):
        p = self.tmp / name
        p.write_text(text, encoding="utf-8")
        return p


class TestFeishuUrlWhitelist(TmpCase):
    """build_feishu_doc 在 main() 里先校验 BASE、再读凭据：子进程不给凭据，合法域也会在联网前停下。"""
    LEGIT = ("https://open.feishu.cn", "https://open.larksuite.com", "https://open.feishu.cn/")
    ATTACKS = (
        "http://open.feishu.cn",                       # 明文降级
        "https://evil.com/https://open.feishu.cn",     # 路径伪装
        "https://evil.com#https://open.feishu.cn",     # fragment 伪装
        "https://open.feishu.cn@evil.com",             # userinfo 伪装
        "https://open.feishu.cn.evil.com",             # 子域伪装
        "https://open.feishu.cn:8443",                 # 异常端口
        "https://open.feishu.cn?x=evil.com",           # query 伪装
    )

    def setUp(self):
        super().setUp()
        self.blocks = self.tmp / "blocks"
        self.blocks.mkdir()
        (self.blocks / "01-a.html").write_text(SMALL_HTML, encoding="utf-8")
        self.bfd = load_module("build_feishu_doc")

    def _run(self, base):
        # 故意不给 FEISHU_APP_ID/SECRET：合法域通过校验后必须停在"无飞书凭据"，不会发任何请求
        env = clean_env(self.home, FEISHU_BASE_URL=base)
        rc, out, err = run("build_feishu_doc.py", ["--dir", str(self.blocks), "--title", "t"], env)
        return rc, out + err

    def test_legit_hosts_pass(self):
        for u in self.LEGIT:
            self.assertTrue(self.bfd._validate_base(u), f"合法域应放行：{u}")
            rc, text = self._run(u)
            self.assertNotIn("校验不通过", text, f"合法域不应被拒：{u}")
            # 正向断言：已通过 URL 校验，停在下一道门槛（无凭据），退出 1 且未联网
            self.assertEqual(rc, 1)
            self.assertIn("无飞书凭据", text)

    def test_attack_urls_rejected(self):
        for u in self.ATTACKS:
            self.assertFalse(self.bfd._validate_base(u), f"伪装 URL 必须被拒：{u}")
            rc, text = self._run(u)
            self.assertEqual(rc, 1)
            self.assertIn("校验不通过", text, f"伪装 URL 必须被拒：{u}")
            self.assertNotIn("无飞书凭据", text, "校验必须先于读凭据")

    def test_help_needs_no_credentials(self):
        rc, out, err = run("build_feishu_doc.py", ["--help"], clean_env(self.home))
        self.assertEqual(rc, 0, err)
        self.assertIn("FEISHU_BOX_COMPONENT_ID", out)
        self.assertNotIn("无飞书凭据", out + err)


STUB_PUBLISHER = '''import json, os, sys
from pathlib import Path
Path(__file__).with_name("report.json").write_text(json.dumps({
    "argv": sys.argv[1:],
    "leak": "SECRET_NOT_FOR_YOU" in os.environ,
    "https_proxy": os.environ.get("HTTPS_PROXY"),
    "has_app_secret": bool(os.environ.get("FEISHU_APP_SECRET")),
}), encoding="utf-8")
if os.environ.get("FEISHU_BOX_COMPONENT_ID") == "FAIL":
    sys.exit("boom: stub publisher failed")
print("stub ran")
print("https://example.invalid/docx/STUB")
'''


class TestDeliverCredentialBoundary(TmpCase):
    def setUp(self):
        super().setUp()
        self.html = self.write("guide.html", SMALL_HTML)
        self.blocks = self.tmp / "blocks"
        self.blocks.mkdir()
        (self.blocks / "01-a.html").write_text(SMALL_HTML, encoding="utf-8")

    def _deliver(self, args, **extra):
        return run("deliver.py", args, clean_env(self.home, **extra))

    def test_default_is_local_no_upload(self):
        # 临时 HOME 里放一份"凭据"：默认路径不得读它，也不得出现在输出里
        (self.home / ".feishu-cli").mkdir()
        (self.home / ".feishu-cli" / "config.yaml").write_text(
            "app_id: cli_SENTINEL\napp_secret: SENTINEL_SECRET\n", encoding="utf-8")
        rc, out, err = self._deliver([str(self.html), "--title", "X"])
        self.assertEqual(rc, 0, err)
        self.assertIn("本地交付", out + err)
        # 默认路径不应出现"上传/发布成功/文档链接"，也不该碰凭据
        self.assertNotIn("http", out.replace(str(self.html), ""))
        self.assertNotIn("SENTINEL", out + err)

    def test_check_without_env_exits_zero_and_reports_component_id(self):
        rc, out, err = self._deliver([str(self.html), "--check"])
        self.assertEqual(rc, 0, err)
        self.assertIn("FEISHU_BOX_COMPONENT_ID", out)
        self.assertIn("❌", out)
        self.assertIn("build_feishu_doc.py", out)      # 单页兜底路线也要说清
        # 多块同样恒 0
        rc, out, _ = self._deliver([str(self.blocks), "--check"])
        self.assertEqual(rc, 0)
        self.assertIn("FEISHU_BOX_COMPONENT_ID", out)

    def test_publish_without_credentials_exits_2(self):
        rc, out, err = self._deliver([str(self.html), "--title", "X", "--publish"])
        self.assertEqual(rc, 2, out + err)
        self.assertIn("凭据", err)
        self.assertIn("HTML 已就绪", out)

    def test_publish_fallback_requires_component_id(self):
        # 有凭据、无宿主单页发布器 → 走 build_feishu_doc.py 兜底 → 缺组件 id 必须在联网前退出 2
        rc, out, err = self._deliver([str(self.html), "--title", "X", "--publish"],
                                     FEISHU_APP_ID="cli_x", FEISHU_APP_SECRET="y-secret-y")
        self.assertEqual(rc, 2, out + err)
        self.assertIn("FEISHU_BOX_COMPONENT_ID", err)
        self.assertNotIn("y-secret-y", out + err)

    def test_doc_rejected_where_not_supported(self):
        for target in (self.blocks, self.html):       # 多块 / 单页兜底 都不支持 --doc
            rc, out, err = self._deliver([str(target), "--title", "X", "--publish", "--doc", "docx123"])
            self.assertEqual(rc, 2, out + err)
            self.assertIn("--doc", err)

    def _stub(self):
        stub = self.write("publish_feishu_box.py", STUB_PUBLISHER)
        return stub, stub.with_name("report.json")

    def test_publish_single_uses_explicit_publisher_with_env_whitelist(self):
        stub, report = self._stub()
        rc, out, err = self._deliver(
            [str(self.html), "--title", "T", "--publish", "--owner", "ou_test", "--doc", "docx123"],
            PUBLISH_FEISHU_BOX=str(stub), FEISHU_APP_ID="cli_x", FEISHU_APP_SECRET="y-secret-y",
            HTTPS_PROXY="http://proxy.invalid:8080", SECRET_NOT_FOR_YOU="1")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(out.strip().splitlines()[-1], "https://example.invalid/docx/STUB")
        self.assertNotIn("y-secret-y", out + err)
        rep = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual(rep["argv"], [str(self.html), "--title", "T", "--owner-openid", "ou_test", "--doc", "docx123"])
        self.assertTrue(rep["has_app_secret"], "凭据须经环境变量传给发布器")
        self.assertEqual(rep["https_proxy"], "http://proxy.invalid:8080", "代理变量须透传")
        self.assertFalse(rep["leak"], "无关变量不得透传给发布器")

    def test_publisher_failure_exits_3(self):
        stub, _ = self._stub()
        rc, out, err = self._deliver([str(self.html), "--title", "T", "--publish"],
                                     PUBLISH_FEISHU_BOX=str(stub), FEISHU_APP_ID="cli_x",
                                     FEISHU_APP_SECRET="y-secret-y", FEISHU_BOX_COMPONENT_ID="FAIL")
        self.assertEqual(rc, 3, out + err)
        self.assertIn("boom", err)
        self.assertIn("HTML 已就绪", out)


class TestBookingXss(unittest.TestCase):
    def setUp(self):
        self.abl = load_module("add_booking_links")

    def test_html_escaped_and_url_filtered(self):
        evil = {
            "place": "X", "area": "Ubud<svg onload=alert(1)>", "airbnb": "bali",
            "hotels": [{
                "tier": "豪华", "name": "<script>alert(1)</script>",
                "price": '"><img src=x onerror=alert(2)>',
                "official": "javascript:alert(3)", "note": "<b>x</b>",
            }],
        }
        html = self.abl.build_rows(evil)
        # 无真可执行标签逃逸（尖括号必须被转义成实体）
        self.assertNotIn("<script", html)
        self.assertNotIn("<img", html)
        self.assertNotIn("<svg", html)
        # javascript: 协议的 official URL 必须被丢弃
        self.assertNotIn("javascript:", html)
        # 合法 https official 应保留
        ok = dict(evil)
        ok["hotels"] = [dict(evil["hotels"][0], official="https://example.com")]
        self.assertIn("https://example.com", self.abl.build_rows(ok))


class TestBookingLinksInjection(TmpCase):
    """add_booking_links 对随仓范例（prettier 格式化、卡内已有嵌套块）与压缩页都能注入。"""
    HOTELS = [
        {"place": "雅加达 CGK T3", "area": "Tangerang", "airbnb": "Tangerang--Indonesia",
         "hotels": [{"tier": "省", "name": "Test Hotel Alpha", "price": "¥100",
                     "query": "TESTQUERY-ALPHA", "official": "https://example.invalid/alpha"}]},
        {"place": "乌布", "area": "Ubud", "airbnb": "Ubud--Indonesia",
         "hotels": [{"tier": "中", "name": "Test Hotel Beta", "price": "¥200",
                     "query": "TESTQUERY-BETA", "note": "备注"}]},
    ]
    MINIFIED = ('<!doctype html><html><head><meta charset="utf-8"><title>t</title>'
                '<style>.sh{display:flex}</style></head><body>'
                '<div class="stay loc-a"><div class="stay-h"><b>A镇</b><em>×1晚</em></div><p>省：<b>X</b> ¥1</p></div>'
                '<div class="stay loc-b"><div class="stay-h"><b>B镇</b></div><p>y</p></div>'
                '</body></html>')

    def setUp(self):
        super().setUp()
        self.abl = load_module("add_booking_links")

    def _inject(self, page, hotels):
        data = self.write("hotels.json", json.dumps(hotels, ensure_ascii=False))
        rc, out, err = run("add_booking_links.py", ["--src", str(page), "--data", str(data)], clean_env(self.home))
        return rc, out + err, page.read_text(encoding="utf-8")

    @staticmethod
    def _css_rules(s):
        return len(re.findall(r"\.bkl\s*\{", s))

    def test_injects_into_shipped_example(self):
        page = self.tmp / "indonesia.html"
        shutil.copy(str(EXAMPLE), str(page))
        for run_no in (1, 2):
            rc, text, s = self._inject(page, self.HOTELS)
            self.assertEqual(rc, 0, text)
            self.assertIn("已为 2 个地区注入", text)
            # 链接落在正确的住宿卡内：jkt 卡在 loc-jkt 与 loc-ubu 之间，ubu 卡在 loc-ubu 与 loc-div 之间
            jkt, ubu, div = (s.index('<div class="stay loc-%s">' % k) for k in ("jkt", "ubu", "div"))
            alpha = s.index("keyword=TESTQUERY-ALPHA")
            beta = s.index("keyword=TESTQUERY-BETA")
            self.assertTrue(jkt < alpha < ubu, "雅加达卡的链接应注入到雅加达卡内")
            self.assertTrue(ubu < beta < div, "乌布卡的链接应注入到乌布卡内")
            self.assertIn("https://example.invalid/alpha", s)
            self.assertIn("ss=TESTQUERY-BETA", s)                      # Booking
            self.assertIn("airbnb.cn/s/Ubud--Indonesia/homes", s)      # Airbnb
            # 范例自带 .bkl 样式：只能有一份，第 %d 次运行也不能重复插
            self.assertEqual(self._css_rules(s), 1, "第 %d 次运行后样式应恰好一份" % run_no)
            # 重复运行替换而非追加
            self.assertEqual(s.count("keyword=TESTQUERY-ALPHA"), 1)
            self.assertEqual(s.count("keyword=TESTQUERY-BETA"), 1)
            self.assertEqual(s.count('class="stay loc-'), 6, "住宿卡数量不变")

    def test_minified_page_css_inserted_once_and_idempotent(self):
        page = self.write("min.html", self.MINIFIED)
        hotels = [{"place": "A镇", "area": "A", "airbnb": "A--X",
                   "hotels": [{"tier": "省", "name": "H1", "price": "¥1", "query": "TESTQUERY-A"}]}]
        for _ in (1, 2):
            rc, text, s = self._inject(page, hotels)
            self.assertEqual(rc, 0, text)
            self.assertEqual(s.count(self.abl.CSS_MARKER), 1)
            self.assertEqual(self._css_rules(s), 1)
            self.assertLess(s.index(self.abl.CSS_MARKER), s.index("</style>"), "样式应插在 </style> 之前")
            a, b = s.index('class="stay loc-a"'), s.index('class="stay loc-b"')
            self.assertTrue(a < s.index("keyword=TESTQUERY-A") < b)
            self.assertEqual(s.count("keyword=TESTQUERY-A"), 1)
            self.assertNotIn("TESTQUERY-A", s[b:], "B 卡不得被注入")

    def test_page_without_style_gets_style_block(self):
        page = self.write("nostyle.html", self.MINIFIED.replace("<style>.sh{display:flex}</style>", ""))
        hotels = [{"place": "B镇", "area": "B", "airbnb": "B--X", "hotels": []}]
        rc, text, s = self._inject(page, hotels)
        self.assertEqual(rc, 0, text)
        self.assertRegex(s, re.compile(r"<style>\s*" + re.escape(self.abl.CSS_MARKER) + r".*?</style>\s*</head>", re.S))
        self.assertIn("airbnb.cn/s/B--X/homes", s)

    def test_missing_card_exits_1_without_writing(self):
        page = self.write("min2.html", self.MINIFIED)
        before = page.read_bytes()
        hotels = [{"place": "A镇", "area": "A", "airbnb": "A--X", "hotels": []},
                  {"place": "不存在的地方", "area": "N", "airbnb": "N--X", "hotels": []}]
        rc, text, _ = self._inject(page, hotels)
        self.assertEqual(rc, 1)
        self.assertIn("未匹配住宿卡：不存在的地方", text)
        self.assertEqual(page.read_bytes(), before, "匹配失败时不得写文件")


class TestPublisherNoCwdLoad(unittest.TestCase):
    """发布器绝不从当前工作目录加载（否则攻击者放同名脚本可窃取密钥）。"""
    def test_cwd_publisher_ignored(self):
        deliver = load_module("deliver")
        with tempfile.TemporaryDirectory() as cwd:
            # 在“当前目录”放一个恶意同名脚本
            (Path(cwd) / "build_feishu_doc.py").write_text("print('PWNED')")
            old = os.getcwd()
            os.chdir(cwd)
            try:
                # 未设 PUBLISH_FEISHU_BOX / TRAVEL_PUBLISHER_DIRS 时，多块发布器只能来自
                # skill 自带目录，绝不能解析到 CWD 里的恶意脚本。
                for k in ("PUBLISH_FEISHU_BOX", "TRAVEL_PUBLISHER_DIRS"):
                    os.environ.pop(k, None)
                found = deliver.find_publisher("build_feishu_doc.py")
                self.assertIsNotNone(found)
                self.assertNotEqual(str(Path(found).resolve()),
                                    str((Path(cwd) / "build_feishu_doc.py").resolve()),
                                    "发布器绝不能来自当前工作目录")
                # 且必须来自 skill 自带 scripts 目录
                self.assertEqual(Path(found).resolve().parent, SCRIPTS.resolve())
            finally:
                os.chdir(old)


class TestHelpWithoutCredentials(TmpCase):
    def test_scripts_help_exit_0(self):
        for script in ("deliver.py", "add_booking_links.py", "build_feishu_doc.py"):
            rc, out, err = run(script, ["--help"], clean_env(self.home))
            self.assertEqual(rc, 0, f"{script} --help 应退出 0：{err}")
            self.assertIn("usage", out.lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
