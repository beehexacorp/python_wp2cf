"""Shared helpers for the wp2cf pipeline (Python edition). Python 3.11+, stdlib HTTP. Mirrors php_wp2cf lib/util.php."""
from __future__ import annotations

import gzip
import hashlib
import html.entities as htmlentities
import json
import os
import re
import shutil
import socket
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor

UA = 'Mozilla/5.0 (compatible; wp2cf-migrator/1.0)'

# like CURLOPT_IPRESOLVE_V4 in the PHP edition (broken IPv6 on some hosts)
_orig_gai = socket.getaddrinfo
def _gai_v4(host, port, family=0, *a, **k):
    res = _orig_gai(host, port, socket.AF_INET, *a, **k)
    return res or _orig_gai(host, port, family, *a, **k)
socket.getaddrinfo = _gai_v4


def logmsg(*a: str) -> None:
    sys.stderr.write('[wp2cf] ' + ' '.join(str(x) for x in a) + '\n')
    sys.stderr.flush()


def fail(m: str, code: int = 1):
    sys.stderr.write(m + '\n')
    sys.exit(code)


def cli_args(argv: list[str] | None = None) -> dict:
    """--key value | --key=value | --flag ; positionals in o['_']"""
    argv = sys.argv[1:] if argv is None else argv
    o: dict = {'_': []}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a.startswith('--'):
            kv = a[2:].split('=', 1)
            if len(kv) == 2:
                o[kv[0]] = kv[1]
            elif i + 1 < len(argv) and not argv[i + 1].startswith('--'):
                i += 1
                o[kv[0]] = argv[i]
            else:
                o[kv[0]] = True
        else:
            o['_'].append(a)
        i += 1
    return o


# ---------- PHP-compatible string helpers (so both editions produce identical output) ----------
PHP_WS = ' \t\n\r\0\x0b'
def php_trim(s: str, chars: str = PHP_WS) -> str: return s.strip(chars)
def rawurlencode(s: str) -> str: return urllib.parse.quote(s, safe='-_.~', errors='surrogateescape')
def rawurldecode(s: str) -> str: return urllib.parse.unquote(s, errors='surrogateescape') if '%' in s else s
def urldecode(s: str) -> str: return rawurldecode(s.replace('+', ' '))
def enc_path(p: str) -> str: return '/'.join(rawurlencode(x) for x in p.split('/'))
def esc_html(s: str) -> str: return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
def php_strcmp_key(s) -> bytes: return str(s).encode('utf-8', 'surrogateescape')


def json_encode(v, indent: int | None = None) -> str:
    """json_encode(..., JSON_UNESCAPED_SLASHES|JSON_UNESCAPED_UNICODE[|JSON_PRETTY_PRINT])"""
    v = _php_arrays(v)
    s = json.dumps(v, ensure_ascii=False, indent=indent, separators=(',', ': ') if indent else (',', ':'))
    return s.replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')


def _php_arrays(v):
    """PHP has no empty object: an empty map is an empty array and is written as []"""
    if isinstance(v, dict):
        return {k: _php_arrays(x) for k, x in v.items()} if v else []
    if isinstance(v, (list, tuple)):
        return [_php_arrays(x) for x in v]
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return int(v)  # PHP json_encode writes 100.0 as 100
    return v


def hash36(s: str) -> str:
    n = int(hashlib.sha1(s.encode('utf-8', 'surrogateescape')).hexdigest()[:12], 16)
    digits = '0123456789abcdefghijklmnopqrstuvwxyz'
    out = ''
    while True:
        n, r = divmod(n, 36)
        out = digits[r] + out
        if n == 0:
            return out


# ---------- HTTP ----------
class Resp(dict):
    """{'ok','status','url' (final),'body' (bytes),'headers' (lowercase),'error'}"""
    @property
    def text(self) -> str: return self['body'].decode('utf-8', 'replace')


class _NoRedirectLimit(urllib.request.HTTPRedirectHandler):
    max_redirections = 8


_opener = urllib.request.build_opener(_NoRedirectLimit())


def _decode_body(body: bytes, enc: str) -> bytes:
    enc = (enc or '').lower()
    if enc == 'gzip':
        return gzip.decompress(body)
    if enc == 'deflate':
        try:
            return zlib.decompress(body)
        except zlib.error:
            return zlib.decompress(body, -zlib.MAX_WBITS)
    return body


def fetch_one(url: str, o: dict | None = None) -> Resp:
    o = o or {}
    headers = {'User-Agent': UA, 'Accept-Encoding': 'gzip, deflate'}
    if o.get('accept'):
        headers['Accept'] = o['accept']
    status, body, hdrs, final, err = 0, b'', {}, url, ''
    try:
        req = urllib.request.Request(url, headers=headers)
        try:
            r = _opener.open(req, timeout=120)
        except urllib.error.HTTPError as e:
            r = e
        with r:
            status = r.status if hasattr(r, 'status') and r.status else r.code
            hdrs = {k.lower(): v.strip() for k, v in r.headers.items()}
            final = r.geturl() or url
            body = _decode_body(r.read(), hdrs.get('content-encoding', ''))
    except Exception as e:  # network error, TLS, invalid URL, bad gzip
        status, body, err = 0, b'', str(getattr(e, 'reason', None) or e)
    # a 200 with an empty body (some origins do this under concurrent load) is a failed fetch, not an empty file
    if 200 <= status < 300 and status != 204 and body == b'' and hdrs.get('content-length') != '0':
        status, err = 0, 'empty body'
    return Resp(ok=200 <= status < 300, status=status, url=final, body=body, headers=hdrs, error=err)


def http_get(url: str, o: dict | None = None) -> Resp:
    o = o or {}
    tries = o.get('tries', 4)
    last = Resp(ok=False, status=0, url=url, body=b'', headers={}, error='')
    for i in range(tries):
        r = fetch_one(url, o)
        if r['status'] == 429 or r['status'] >= 500 or r['status'] == 0:
            last = r
            time.sleep(1.5 * (i + 1) ** 2 / (2 if r['status'] == 0 else 1))
            continue
        return r
    return last


def http_multi(urls: dict, limit: int = 6, o: dict | None = None) -> dict:
    """Fetch many URLs ({key: url}) with at most `limit` in flight. Returns {key: Resp} in input order."""
    limit = max(1, limit)  # 0 would start nothing and return no results
    if not urls:
        return {}
    with ThreadPoolExecutor(max_workers=min(limit, len(urls))) as ex:
        futs = {k: ex.submit(fetch_one, u, o) for k, u in urls.items()}
        return {k: futs[k].result() for k in urls}


def http_many(urls: dict, limit: int = 6, tries: int = 3, o: dict | None = None) -> dict:
    """Retrying concurrent fetch: failed (429/5xx/network) URLs are retried up to `tries` times."""
    res = http_multi(urls, limit, o)
    for t in range(1, tries):
        retry = [k for k, r in res.items() if r['status'] in (0, 429) or r['status'] >= 500]
        if not retry:
            break
        time.sleep(t * 2)
        res.update(http_multi({k: urls[k] for k in retry}, max(1, limit // 2), o))
    return res


class HttpError(Exception):
    def __init__(self, m, code):
        super().__init__(m)
        self.code = code


def http_json(url: str):
    """GET JSON; some hosts prepend garbage (BOM, PHP notices). Returns (data, headers) or raises HttpError."""
    r = http_get(url, {'accept': 'application/json'})
    if not r['ok']:
        raise HttpError(f"HTTP {r['status']} {url}", r['status'])
    t = r['body']
    m = re.search(rb'[\[{]', t)
    if m and m.start() > 0:
        t = t[m.start():]
    try:
        return json.loads(t.decode('utf-8', 'replace')), r['headers']
    except ValueError:
        raise HttpError(f'bad JSON {url}', 0)


# ---------- files ----------
def read_json(p: str, fallback=None):
    try:
        with open(p, encoding='utf-8') as f:
            d = json.load(f)
        return fallback if d is None else d
    except (OSError, ValueError):
        return fallback


def write_file(p: str, v) -> None:
    d = os.path.dirname(p)
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        fail(f'cannot create folder {d} (a file with that name exists?)')
    try:
        with open(p, 'wb') as f:
            f.write(v if isinstance(v, bytes) else v.encode('utf-8', 'surrogateescape'))
    except OSError:
        fail(f'cannot write {p}')


def write_json(p: str, v) -> None: write_file(p, json_encode(v, 4) + '\n')
def rrmdir(d: str) -> None: shutil.rmtree(d, ignore_errors=True)


def jsonc_decode(s: str):
    """Decode JSONC (wrangler.jsonc): line and block comments and trailing commas outside strings. None if invalid."""
    out, n, i = [], len(s), 0
    while i < n:
        c = s[i]
        if c == '"':  # copy a string literal as is
            j = i + 1
            while j < n and s[j] != '"':
                j += 2 if s[j] == '\\' else 1
            out.append(s[i:j + 1]); i = j + 1; continue
        if c == '/' and s[i + 1:i + 2] == '/':
            while i < n and s[i] != '\n':
                i += 1
            out.append('\n'); i += 1; continue
        if c == '/' and s[i + 1:i + 2] == '*':
            e = s.find('*/', i + 2)
            if e < 0:
                return None
            i = e + 2; continue
        if c == ',':  # drop a comma followed only by whitespace/comments before } or ]
            rest = re.sub(r'^(?:\s+|//[^\n]*|/\*.*?\*/)*', '', s[i + 1:], flags=re.S)
            if rest and rest[0] in '}]':
                i += 1; continue
        out.append(c); i += 1
    try:
        d = json.loads(''.join(out))
    except ValueError:
        return None
    return d if isinstance(d, (dict, list)) else None


def list_files(d: str) -> dict:
    """All files below d: {'/a/b': size}, sorted by path (byte order)"""
    o = {}
    if not os.path.isdir(d):
        return o
    for root, _dirs, files in os.walk(d):
        for f in files:
            full = os.path.join(root, f)
            if os.path.isfile(full):
                o['/' + os.path.relpath(full, d).replace(os.sep, '/')] = os.path.getsize(full)
    return dict(sorted(o.items(), key=lambda kv: php_strcmp_key(kv[0])))


def copy_tree(src: str, dst: str) -> None:
    for rel in list_files(src):
        d = os.path.dirname(dst + rel)
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            fail(f'cannot create folder {d} (a file with that name exists?)')
        try:
            shutil.copyfile(src + rel, dst + rel)
        except OSError:
            fail(f'cannot copy {src}{rel} to {dst}{rel}')


def frontmatter(obj: dict, body: str) -> str:
    """Frontmatter: `key: <json>` lines (JSON is a subset of YAML) — trivially parseable, still human-editable."""
    lines = [f'{k}: {json_encode(v)}' for k, v in obj.items() if v is not None]
    return '---\n' + '\n'.join(lines) + '\n---\n' + body + '\n'


def parse_frontmatter(raw: str):
    m = re.match(r'^---\r?\n([\s\S]*?)\r?\n---\r?\n?', raw)
    if not m:
        return {}, raw
    fm = {}
    for line in re.split(r'\r?\n', m.group(1)):
        mm = re.match(r'^([A-Za-z0-9_]+):\s*(.*)$', line, re.A)
        if not mm:
            continue
        try:
            fm[mm.group(1)] = json.loads(mm.group(2))
        except ValueError:
            fm[mm.group(1)] = None
    return fm, raw[m.end():]


# ---------- URLs ----------
def site_hosts(origin: str) -> list[str]:
    h = re.sub(r'^www\.', '', urllib.parse.urlsplit(origin).hostname or '')
    return [h, f'www.{h}']


_URL_RE = re.compile(r'^(?:([a-zA-Z][a-zA-Z0-9+.-]*):)?(?://([^/?#]*))?([^?#]*)(?:\?([^#]*))?(?:#(.*))?$', re.S)


def parse_url(u: str):
    """Rough PHP parse_url: {'scheme','host','port','path','query','fragment'} (missing parts left out), None if bad."""
    m = _URL_RE.match(u)
    if not m:
        return None
    scheme, auth, path, query, frag = m.groups()
    p = {}
    if scheme:
        p['scheme'] = scheme
    if auth is not None:
        hostport = auth.rsplit('@', 1)[-1]
        mm = re.match(r'^(\[[^\]]*\]|[^:]*)(?::(\d*))?$', hostport)
        if not mm:
            return None
        if mm.group(1):
            p['host'] = mm.group(1)
        if mm.group(2):
            p['port'] = int(mm.group(2))
    if path:
        p['path'] = path
    if query is not None:
        p['query'] = query
    if frag is not None:
        p['fragment'] = frag
    return p


_ENT_RE = re.compile(r'&(?:#(\d+)|#[xX]([0-9a-fA-F]+)|([A-Za-z][A-Za-z0-9]*));')
def _ent(m):
    try:
        if m.group(1) or m.group(2):
            cp = int(m.group(1), 10) if m.group(1) else int(m.group(2), 16)
            return chr(cp) if 0 < cp < 0x110000 and not 0xD800 <= cp < 0xE000 else '\ufffd'
    except (ValueError, OverflowError):
        return m.group(0)
    name = m.group(3)
    cp = htmlentities.name2codepoint.get(name)
    return chr(cp) if cp else m.group(0)
def html_entity_decode(s: str) -> str:
    """PHP html_entity_decode (ENT_QUOTES | ENT_HTML401): only `&name;` / `&#n;` with the semicolon"""
    return _ENT_RE.sub(_ent, s) if '&' in s else s


def resolve_url(u: str, base: str):
    """Resolve u against base like PHP resolve_url(): parts dict (path dot-normalised, host lowercase) or None."""
    u = html_entity_decode(u).strip(PHP_WS)
    if u == '' or re.match(r'^(mailto|tel|javascript|data|sms):', u, re.I):
        return None
    b = parse_url(base) or {}
    if u.startswith('//'):
        u = (b.get('scheme') or 'https') + ':' + u
    if 'host' not in b:
        return None
    if not re.match(r'^[a-z][a-z0-9+.-]*://', u, re.I):
        origin = b.get('scheme', 'https') + '://' + b['host'] + (f":{b['port']}" if 'port' in b else '')
        if u.startswith('/'):
            u = origin + u
        elif u.startswith('?'):
            u = origin + b.get('path', '/') + u
        elif u.startswith('#'):
            u = origin + b.get('path', '/') + (('?' + b['query']) if 'query' in b else '') + u
        else:
            u = origin + re.sub(r'[^/]*$', '', b.get('path', '/')) + u
    p = parse_url(u)
    if not p or 'host' not in p or p.get('scheme', '').lower() not in ('http', 'https'):
        return None
    segs = []
    for s in p.get('path', '/').split('/'):
        if s == '..':
            if segs:
                segs.pop()
        elif s != '.':
            segs.append(s)
    path = '/'.join(segs)
    if path == '' or path[0] != '/':
        path = '/' + path.lstrip('/')
    p['path'] = path
    p['host'] = p['host'].lower()
    return p


def decoded_path(path: str):
    """Percent-decode a URL path and remove dot segments again, so an encoded "%2E%2E%2F" cannot climb out of the
    site root (the path is used for file names). None for paths with NUL bytes."""
    d = rawurldecode(path)
    if '\0' in d:
        return None
    segs = []
    for s in d.split('/'):
        if s == '..':
            if len(segs) > 1:
                segs.pop()
        elif s != '.':
            segs.append(s)
    d = '/'.join(segs)
    return '/' + d.lstrip('/') if d == '' or d[0] != '/' else d


def site_path(u: str, base: str, hosts: list[str]):
    """Path of a URL if it belongs to the site, else None. Keeps trailing slash, drops query/hash."""
    p = resolve_url(u, base)
    if not p or p['host'] not in hosts:
        return None
    return decoded_path(p['path'])


CONTENT_QUERY = re.compile(r'^(query-\d+-page|paged|page|page_id|p|cat|tag|author|m|year|monthnum|day|cpage|e-page-[\w-]+|product-page)$', re.A)


def parse_str_pairs(q: str) -> list:
    out = []
    for part in q.split('&'):
        if part == '':
            continue
        kv = part.split('=', 1)
        out.append([urldecode(kv[0]), urldecode(kv[1] if len(kv) > 1 else '')])
    return out


def query_path(u: str, base: str, hosts: list[str]):
    """Static path for a same-site URL whose query string selects content, else None:
    /blogs/?query-9-page=2 → {from:'/blogs/?query-9-page=2', to:'/blogs/query-9-page/2/', base:'/blogs/', key:'query-9-page=2'}"""
    p = resolve_url(u, base)
    if not p or p['host'] not in hosts or not p.get('query') or p.get('query') == '0':
        return None
    kept = [kv for kv in parse_str_pairs(p['query']) if CONTENT_QUERY.match(kv[0]) and re.match(r'^[\w-]+\Z', kv[1], re.A)]
    if not kept:
        return None
    kept.sort(key=lambda kv: php_strcmp_key(kv[0]))
    bp = decoded_path(p['path'])
    if bp is None:
        return None
    key = '&'.join(f'{k}={v}' for k, v in kept)
    d = bp if bp.endswith('/') else bp + '/'
    to = d + ''.join(f'page/{v}/' if re.match(r'^(paged|page)$', k) else f'{k}/{v}/' for k, v in kept)
    return {'from': f'{bp}?{key}', 'to': to, 'base': bp, 'key': key}


def relativize(s: str, hosts: list[str]) -> str:
    """Rewrite absolute same-site URLs to root-relative: https://site.com/a -> /a ; https:\\/\\/site.com\\/a -> \\/a"""
    for h in hosts:
        esc = re.escape(h)
        s = re.sub(r'https?:\\/\\/' + esc + r'(?:\\/|(?=["\'\s?#)<,]|$))', lambda m: '\\/', s, flags=re.A)
        s = re.sub(r'(?<![\w.-])(?:https?:)?//' + esc + r'(?:/|(?=["\'\s?#)<,]|$))', '/', s, flags=re.A)
    return s


def slugify(s: str) -> str:
    s = s.lower().replace('đ', 'd')
    s = ''.join(c for c in unicodedata.normalize('NFD', s) if unicodedata.category(c) != 'Mn')
    s = re.sub(r'[^a-z0-9]+', '-', s).strip('-')[:80]
    return 'item' if s == '' else s


def workspace(d: str) -> dict:
    return {'root': d, 'survey': f'{d}/migration/survey.json', 'raw': f'{d}/migration/raw', 'report': f'{d}/migration/report.md',
            'content': f'{d}/content', 'data': f'{d}/content/_data', 'public': f'{d}/public'}


def real_or(p: str) -> str:
    return os.path.realpath(p) if os.path.exists(p) else p


def now_iso() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%S+00:00', time.gmtime())
