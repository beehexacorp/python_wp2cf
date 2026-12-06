"""Step 5 — verify the build (dist/) against the old site. Usage: python verify.py --out <workspace> [--strict-links]
Checks: every crawled URL + every old-sitemap URL is served (file or redirect), internal links/assets resolve,
Workers static-asset limits. Writes migration/verify.json; exit 1 if any old URL would 404.
--strict-links: broken internal links/assets also fail (deploy.sh uses it for production)."""
import json, os, posixpath, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'lib'))
from util import cli_args, fail, workspace, read_json, write_json, list_files, query_path, rawurldecode, real_or, json_encode

ASSET_EXT_RE = re.compile(r'\.(jpe?g|png|gif|webp|avif|svg|ico|css|js|mjs|woff2?|ttf|otf|eot|mp4|webm|pdf)$', re.I)
a = cli_args()
ws = workspace(real_or(a.get('out') or '.'))
dist = f"{ws['root']}/dist"
if not os.path.isdir(dist):
    fail('no dist/ — run build.py first', 2)
obj = lambda x: x if isinstance(x, dict) else {}  # PHP writes an empty map as []
survey = obj(read_json(ws['survey'], {}))
crawl = obj(read_json(f"{ws['root']}/migration/crawl.json", {'pages': {}}))
assets_json = obj(read_json(f"{ws['root']}/migration/assets.json", {'problems': []}))
files = list_files(dist)

redirects = []
if os.path.isfile(f'{dist}/_redirects'):
    with open(f'{dist}/_redirects', encoding='utf-8', errors='surrogateescape') as f:
        for l in f.read().split('\n'):
            parts = re.split(r'\s+', l.strip(' \t\n\r\0\x0b'), flags=re.A)
            if parts[0] != '' and not parts[0].startswith('#') and len(parts) > 1:
                redirects.append([rawurldecode(parts[0]), parts[1]])


def redirected(p):
    return any(f == p or f == p.rstrip('/') or (f.endswith('*') and p.startswith(f[:-1])) for f, _ in redirects)


def norm_path(p):
    segs = []
    for s in p.split('/'):
        if s == '..':
            if segs:
                segs.pop()
        elif s != '.':
            segs.append(s)
    return '/'.join(segs)


def served(p):
    clean = norm_path(re.split(r'[?#]', p)[0])
    if clean in files:
        return 'file'
    ns = clean.rstrip('/')
    if f'{ns}/index.html' in files or f'{ns}.html' in files or (clean == '/' and '/index.html' in files):
        return 'page'
    if redirected(clean):
        return 'redirect'
    return None


missing_old = []
base_path = obj(read_json(f"{ws['data']}/site.json", {})).get('basePath', '/')
hosts = survey.get('hosts', [])
origin = survey.get('origin', 'https://example.invalid')
pages, queries = obj(crawl.get('pages')), obj(crawl.get('queries'))
# pages that were already gone on the old site (listed in its sitemap, but 404/410 when crawled)
gone_on_old = {}
for p, s in crawl.get('failures', []):
    if s in (404, 410):
        gone_on_old[p] = True
# sample runs only promise their 3 target pages
if crawl.get('sample'):
    old_paths = [p for p in crawl['sample']['targets'] if p in pages]
else:
    old_paths = list(dict.fromkeys(p for p in [*[p for p in pages if p not in queries], *[p for p in survey.get('sitemapPaths', []) if p not in gone_on_old]]
                                   if p.startswith(base_path)))
old_set = dict.fromkeys(old_paths)
for p in old_paths:
    if not served(p):
        missing_old.append(p)


# old query URLs (/blogs/?query-9-page=2, /?p=12): a static host serves the base page for them, so they are covered
# only if the base page carries the alias script and the target exists
def html_of(p):
    n = p.rstrip('/')
    for f in [f'{n}/index.html', f'{n}.html', '/index.html' if p == '/' else None]:
        if f and f in files:
            with open(dist + f, encoding='utf-8', errors='replace') as fh:
                return fh.read()
    return ''


alias_cache: dict = {}


def aliases(b):
    if b not in alias_cache:
        o = {}
        m = re.search(r'<script id="wp2cf-query-alias">[\s\S]*?\}\)\((\{[\s\S]*?\})\)</script>', html_of(b))
        if m:
            try:
                o = obj(json.loads(m.group(1)))
            except ValueError:
                pass
        alias_cache[b] = o
    return alias_cache[b]


old_queries = [] if crawl.get('sample') else [*queries.values(), *[r[0] for r in crawl.get('redirects', []) if '?' in r[0]]]
for frm in dict.fromkeys(old_queries):
    old_set[frm] = None
    b, _, key = frm.partition('?')
    t = aliases(b).get(key)
    if not t or not served(t):
        missing_old.append(frm)

# internal links / assets in built HTML
broken: dict = {}
query_links: dict = {}


def note(m, t, f):
    l = m.setdefault(t, [])
    if len(l) < 3:
        l.append(f)


LINK_RE = re.compile(r'''(?:href|src|data-src|poster)=["'](/(?!/)[^"'#?\s]*)|srcset=["']([^"']+)["']|url\((?:['"]?)(/(?!/)[^'")?#]+)''', re.A)
for f in files:
    if not f.endswith('.html'):
        continue
    with open(dist + f, encoding='utf-8', errors='replace') as fh:
        html = fh.read()
    page_url = origin.rstrip('/') + re.sub(r'index\.html$', '', f)
    for m in re.finditer(r'''<a\s[^>]*?href=["']([^"']*\?[^"']*)["']''', html, re.A):
        q = query_path(m.group(1).replace('&amp;', '&'), page_url, hosts)
        if not q:
            continue
        al = aliases(q['base']).get(q['key'])
        if al and served(al):
            continue
        note(query_links, q['from'], f)
    for m in LINK_RE.finditer(html):
        if m.group(2):
            targets = [s for s in (re.split(r'\s+', s.strip(' \t\n\r\0\x0b'), flags=re.A)[0] for s in m.group(2).split(',')) if s.startswith('/') and not s.startswith('//')]
        else:
            targets = [m.group(1) or m.group(3) or '']
        for t in targets:
            t = rawurldecode(t.replace('&amp;', '&'))
            if t == '' or served(t):
                continue
            note(broken, t, f)
# CSS url() references
for f in files:
    if not f.endswith('.css'):
        continue
    with open(dist + f, encoding='latin-1') as fh:
        css = fh.read()
    for m in re.finditer(r'''url\(\s*['"]?([^'")]+)['"]?\s*\)''', css):
        u = m.group(1).strip(' \t\n\r\0\x0b')
        if u.startswith('data:') or re.match(r'^(https?:)?//', u) or u.startswith('#'):
            continue
        t = re.split(r'[?#]', norm_path(u if u.startswith('/') else posixpath.dirname(f) + '/' + u))[0]
        if not served(t):
            note(broken, t, f)
empty = [f for f, s in files.items() if s == 0 and ASSET_EXT_RE.search(f)]  # a 0-byte image/CSS/JS is a failed download
big = [f for f, s in files.items() if s > 25 * 1024 * 1024]
index = read_json(f"{ws['root']}/migration/index.json", [])
forms_pages = [i['permalink'] for i in (index if isinstance(index, list) else list(index.values())) if i.get('forms')]
missing_old = list(dict.fromkeys(missing_old))
n_files = len(files)
sample = lambda m, n: [{'target': t, 'on': on} for t, on in list(m.items())[:n]]
result = {
    'oldUrls': len(old_set), 'oldUrlsServed': len(old_set) - len(missing_old),
    'coverage': round(100 * (len(old_set) - len(missing_old)) / len(old_set), 2) if old_set else 0,
    'missingOld': missing_old[:200], 'goneOnOld': list(gone_on_old)[:100],
    'crawlTruncated': crawl.get('truncated', 0),
    'brokenInternal': len(broken), 'queryLinks': len(query_links),
    'queryLinksSample': sample(query_links, 50),
    'brokenSample': sample(broken, 100),
    'emptyFiles': empty[:100], 'distFiles': n_files, 'fileLimitOk': n_files <= 20000, 'filesOver25MB': big,
    'assetsLeftOnOrigin': [p['path'] for p in assets_json.get('problems', []) if p.get('status') == 'too-large'],
    'pagesWithForms': len(forms_pages), 'redirects': len(redirects),
}
write_json(f"{ws['root']}/migration/verify.json", result)
print(json_encode({**result, 'missingOld': result['missingOld'][:20], 'brokenSample': result['brokenSample'][:20]}, 4))
sys.exit(1 if missing_old or query_links or (a.get('strict-links') and broken) or empty or crawl.get('truncated', 0) or big or not result['fileLimitOk'] else 0)
