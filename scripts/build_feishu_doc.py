#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""有序多块飞书文档发布器：每块 = 标题块 + 妙笔BOX 块，按顺序追加到文档末尾，最后回读校验顺序。
（官方单页发布器固定 index:0，多块会倒序，故自建有序追加。目录内只有 1 个 html 时就是单页发布。）

用法：
  python3 build_feishu_doc.py --dir <含 *.html 的目录> --title "文档标题"
  块顺序 = 目录内文件名排序（建议 01-xxx.html / 02-xxx.html 前缀）。
  每块标题取自 HTML 的 <title>，缺失则用文件名。
  stdout：第一行「文档: <链接>」，随后每块大小与回读校验结果。--help 不需要任何凭据。

环境变量（全部读环境，无租户硬编码）：
  FEISHU_APP_ID / FEISHU_APP_SECRET   必填。飞书应用凭据；未设则读 ~/.feishu-cli/config.yaml 的 app_id/app_secret
  FEISHU_BOX_COMPONENT_ID             必填。妙笔BOX（add_ons，block_type 40）的 component_type_id。
                                      **租户特定**：不同飞书/Lark 租户的 id 不同，且租户须已安装该组件；
                                      本脚本无法探测或推导，须由租户管理员 / 宿主环境提供。缺失即退出 1。
  FEISHU_OWNER_OPENID                 可选。文档授权对象 open_id。应用建的文档默认 owner 是应用自身，
                                      设了才给该用户 full_access，否则用户可能打不开
  FEISHU_BASE_URL                     可选。API base，缺省 https://open.feishu.cn；只允许
                                      https://open.feishu.cn 或 https://open.larksuite.com（严格校验，防 app_secret 外泄）
  FEISHU_DOC_URL_PREFIX               可选。输出文档链接前缀，缺省 https://feishu.cn/docx/

退出码：0 成功；1 参数 / 凭据 / URL 校验 / 网络 / API 错误（单行中文提示，无 traceback）。
"""
import argparse
import http.client
import io
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit as _urlsplit

# 安全：BASE 会收到 app_secret（换 token）。用 urlsplit 严格校验，防密钥被发去任意 host。
# 后缀字符串匹配不够——http:// 降级、路径伪装(evil.com/https://open.feishu.cn)、
# fragment/userinfo 伪装都能骗过 endswith。必须精确解析各组件。
_ALLOWED_HOSTS = ('open.feishu.cn', 'open.larksuite.com')
DEFAULT_BASE = 'https://open.feishu.cn'
BASE = DEFAULT_BASE          # main() 里按 FEISHU_BASE_URL 校验后赋值
TIMEOUT = 60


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


def api(method, path, tok=None, body=None):
    """调飞书 OpenAPI，返回解析后的 JSON。超时重试 1 次；网络错误 / 非 JSON 响应 → 单行中文提示、退出 1。"""
    h = {'Content-Type': 'application/json; charset=utf-8'}
    if tok:
        h['Authorization'] = 'Bearer ' + tok
    data = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
    where = '%s %s' % (method, path)
    raw = None
    for attempt in (1, 2):
        req = urllib.request.Request(BASE + path, method=method, data=data, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                raw = resp.read()
            break
        except urllib.error.HTTPError as e:      # 飞书对业务错误也返回 4xx/5xx + JSON body，照常解析
            raw = e.read()
            break
        except (socket.timeout, TimeoutError):   # 读超时（3.10+ 两者同类）
            if attempt == 1:
                time.sleep(1)
                continue
            sys.exit('🔴 飞书 API 超时（已重试 1 次）：%s。检查网络 / 代理（HTTPS_PROXY）后重跑' % where)
        except urllib.error.URLError as e:       # 连接失败 / DNS / 连接超时 / TLS
            if isinstance(e.reason, (socket.timeout, TimeoutError)) and attempt == 1:
                time.sleep(1)
                continue
            sys.exit('🔴 飞书 API 连不上（%s）：%s。检查网络 / 代理（HTTPS_PROXY）/ FEISHU_BASE_URL 后重跑'
                     % (where, e.reason))
        except (http.client.HTTPException, OSError) as e:   # 连接被重置 / 响应不完整 等
            sys.exit('🔴 飞书 API 连接异常（%s）：%s' % (where, e))
    try:
        return json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        sys.exit('🔴 飞书 API 返回非 JSON（%s）：%r。多半是代理 / 网关拦截页，检查网络与 FEISHU_BASE_URL'
                 % (where, raw[:200]))


def need(r, what):
    if not isinstance(r, dict) or r.get('code') != 0:
        sys.exit('🔴 %s 失败: %s' % (what, r))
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


def main(argv=None):
    global BASE
    ap = argparse.ArgumentParser(
        description='有序多块飞书文档发布器：目录内每个 *.html 变成「标题块 + 妙笔BOX 块」，按文件名顺序追加',
        epilog='需要环境变量 FEISHU_APP_ID/FEISHU_APP_SECRET（或 ~/.feishu-cli/config.yaml）和 '
               'FEISHU_BOX_COMPONENT_ID（妙笔BOX 组件 id，租户特定，由租户管理员提供）；'
               '可选 FEISHU_OWNER_OPENID / FEISHU_BASE_URL / FEISHU_DOC_URL_PREFIX。详见脚本顶部 docstring。')
    ap.add_argument('--dir', required=True, help='含 *.html 块的目录（1 个文件即单页）')
    ap.add_argument('--title', default='多块文档', help='飞书文档标题')
    args = ap.parse_args(argv)

    # 先校验 API base（密钥只能发往飞书/Lark 官方域），再读凭据。
    BASE = os.environ.get('FEISHU_BASE_URL', DEFAULT_BASE)
    if not _validate_base(BASE):
        sys.exit(f'🔴 FEISHU_BASE_URL 校验不通过（只允许 https://{{{",".join(_ALLOWED_HOSTS)}}}，'
                 f'无端口/路径/query/fragment/userinfo）：{BASE}\n'
                 f'   app_secret 只应发给飞书/Lark 官方域，拒绝发往其他地址。')
    urlp = os.environ.get('FEISHU_DOC_URL_PREFIX', 'https://feishu.cn/docx/')
    component = os.environ.get('FEISHU_BOX_COMPONENT_ID', '')
    owner = os.environ.get('FEISHU_OWNER_OPENID', '')

    aid, sec = load_credentials()
    if not component:
        sys.exit('🔴 未设 FEISHU_BOX_COMPONENT_ID（妙笔BOX 组件 id，租户特定，须由租户管理员 / 宿主环境提供）'
                 '——无法创建 BOX 块')
    if not os.path.isdir(args.dir):
        sys.exit('🔴 不是目录：%s' % args.dir)
    files = sorted(f for f in os.listdir(args.dir) if f.lower().endswith('.html'))
    if not files:
        sys.exit('🔴 目录内无 *.html：%s' % args.dir)
    titles = [(f, title_of(os.path.join(args.dir, f), os.path.splitext(f)[0])) for f in files]

    tok = need(api('POST', '/open-apis/auth/v3/tenant_access_token/internal',
                   body={'app_id': aid, 'app_secret': sec}), '取 token').get('tenant_access_token')
    if not tok:
        sys.exit('🔴 取 token 失败：响应里没有 tenant_access_token')

    doc = need(api('POST', '/open-apis/docx/v1/documents', tok, {'title': args.title}), '建文档')
    did = (doc.get('data') or {}).get('document', {}).get('document_id')
    if not did:
        sys.exit('🔴 建文档失败：响应里没有 document_id：%s' % doc)
    # 授权对象可选：应用建的文档默认 owner 是应用自身，设 FEISHU_OWNER_OPENID 才给用户 full_access
    if owner:
        need(api('POST', '/open-apis/drive/v1/permissions/%s/members?type=docx&need_notification=false' % did,
                 tok, {'member_type': 'openid', 'member_id': owner, 'perm': 'full_access'}), '授权')
    print('文档:', urlp + did)

    idx = 0
    for fn, title in titles:
        html = io.open(os.path.join(args.dir, fn), encoding='utf-8').read()
        need(api('POST', '/open-apis/docx/v1/documents/%s/blocks/%s/children' % (did, did), tok,
                 {'index': idx, 'children': [
                     {'block_type': 4, 'heading2': {'elements': [{'text_run': {'content': title}}], 'style': {}}}]}),
             '标题 ' + title)
        idx += 1
        need(api('POST', '/open-apis/docx/v1/documents/%s/blocks/%s/children' % (did, did), tok,
                 {'index': idx, 'children': [
                     {'block_type': 40, 'add_ons': {'component_type_id': component,
                                                    'record': json.dumps({'html': html}, ensure_ascii=False)}}]}),
             'BOX ' + title)
        idx += 1
        print('  %-34s %6.1f KB' % (title, len(html.encode('utf-8')) / 1024))
        time.sleep(.3)

    # ---- 回读校验：标题顺序 + 每个 BOX 内嵌 HTML 的 <title> 是否与前一个标题配对 ----
    d = need(api('GET', '/open-apis/docx/v1/documents/%s/blocks?page_size=500' % did, tok), '回读')
    items = [b for b in (d.get('data') or {}).get('items', []) if b.get('block_type') in (4, 40)]
    ok = len(items) == 2 * len(titles)
    for i in range(0, len(items) - 1, 2):
        h, box = items[i], items[i + 1]
        ht = ''.join(e.get('text_run', {}).get('content', '') for e in h.get('heading2', {}).get('elements', []))
        rec = box.get('add_ons', {}).get('record', '')
        m = re.search(r'<title>(.*?)</title>', rec)
        bt = m.group(1) if m else '(取不到)'
        mark = '✔' if i // 2 < len(titles) and ht[:2] == titles[i // 2][1][:2] else '✘'
        if mark == '✘':
            ok = False
        print('%s %-34s ← %s' % (mark, ht, bt))
    print('\n顺序校验:', 'OK' if ok else '仍有错位', '| 块数', len(items))
    return 0


if __name__ == '__main__':
    sys.exit(main())
