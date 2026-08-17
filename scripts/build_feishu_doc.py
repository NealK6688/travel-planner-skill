#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""有序多块飞书文档发布器：每块 = 标题块 + 妙笔BOX 块，顺序追加到文档末尾。
（单页发布器 index 固定会把多块倒序，故自建有序追加 + 回读校验。）

用法：
  python3 build_feishu_doc.py --dir <含多个 *.html 的目录> --title "文档标题"
  块顺序 = 目录内文件名排序（建议 01-xxx.html / 02-xxx.html 前缀）。
  每块标题取自 HTML 的 <title>，缺失则用文件名。

环境变量（全部无默认硬编码，跨租户可移植）：
  FEISHU_APP_ID / FEISHU_APP_SECRET   飞书应用凭据（或从 ~/.feishu-cli/config.yaml 读）
  FEISHU_BASE_URL                     API base，缺省 https://open.feishu.cn
  FEISHU_DOC_URL_PREFIX               文档链接前缀，缺省 https://feishu.cn/docx/
  FEISHU_BOX_COMPONENT_ID             妙笔BOX 组件 id（租户特定，必填才能发 BOX）
  FEISHU_OWNER_OPENID                 文档授权对象 open_id（可选；不填则不额外授权）
"""
import argparse, json, io, os, re, sys, time, urllib.request, urllib.error

BASE = os.environ.get('FEISHU_BASE_URL', 'https://open.feishu.cn')
# 安全：BASE 会收到 app_secret（换 token）。用 urlsplit 严格校验，防密钥被发去任意 host。
# 后缀字符串匹配不够——http:// 降级、路径伪装(evil.com/https://open.feishu.cn)、
# fragment/userinfo 伪装都能骗过 endswith。必须精确解析各组件。
from urllib.parse import urlsplit as _urlsplit
_ALLOWED_HOSTS = ('open.feishu.cn', 'open.larksuite.com')
def _validate_base(u):
    try:
        p = _urlsplit(u)
    except ValueError:
        return False
    return (
        p.scheme == 'https'                    # 必须 HTTPS（拒 http 明文降级）
        and p.hostname in _ALLOWED_HOSTS       # 精确 hostname（拒子域/路径伪装）
        and not p.username and not p.password  # 无 userinfo（拒 @evil.com）
        and p.port in (None, 443)              # 无异常端口
        and p.path in ('', '/')                # 无路径（拒 /https://... 伪装）
        and not p.query and not p.fragment     # 无 query/fragment 伪装
    )
if not _validate_base(BASE):
    import sys as _sys
    _sys.exit(f'🔴 FEISHU_BASE_URL 校验不通过（只允许 https://{{{",".join(_ALLOWED_HOSTS)}}}，'
              f'无端口/路径/query/fragment/userinfo）：{BASE}\n'
              f'   app_secret 只应发给飞书/Lark 官方域，拒绝发往其他地址。')
URLP = os.environ.get('FEISHU_DOC_URL_PREFIX', 'https://feishu.cn/docx/')
COMPONENT = os.environ.get('FEISHU_BOX_COMPONENT_ID', '')
OWNER = os.environ.get('FEISHU_OWNER_OPENID', '')


def load_credentials():
    aid = os.environ.get('FEISHU_APP_ID')
    sec = os.environ.get('FEISHU_APP_SECRET')
    if aid and sec:
        return aid, sec
    p = os.path.expanduser('~/.feishu-cli/config.yaml')
    if os.path.isfile(p):
        cfg = io.open(p, encoding='utf-8').read()
        m_a = re.search(r'app_id:\s*"?([\w-]+)', cfg)
        m_s = re.search(r'app_secret:\s*"?([\w-]+)', cfg)
        if m_a and m_s:
            return m_a.group(1), m_s.group(1)
    sys.exit('🔴 无飞书凭据：设 FEISHU_APP_ID/FEISHU_APP_SECRET 或填 ~/.feishu-cli/config.yaml')


AID, SEC = load_credentials()

def api(method, path, tok=None, body=None):
    h = {'Content-Type': 'application/json; charset=utf-8'}
    if tok:
        h['Authorization'] = 'Bearer ' + tok
    req = urllib.request.Request(BASE + path, method=method,
                                 data=json.dumps(body, ensure_ascii=False).encode() if body is not None else None,
                                 headers=h)
    try:
        return json.loads(urllib.request.urlopen(req, timeout=60).read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read())

def need(r, what):
    if r.get('code') != 0:
        sys.exit('%s 失败: %s' % (what, r))
    return r


def title_of(path, fallback):
    """块标题优先取 HTML 的 <title>，缺失则用去扩展名的文件名。"""
    try:
        html = io.open(path, encoding='utf-8').read()
        m = re.search(r'<title>(.*?)</title>', html)
        if m and m.group(1).strip():
            return m.group(1).strip()
    except OSError:
        pass
    return fallback


ap = argparse.ArgumentParser()
ap.add_argument('--dir', required=True, help='含多个 *.html 块的目录')
ap.add_argument('--title', default='多块文档', help='飞书文档标题')
args = ap.parse_args()

if not COMPONENT:
    sys.exit('🔴 未设 FEISHU_BOX_COMPONENT_ID（妙笔BOX 组件 id，租户特定）——无法创建 BOX 块')
files = sorted(f for f in os.listdir(args.dir) if f.lower().endswith('.html'))
if not files:
    sys.exit('🔴 目录内无 *.html：%s' % args.dir)
TITLES = [(f, title_of(os.path.join(args.dir, f), os.path.splitext(f)[0])) for f in files]
DIR = args.dir

tok = need(api('POST', '/open-apis/auth/v3/tenant_access_token/internal',
               body={'app_id': AID, 'app_secret': SEC}), '取 token')['tenant_access_token']

doc = need(api('POST', '/open-apis/docx/v1/documents', tok, {'title': args.title}), '建文档')
DID = doc['data']['document']['document_id']
# 授权对象可选：应用建的文档默认 owner 是应用自身，设 FEISHU_OWNER_OPENID 才给用户 full_access
if OWNER:
    need(api('POST', '/open-apis/drive/v1/permissions/%s/members?type=docx&need_notification=false' % DID,
             tok, {'member_type': 'openid', 'member_id': OWNER, 'perm': 'full_access'}), '授权')
print('文档:', URLP + DID)

idx = 0
for fn, title in TITLES:
    html = io.open(os.path.join(DIR, fn), encoding='utf-8').read()
    need(api('POST', '/open-apis/docx/v1/documents/%s/blocks/%s/children' % (DID, DID), tok,
             {'index': idx, 'children': [
                 {'block_type': 4, 'heading2': {'elements': [{'text_run': {'content': title}}], 'style': {}}}]}),
         '标题 ' + title)
    idx += 1
    need(api('POST', '/open-apis/docx/v1/documents/%s/blocks/%s/children' % (DID, DID), tok,
             {'index': idx, 'children': [
                 {'block_type': 40, 'add_ons': {'component_type_id': COMPONENT,
                                                'record': json.dumps({'html': html}, ensure_ascii=False)}}]}),
         'BOX ' + title)
    idx += 1
    print('  %-34s %6.1f KB' % (title, len(html.encode()) / 1024))
    time.sleep(.3)

# ---- 回读校验：标题顺序 + 每个 BOX 内嵌 HTML 的 <title> 是否与前一个标题配对 ----
d = need(api('GET', '/open-apis/docx/v1/documents/%s/blocks?page_size=500' % DID, tok), '回读')
items = [b for b in d['data']['items'] if b['block_type'] in (4, 40)]
ok = True
for i in range(0, len(items), 2):
    h, box = items[i], items[i + 1]
    ht = ''.join(e.get('text_run', {}).get('content', '') for e in h.get('heading2', {}).get('elements', []))
    rec = box.get('add_ons', {}).get('record', '')
    m = re.search(r'<title>(.*?)</title>', rec)
    bt = m.group(1) if m else '(取不到)'
    mark = '✔' if ht[:2] == TITLES[i // 2][1][:2] else '✘'
    if mark == '✘':
        ok = False
    print('%s %-34s ← %s' % (mark, ht, bt))
print('\n顺序校验:', 'OK' if ok else '仍有错位', '| 块数', len(items))
