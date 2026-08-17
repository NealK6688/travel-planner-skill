#!/usr/bin/env python3
"""安全 eval：证明 skill 守住外部副作用边界。纯标准库，不使用真实凭据、不实际上传。

覆盖：
  1. 飞书 BASE URL 严格白名单（密钥不外泄到伪装 host）
  2. deliver 默认本地交付、不读凭据；--publish 才上传
  3. 订票链接注入的 HTML 转义 + URL 协议白名单（防 XSS）
  4. 发布器不从当前工作目录加载（防密钥窃取）

运行：python3 tests/test_security.py
"""
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"


def load_module(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class TestFeishuUrlWhitelist(unittest.TestCase):
    """build_feishu_doc 在 import 时校验 BASE，故用子进程传不同 FEISHU_BASE_URL 观察拒/放。"""
    def _run(self, base):
        env = dict(os.environ, FEISHU_APP_ID="x", FEISHU_APP_SECRET="y",
                   FEISHU_BOX_COMPONENT_ID="z", FEISHU_BASE_URL=base)
        p = subprocess.run([sys.executable, str(SCRIPTS / "build_feishu_doc.py"),
                            "--dir", "/tmp", "--title", "t"],
                           env=env, capture_output=True, text=True)
        return "校验不通过" in (p.stdout + p.stderr)

    def test_legit_hosts_pass(self):
        for u in ("https://open.feishu.cn", "https://open.larksuite.com", "https://open.feishu.cn/"):
            self.assertFalse(self._run(u), f"合法域应放行：{u}")

    def test_attack_urls_rejected(self):
        attacks = [
            "http://open.feishu.cn",                       # 明文降级
            "https://evil.com/https://open.feishu.cn",     # 路径伪装
            "https://evil.com#https://open.feishu.cn",     # fragment 伪装
            "https://open.feishu.cn@evil.com",             # userinfo 伪装
            "https://open.feishu.cn.evil.com",             # 子域伪装
            "https://open.feishu.cn:8443",                 # 异常端口
            "https://open.feishu.cn?x=evil.com",           # query 伪装
        ]
        for u in attacks:
            self.assertTrue(self._run(u), f"伪装 URL 必须被拒：{u}")


class TestDeliverCredentialBoundary(unittest.TestCase):
    def _deliver(self, args):
        env = dict(os.environ)
        p = subprocess.run([sys.executable, str(SCRIPTS / "deliver.py"), *args],
                           env=env, capture_output=True, text=True)
        return p.returncode, p.stdout, p.stderr

    def test_default_is_local_no_upload(self):
        with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False) as f:
            f.write("<html><head><meta charset=utf-8><title>t</title></head><body>x</body></html>")
            html = f.name
        try:
            rc, out, err = self._deliver([html, "--title", "X"])
            self.assertEqual(rc, 0)
            self.assertIn("本地交付", out + err)
            # 默认路径不应出现"上传/发布成功/文档链接"
            self.assertNotIn("http", out.replace(html, ""))
        finally:
            os.unlink(html)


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


if __name__ == "__main__":
    unittest.main(verbosity=2)
