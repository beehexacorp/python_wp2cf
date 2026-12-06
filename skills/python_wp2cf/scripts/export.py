"""Step 2 — export. Usage: python export.py --out <workspace> [--sample] [--max-pages 5000] [--concurrency 6] [--no-crawl]
--sample: only 3 pages (homepage, one content page, one listing page) — a quick demo of the migrated site.
REST metadata + crawl of every public URL. Each URL becomes content/pages/<path>.html = frontmatter (metadata,
SEO head, shell + fragment ids) + the page's main content HTML. Theme chrome (header/sidebar/footer) is
deduplicated into content/_data/shells.json, CSS/JS into fragments.json. Same-site assets go to public/."""
import os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'lib'))
from util import (cli_args, fail, workspace, read_json, write_json, write_file, rrmdir, frontmatter, logmsg, http_json,
                  http_many, site_path, query_path, resolve_url, relativize, hash36, esc_html, php_trim, rawurldecode,
                  enc_path, php_strcmp_key, real_or, json_encode, now_iso, parse_url, PHP_WS)
from assets import Assets
from dom import (dom, qs, qsa, attr, set_attr, remove_attr, matches, closest, remove, replace_with_comment, kids,
                 own_text, outer_html, inner_html, text_content, attrs_json)

A = re.A
a = cli_args()
if not a.get('out'):
    fail('usage: export.py --out <dir>', 2)
ws = workspace(real_or(a['out']))
survey = read_json(ws['survey'])
if not survey:
    fail('run survey.py first')
if survey.get('isWordPress', True) is False:
    fail(f"not a WordPress site (see {ws['survey']}) — wp2cf only migrates WordPress", 3)


def php_int(v, default):
    m = re.match(r'\s*([+-]?\d+)', str(v if v is not True else '1'))
    return int(m.group(1)) if m else 0


MAX = php_int(a.get('max-pages', 5000), 5000)
CONC = php_int(a.get('concurrency', 6), 6)
if MAX < 1 or CONC < 1:
    fail('--max-pages and --concurrency must be at least 1', 2)
SAMPLE = bool(a.get('sample'))
origin = survey['origin']
hosts = survey['hosts']
input_url = survey['input'] if survey['input'].startswith('http') else f"https://{survey['input']}"
# example.com/blog redirecting to /blog/: the crawl root is /blog/, not / (only this case; a homepage that
# redirects elsewhere, e.g. / → /en/, keeps the root of the URL as typed)
typed_path = (parse_url(input_url) or {}).get('path') or '/'
if not typed_path.endswith('/') and (parse_url(survey.get('homeUrl') or '') or {}).get('path') == f'{typed_path}/':
    input_url = survey['homeUrl']
base_path = re.sub(r'[^/]*$', '', (parse_url(input_url) or {}).get('path') or '/') or '/'
assets = Assets(origin, hosts, ws['public'], 8, base_path)
not_null = lambda x: x is not None and x != '' and x is not False


def truthy(v):  # PHP truthiness
    return v not in (None, False, 0, 0.0, '', '0', [], {})


# ---------- 1. REST metadata ----------
def rest_url(route, q=''):
    if not survey.get('rest'):
        return None
    if 'rest_route=' in survey['rest']:
        return f'{origin}/?rest_route={route}' + (f'&{q}' if q else '')
    return survey['rest'].rstrip('/') + route + (f'?{q}' if q else '')


def as_list(d):
    return d if isinstance(d, list) else (list(d.values()) if isinstance(d, dict) else [])


def rest_all(route, fields=None):
    out = []
    for page in range(1, 1000):
        try:
            d, h = http_json(rest_url(route, f'per_page=100&page={page}' + (f'&_fields={fields}' if fields else '')))
        except Exception as e:
            if getattr(e, 'code', None) == 400 or page > 1:
                break
            logmsg(f'REST {route}: {e}')
            break
        out.extend(as_list(d))
        pages = php_int(h.get('x-wp-totalpages', 1), 1)
        if page >= pages or not d:
            break
    return out


def rest_one(route, q=''):
    try:
        return as_list(http_json(rest_url(route, q))[0])
    except Exception:
        return []


meta: dict = {}  # path => REST record
terms = {'categories': [], 'tags': [], 'authors': []}
media_by_id: dict = {}
ITEM_FIELDS = 'id,type,date,date_gmt,modified,modified_gmt,slug,status,link,title,excerpt,author,featured_media,categories,tags,parent,menu_order,template,comment_status'


def add_meta(items, rest_base):
    for it in items:
        p = site_path(it['link'], origin, hosts) if it.get('link') else None
        if p:
            meta[p] = {**it, 'rest_base': rest_base}


def add_media(lst):
    for m in lst:
        media_by_id[m.get('id')] = {'src': site_path(m.get('source_url') or '', origin, hosts) or m.get('source_url'), 'alt': m.get('alt_text', '')}
        assets.collect(json_encode(m), origin)


if survey.get('rest') and not SAMPLE:
    for t in survey.get('types', []):
        n = survey.get('counts', {}).get(t['rest_base'])
        if not isinstance(n, int) or isinstance(n, bool) or n <= 0:
            continue
        items = rest_all(f"/wp/v2/{t['rest_base']}", ITEM_FIELDS)
        logmsg(f"REST {t['rest_base']}: {len(items)}")
        add_meta(items, t['rest_base'])
    terms['categories'] = rest_all('/wp/v2/categories', 'id,name,slug,description,parent,count,link')
    terms['tags'] = rest_all('/wp/v2/tags', 'id,name,slug,description,count,link')
    terms['authors'] = rest_all('/wp/v2/users', 'id,name,slug,description,link')
    add_media(rest_all('/wp/v2/media', 'id,source_url,alt_text,media_details'))  # every generated size, so srcset/lightbox links keep working
    logmsg(f"{len(terms['categories'])} categories, {len(terms['tags'])} tags, {len(terms['authors'])} authors, {len(media_by_id)} media")
elif survey.get('rest'):
    add_meta(rest_one('/wp/v2/posts', f'per_page=2&_fields={ITEM_FIELDS}'), 'posts')
    if not meta:
        add_meta([x for x in rest_one('/wp/v2/pages', f'per_page=5&_fields={ITEM_FIELDS}') if site_path(x.get('link') or '', origin, hosts) != base_path][:2], 'pages')
    terms['categories'] = [c for c in rest_one('/wp/v2/categories', 'per_page=100&orderby=count&order=desc&_fields=id,name,slug,description,parent,count,link') if (c.get('count') or 0) > 0]

    def ids(k):
        v = {}
        for m in meta.values():
            x = m.get(k)
            for y in (x if isinstance(x, list) else [x]):
                if truthy(y):
                    v[y] = True
        return ','.join(str(i) for i in v)
    if ids('tags'):
        terms['tags'] = rest_one('/wp/v2/tags', f"include={ids('tags')}&_fields=id,name,slug,description,count,link")
    if ids('author'):
        terms['authors'] = rest_one('/wp/v2/users', f"include={ids('author')}&_fields=id,name,slug,description,link")
    if ids('featured_media'):
        add_media(rest_one('/wp/v2/media', f"include={ids('featured_media')}&_fields=id,source_url,alt_text,media_details"))

# ---------- 2. Crawl (raw HTML kept in migration/raw → rerun later steps with --no-crawl) ----------
crawl_file = f"{ws['root']}/migration/crawl.json"
crawl = read_json(crawl_file) if a.get('no-crawl') else None
if not crawl:
    SKIP = re.compile(r'^/(wp-admin|wp-login\.php|wp-json|xmlrpc\.php|wp-cron\.php|wp-signup\.php|wp-activate\.php|cgi-bin)|/(feed|trackback)/?$|/amp/?$')
    queue: list = []
    seen: dict = {}
    truncated = 0
    queries: dict = {}

    def enqueue(p):
        global truncated
        if not p or p in seen:
            return
        if not p.startswith(base_path) or SKIP.search(p) or assets.is_asset(p):
            return
        if len(seen) >= MAX:
            truncated += 1
            return
        seen[p] = True
        queue.append(p)

    # query-string URLs that select content (?query-9-page=2, ?paged=2, ?page_id=5 …): crawled at their original
    # URL, stored under a static path (queries: static path => old URL)
    def enqueue_query(q):
        if not q or q['to'] in seen or not q['base'].startswith(base_path) or SKIP.search(q['base']):
            return
        queries[q['to']] = q['from']
        enqueue(q['to'])

    crawl = {'pages': {}, 'queries': {}, 'aliases': {}, 'redirects': [], 'failures': []}
    if SAMPLE:
        # targets = homepage + one content page + one listing page; references = one more page of the same
        # templates, fetched only so the theme shell can be found by diffing (they are not exported)
        is_listing = lambda p: bool(re.search(r'/(category|tag|author)/|/page/\d+/?$', p))
        content = [p for p in meta if p != base_path]
        from_sitemap = [p for p in survey.get('sitemapPaths', []) if p != base_path and p.startswith(base_path)]
        content_picks = (content if content else [p for p in from_sitemap if not is_listing(p)])[:2]
        cat_links = [x for x in (site_path(c.get('link') or '', origin, hosts) for c in terms['categories']) if not_null(x)]
        listing_picks = (cat_links if cat_links else [p for p in from_sitemap if is_listing(p)])[:2]
        if not listing_picks and content:
            listing_picks.append(f'{base_path}page/2/')
        g = lambda l, i: l[i] if len(l) > i else None
        crawl['sample'] = {'targets': [x for x in [base_path, g(content_picks, 0), g(listing_picks, 0)] if not_null(x)],
                           'references': [x for x in [g(content_picks, 1), g(listing_picks, 1)] if not_null(x)]}
        logmsg(f"sample: {' , '.join(crawl['sample']['targets'])} (refs: {' , '.join(crawl['sample']['references']) or 'none'})")
        for p in crawl['sample']['targets'] + crawl['sample']['references']:
            enqueue(p)
    else:
        enqueue(base_path)
        for p in meta:
            enqueue(p)
        for p in survey.get('sitemapPaths', []):
            enqueue(p)
        for u in survey.get('sitemapQueries', []):
            enqueue_query(query_path(u, origin, hosts))
        for t in terms['categories'] + terms['tags'] + terms['authors']:
            enqueue(site_path(t.get('link') or '', origin, hosts))
    os.makedirs(ws['raw'], exist_ok=True)
    done = 0
    while queue:
        batch, queue = queue, []
        for i in range(0, len(batch), 60):
            chunk = batch[i:i + 60]
            urls = {}
            for p in chunk:
                old = queries.get(p, p)
                b, sep, q = old.partition('?')
                urls[p] = origin + enc_path(b) + (sep + q)
            res = http_many(urls, CONC, 3)
            for p in chunk:
                r, old, url = res[p], queries.get(p, p), urls[p]
                if r['status'] == 0:
                    crawl['failures'].append([old, 'error'])
                    continue
                final_path = site_path(r['url'], origin, hosts)
                final_q = query_path(r['url'], origin, hosts)
                final_old = final_q['from'] if final_q else final_path
                if final_old != old:  # e.g. ?p=12 → /hello-world/ on a site with pretty permalinks
                    crawl['redirects'].append([old, final_old or r['url'], 301])
                    if final_q:
                        enqueue_query(final_q)
                    else:
                        enqueue(final_path)
                    continue
                if not r['ok']:
                    crawl['failures'].append([old, r['status']])
                    continue
                if 'text/html' not in r['headers'].get('content-type', ''):
                    continue
                file = hash36(p) + '.html'
                write_file(f"{ws['raw']}/{file}", r['body'])
                crawl['pages'][p] = file
                if not SAMPLE:
                    html = r.text
                    for mm in re.finditer(r'''(?:href|src)=["']([^"'#]+)[^"']*["']''', html):  # links + iframes (WP post embeds)
                        raw = mm.group(1).replace('&amp;', '&')
                        if '?' not in raw:
                            enqueue(site_path(raw, url, hosts))
                        else:
                            q = query_path(raw, url, hosts)
                            if q:
                                enqueue_query(q)
                            else:
                                enqueue(site_path(raw, url, hosts))
                done += 1
                if done % 50 == 0:
                    logmsg(f'crawled {done}, queued {len(queue)}, seen {len(seen)}')

    # a query the old site ignored (same main content as its base page) is not a page of its own: keep it as an
    # alias of the base page — a static host serves the base page for it anyway
    def main_text(file):
        with open(f"{ws['raw']}/{file}", encoding='utf-8', errors='replace') as f:
            d = dom(f.read())
        for n in qsa(d, 'script, style, noscript, form'):
            remove(n)
        # text plus image/link/embed targets (query strings dropped), so a page 2 with other images but the same
        # captions is not mistaken for page 1
        refs = []
        for n in qsa(d, 'img[src], img[data-src], source[srcset], a[href], iframe[src], video[src]'):
            for k in ['src', 'data-src', 'srcset', 'href']:
                if attr(n, k) is not None:
                    refs.append(re.sub(r'\?[^\s,]*', '', attr(n, k), flags=A))
        refs.sort(key=php_strcmp_key)
        return re.sub(r'\s+', ' ', text_content(d.body) if d.body else '').strip(PHP_WS) + '\n' + '\n'.join(dict.fromkeys(refs))

    for to, frm in list(queries.items()):
        b = frm.split('?')[0]
        if to not in crawl['pages']:
            continue
        if b in crawl['pages'] and main_text(crawl['pages'][to]) == main_text(crawl['pages'][b]):
            crawl['aliases'][frm] = b
            del crawl['pages'][to]
            del queries[to]
    for to in list(queries):
        if to not in crawl['pages']:
            del queries[to]
    crawl['queries'] = queries
    crawl['truncated'] = truncated
    if truncated:
        logmsg(f'WARNING: crawl stopped at --max-pages {MAX}: {truncated} more URLs were found and NOT exported — rerun with a higher --max-pages')
    write_json(crawl_file, crawl)
for k in ['pages', 'queries', 'aliases']:
    if not isinstance(crawl.get(k), dict):
        crawl[k] = {}  # PHP writes empty maps as []
crawl.setdefault('redirects', [])
crawl.setdefault('failures', [])
page_paths = list(crawl['pages'])
logmsg(f"crawl: {len(page_paths)} pages ({len(crawl['queries'])} from query URLs), {len(crawl['redirects'])} redirects, {len(crawl['failures'])} failures")

# ---------- 3. Split every page into: head/foot fragments, theme shell, editable content ----------
shells: dict = {}
fragments: dict = {}
DROP_SCRIPT = re.compile(r'wp-emoji|emoji-release|comment-reply|contact-form-7|wpcf7|recaptcha|grecaptcha|hcaptcha|turnstile|admin-bar|stats\.wp\.com|akismet|wpforms|gravityforms|gform|ninja-forms|fluentform|wp-api-fetch|wp\.apiFetch\.nonce|wpApiSettings|speculationrules|jetpack-stats|_stq\b', re.I | A)
NAV_STATE = re.compile(r'\b(current-menu-item|current_page_item|current-menu-ancestor|current-menu-parent|current_page_parent|current_page_ancestor|current-cat|current-post-ancestor)\b', A)
SEO_SEL = 'head title, head meta[name=description], head meta[name=robots], head meta[name^="twitter:"], head meta[property^="og:"], head meta[property^="article:"], head link[rel=canonical], head link[rel=alternate][hreflang], head link[rel=prev], head link[rel=next], script[type="application/ld+json"]'
HEAD_KEEP = 'link[rel=stylesheet], link[rel=preload], link[rel=preconnect], link[rel=dns-prefetch], link[rel=icon], link[rel="shortcut icon"], link[rel=apple-touch-icon], link[rel=modulepreload], style, script, noscript, meta[name=viewport], meta[name=theme-color], meta[name="google-site-verification"], meta[name="facebook-domain-verification"]'
STRIP_SEL = '#wpadminbar, link[rel=EditURI], link[rel=wlwmanifest], link[rel=pingback], link[rel=shortlink], link[rel="https://api.w.org/"], link[rel=profile], meta[name=generator], link[type="application/json+oembed"], link[type="text/xml+oembed"], link[rel=alternate][type="application/rss+xml"], link[rel=alternate][type="application/atom+xml"]'

# query-string URLs → where they live on the static site (own page, base page, or redirect target)
query_old = crawl['queries']
query_target: dict = {}
for to, frm in query_old.items():
    query_target[frm] = to
for frm, b in crawl['aliases'].items():
    query_target[frm] = b
for frm, to, *_ in crawl['redirects']:
    if '?' in frm and str(to).startswith('/'):
        query_target[frm] = to


def resolve_query(frm):
    t = query_target.get(frm)
    if t and '?' in t:
        t = query_target.get(t)
    return t if t and '?' not in t else None


# The parser runs with scripting OFF (same as PHP's Dom\HTMLDocument), so a <noscript> in <head> that holds an <img>
# ends the head early and every later <link>/<style> lands in <body>. Each <noscript> is therefore swapped for an inert
# <template> placeholder before parsing and restored when writing. Do not remove this.
noscripts: dict = {}
_NS_RE = re.compile(r'(<script\b[\s\S]*?</script>)|(<noscript\b[^>]*>[\s\S]*?</noscript>)', re.I | A)


def _hide(m):
    if m.group(1) is not None:
        return m.group(1)
    n = m.group(2)
    i = hash36(n)
    noscripts[i] = n
    return f'<template data-wp2cf-ns="{i}"></template>'


def hide_noscript(html):
    return _NS_RE.sub(_hide, html)


def restore_noscript(html):
    if ' space="' in html:
        html = re.sub(r'(<(?:svg|text|tspan|style|script|pre)\b[^>]*?)\sspace="(preserve|default)"', r'\1 xml:space="\2"', html, flags=re.I | A)
    if 'data-wp2cf-ns=' not in html:
        return html
    return re.sub(r'<template data-wp2cf-ns="([a-z0-9]+)"></template>', lambda m: noscripts.get(m.group(1), ''), html)


raw_cache: dict = {}


def read_raw(p):
    if p not in raw_cache:
        with open(f"{ws['raw']}/{crawl['pages'][p]}", encoding='utf-8', errors='replace') as f:
            raw_cache[p] = hide_noscript(f.read())
    return raw_cache[p]


def frag(html):
    h = php_trim(relativize(restore_noscript(html), hosts))
    if h == '':
        return None
    i = hash36(h)
    if i not in fragments:
        fragments[i] = h
    assets.collect(h)
    return i


def php_substr(s, n):
    """PHP substr($s, 0, n) counts bytes"""
    b = s.encode('utf-8', 'surrogateescape')
    return s if len(b) <= n else b[:n].decode('latin-1')


def text_of(html):
    d = dom('<body>' + html)
    return re.sub(r'\s+', ' ', text_content(d.body) if d.body else '').strip(PHP_WS)


WSRE = re.compile(r'\s+', A)


def prepare(p):
    """Parse + clean one page; pull SEO tags and CSS/JS out of the DOM. Deterministic (same input → same DOM)."""
    doc = dom(read_raw(p))
    for n in qsa(doc, STRIP_SEL):
        remove(n)
    forms = []
    for f in qsa(doc, 'form'):
        kind = 'search' if (matches(f, '.search-form, [role=search]') or qsa(f, 'input[name=s]')) else ('comment' if matches(f, '.comment-form, #commentform') else 'form')
        if kind == 'comment':
            remove(closest(f, '#respond, .comment-respond') or f)
            continue
        if kind != 'search':
            for h in qsa(f, 'input[type=hidden]'):
                remove(h)  # nonces/post ids: useless statically, break dedupe
        label = attr(f, 'id') or attr(f, 'class') or attr(f, 'action') or ''
        forms.append(kind + ':' + php_substr(label, 60))
        set_attr(f, 'data-wp2cf-form', kind)
    # links like ?query-9-page=2 would serve the base page on a static host → point them at the exported page
    page_url = origin + enc_path(query_old.get(p, p).split('?')[0])
    for el in qsa(doc, 'a[href*="?"]'):
        href = attr(el, 'href')
        q = query_path(href.replace('&amp;', '&'), page_url, hosts)
        t = resolve_query(q['from']) if q else None
        if t:
            r = resolve_url(href, page_url)
            set_attr(el, 'href', t + ('#' + r['fragment'] if r and 'fragment' in r else ''))
    for n in qsa(doc, '[data-nonce], [data-wp-nonce]'):
        remove_attr(n, 'data-nonce')
        remove_attr(n, 'data-wp-nonce')
    seo_els = qsa(doc, SEO_SEL)
    seo = '\n'.join(outer_html(e) for e in seo_els)
    title_el = qs(doc, 'head title')
    title = php_trim(text_content(title_el)) if title_el else ''
    for n in seo_els:
        remove(n)

    # drop by src (external) or by id + opening code (inline) — never by a word buried in a config object
    # (e.g. a theme's settings JSON mentioning "recaptcha" must survive, the theme JS needs it)
    def keep(el):
        if el.tag == 'script':
            src = attr(el, 'src')
            if DROP_SCRIPT.search(src or ((attr(el, 'id') or '') + ' ' + php_substr(text_content(el), 300))):
                return None
        return frag(outer_html(el))
    head = []
    if doc.head is not None:
        for c in kids(doc.head):
            if matches(c, HEAD_KEEP):
                i = keep(c)
                if i:
                    head.append(i)
    # scripts/styles in <body> become foot fragments (order kept); removed from the DOM so shells stay clean
    foot = []
    for el in qsa(doc, 'body script, body style, body link[rel=stylesheet]'):
        if matches(el, 'script[type="application/ld+json"]'):
            continue
        i = keep(el)
        if i:
            foot.append(i)
        remove(el)
    m = meta.get(p)
    h1 = qs(doc, 'h1')
    page_title = (text_of(((m.get('title') or {}).get('rendered') or '') if isinstance(m.get('title'), dict) else '') if m else '') or php_trim(text_content(h1) if h1 else '')
    return {'doc': doc, 'seo': seo, 'title': title, 'head': head, 'foot': foot, 'forms': forms, 'pageTitle': page_title,
            'bodyClass': php_trim(WSRE.sub(' ', attr(doc.body, 'class') or '')),
            'lang': attr(doc.documentElement, 'lang') or None}


def normalize(html, title):
    """Remove page-specific noise so the same theme chrome hashes the same on every page."""
    out = relativize(html, hosts)
    out = NAV_STATE.sub('', out)
    out = re.sub(r'\s+aria-current="page"', '', out, flags=A)
    out = re.sub(r'class="([^"]*)"', lambda m: 'class="' + php_trim(WSRE.sub(' ', m.group(1))) + '"', out)
    out = re.sub(r'\b(postid|page-id|post|term|category-id|tag-id|author-id)-\d+\b', r'\1-0', out, flags=A)
    if title and len(title) > 3:
        v1 = lambda s: s.replace("'", '&#8217;').replace('–', '&#8211;')
        for v in dict.fromkeys([title, esc_html(title), esc_html(title).replace('"', '&quot;'), v1(title), v1(esc_html(title))]):
            out = out.replace(f'>{v}<', '><!--WP2CF-TITLE--><')
    return out


def sig(e):
    """Element signature used to align children across pages: tag#id.firstClass (numbers normalized)."""
    cls = WSRE.split(php_trim(attr(e, 'class') or ''))[0]
    return e.tag + '#' + re.sub(r'\d+', '0', attr(e, 'id') or '', flags=A) + '.' + re.sub(r'\d+', '0', cls, flags=A)


def same(x, y):
    return x is not None and y is not None and x.mem_id == y.mem_id


def step(e):
    """Path step = [signature, nth child with that signature] — robust to extra/missing siblings."""
    s = sig(e)
    n = 0
    for c in kids(e.parent):
        if same(c, e):
            break
        if sig(c) == s:
            n += 1
    return [s, n]


def align_kids(ca, cb):
    """LCS alignment of two child lists by signature → matched index pairs."""
    sa, sb = [sig(x) for x in ca], [sig(x) for x in cb]
    na, nb = len(sa), len(sb)
    L = [[0] * (nb + 1) for _ in range(na + 1)]
    for i in range(na - 1, -1, -1):
        for j in range(nb - 1, -1, -1):
            L[i][j] = L[i + 1][j + 1] + 1 if sa[i] == sb[j] else max(L[i + 1][j], L[i][j + 1])
    pairs, i, j = [], 0, 0
    while i < na and j < nb:
        if sa[i] == sb[j]:
            pairs.append([i, j]); i += 1; j += 1
        elif L[i + 1][j] >= L[i][j + 1]:
            i += 1
        else:
            j += 1
    return pairs


own_text_n = lambda e: php_trim(WSRE.sub(' ', own_text(e)))


def diff_paths(PA, ea, PB, eb, pth, out):
    """Paths (from <body>, in signature steps) where two pages differ. Unmatched extra siblings are ignored (they
    just produce a shell variant); a node with no alignable children counts as one difference."""
    html = lambda e: inner_html(e) if e.tag == 'body' else outer_html(e)
    if normalize(html(ea), PA['pageTitle']) == normalize(html(eb), PB['pageTitle']):
        return
    top = len(pth) == 0  # <body>: its class is stored per page, so don't let it count as a difference
    if not top and (own_text_n(ea) != own_text_n(eb) or normalize(attrs_json(ea), PA['pageTitle']) != normalize(attrs_json(eb), PB['pageTitle'])):
        out.append(pth); return
    ca, cb = kids(ea), kids(eb)
    pairs = align_kids(ca, cb)
    if not pairs:
        out.append(pth); return
    if not top and len(pairs) < max(len(ca), len(cb)) / 2:
        out.append(pth); return  # most children unmatched: page-specific
    for i, j in pairs:
        diff_paths(PA, ca[i], PB, cb[j], pth + [step(ca[i])], out)


def lca(paths):
    acc = paths[0]
    for p in paths[1:]:
        i = 0
        while i < len(acc) and i < len(p) and acc[i] == p[i]:
            i += 1
        acc = acc[:i]
    return acc


def main_fallback(d):
    for sel in ['main', '[role=main]', '#main', '#primary', '.site-main', '#content', '.content-area']:
        el = qs(d, sel)
        if el is not None and not closest(el, 'header, footer, nav'):
            return el
    return d.body


def node_at(d, pth):
    cur = d.body
    for s, n in pth:
        m = [x for x in kids(cur) if sig(x) == s]
        cur = m[n] if len(m) > n else None
        if cur is None:
            return None
    return cur


# group pages by template, find the content root of each template by diffing 3 spread-out samples
TEMPLATE_CLASS = re.compile(r'^(home|blog|archive|category|tag|author|date|search|single|page|attachment|error404|single-[a-z-]+|page-template[\w-]*|post-type-archive[\w-]*|[\w-]*sidebar[\w-]*|elementor-template[\w-]*|elementor-page|wp-custom-logo|wp-embed-responsive)$', A)
template_key = lambda cls: ' '.join(sorted([x for x in cls.split(' ') if TEMPLATE_CLASS.match(x)], key=php_strcmp_key))
groups: dict = {}
for p in page_paths:
    m = re.search(r'''<body[^>]*class=["']([^"']*)["']''', read_raw(p))
    groups.setdefault(template_key(php_trim(WSRE.sub(' ', m.group(1) if m else ''))), []).append(p)
root_path: dict = {}
for k, ps in groups.items():
    if len(ps) < 2:
        root_path[k] = None
        continue
    picks = list(dict.fromkeys([ps[0], ps[len(ps) // 2], ps[-1]]))
    S = [prepare(x) for x in picks]
    diffs: list = []
    for i in range(1, len(S)):
        diff_paths(S[0], S[0]['doc'].body, S[i], S[i]['doc'].body, [], diffs)
    root_path[k] = lca(diffs) if diffs else None

# URL a page had on the old site (base for its relative asset references)
url_of_page = lambda p: origin + enc_path(query_old.get(p, p).split('?')[0])
refs = set((crawl.get('sample') or {}).get('references', []))
pages: dict = {}
for k, ps in groups.items():
    for p in ps:
        if p in refs:
            continue  # sample references only helped find the shell
        P = prepare(p)
        doc = P['doc']
        rp = root_path.get(k)
        node = node_at(doc, rp) if rp else None  # PHP: an empty path is falsy too
        if node is None:
            node = main_fallback(doc)
        shell_id = None
        if same(node, doc.body):
            body = inner_html(doc.body)
        else:
            body = outer_html(node)
            replace_with_comment(node, 'WP2CF-CONTENT')
            n = normalize(inner_html(doc.body), P['pageTitle'])
            before, _, after = n.partition('<!--WP2CF-CONTENT-->')
            shell_id = hash36(before + after)
            if shell_id not in shells:
                shells[shell_id] = {'before': before, 'after': after, 'sample': p}
                assets.collect(before + after, url_of_page(p))
        body = relativize(body, hosts)
        assets.collect(body, url_of_page(p))
        del P['doc']
        pages[p] = {**P, 'body': body, 'shellId': shell_id}

# ---------- 4. Write content ----------
rrmdir(f"{ws['content']}/pages")
# sample: links to pages that were not migrated go to the live site, so the demo has no dead links
migrated = {p.rstrip('/') or '/' for p in pages}


def to_origin(html):
    if not crawl.get('sample'):
        return html

    def r(m):
        d = rawurldecode(m.group(2))
        return m.group(0) if assets.is_asset(d) or (d.rstrip('/') or '/') in migrated else m.group(1) + origin + m.group(2)
    return re.sub(r'''(href=["'])(/(?!/)[^"'#?]*)''', r, html)


for sh in shells.values():
    sh['before'] = to_origin(restore_noscript(sh['before']))
    sh['after'] = to_origin(restore_noscript(sh['after']))
for c in pages.values():
    c['body'] = to_origin(restore_noscript(c['body']))
    c['seo'] = restore_noscript(c['seo'])
for sh in shells.values():
    assets.collect(sh['before'] + sh['after'], url_of_page(sh.get('sample') or '/'))  # noscript contents (e.g. <img> fallbacks) were hidden while collecting
for p, c in pages.items():
    assets.collect(c['body'], url_of_page(p))
by_id = lambda lst, k: {x.get('id'): x.get(k) for x in lst}
cat_by_id, tag_by_id, user_by_id = by_id(terms['categories'], 'slug'), by_id(terms['tags'], 'slug'), by_id(terms['authors'], 'slug')
# one file per page; build reads the permalink from the frontmatter, so a colliding name (/ and /index/, /a and /a/)
# just gets a suffix instead of overwriting the other page
used_files: set = set()
ascii_lower = lambda s: re.sub(r'[A-Z]', lambda m: m.group(0).lower(), s)  # PHP strtolower is ASCII-only


def file_for(p):
    name = p.strip('/') or 'index'
    t, n = name, 2
    while ascii_lower(t) in used_files:
        t = f'{name}~{n}'
        n += 1
    used_files.add(ascii_lower(t))
    return f"{ws['content']}/pages/{t}.html"


def kind_of(cls):
    h = lambda w: bool(re.search(rf'\b{w}\b', cls, A))
    if h('single-post'): return 'post'
    if h('page') and not h('archive') and not h('blog'): return 'page'
    for w in ['category', 'tag', 'author', 'date']:
        if h(w): return w
    if h('home') or h('blog'): return 'home'
    if h('archive'): return 'archive'
    if h('single'): return 'single'
    return 'other'


# per base page: old query string -> new location (build.py sends visitors of the old URL there)
aliases_by_base: dict = {}
for frm in query_target:
    b, _, key = frm.partition('?')
    t = resolve_query(frm)
    if t and t != b:
        aliases_by_base.setdefault(b, {})[key] = t
nz = lambda v: v if truthy(v) else None  # PHP `?: null`
index = []
for p, c in pages.items():
    m = meta.get(p)
    mm = m or {}
    fm = {
        'permalink': p,
        'kind': mm['type'] if m else kind_of(c['bodyClass']),
        'title': c['pageTitle'] or c['title'],
        'id': mm.get('id'),
        'date': mm['date_gmt'] + 'Z' if truthy(mm.get('date_gmt')) else None,
        'modified': mm['modified_gmt'] + 'Z' if truthy(mm.get('modified_gmt')) else None,
        'author': user_by_id.get(mm['author']) if truthy(mm.get('author')) else None,
        'categories': [x for x in (cat_by_id.get(i) for i in mm['categories']) if not_null(x)] if truthy(mm.get('categories')) else None,
        'tags': [x for x in (tag_by_id.get(i) for i in mm['tags']) if not_null(x)] if truthy(mm.get('tags')) else None,
        'excerpt': text_of((mm['excerpt'] or {}).get('rendered') or '')[:400] if truthy(mm.get('excerpt')) else None,
        'featuredImage': (media_by_id.get(mm['featured_media']) or {}).get('src') if truthy(mm.get('featured_media')) else None,
        'parent': nz(mm.get('parent')),
        'menuOrder': nz(mm.get('menu_order')),
        'forms': c['forms'] if c['forms'] else None,
        'queryOf': query_old.get(p),  # this page was /base/?query on the old site
        'queryAliases': aliases_by_base.get(p),
        'lang': c['lang'],
        'bodyClass': c['bodyClass'],
        'shell': c['shellId'],
        'fullBody': True if c['shellId'] is None else None,  # whole <body> exported (theme chrome included): build adds no shell
        'head': c['head'], 'foot': c['foot'],
        'seo': c['seo'] or None,  # raw: absolute URLs stay valid after DNS cutover
    }
    write_file(file_for(p), frontmatter(fm, c['body']))
    index.append({'permalink': p, 'kind': fm['kind'], 'title': fm['title'], 'date': fm['date'], 'forms': len(c['forms']), 'shell': fm['shell']})
write_json(f"{ws['data']}/shells.json", shells)
write_json(f"{ws['data']}/fragments.json", fragments)
write_json(f"{ws['data']}/taxonomies.json", terms)
write_json(f"{ws['data']}/site.json", {'name': survey.get('name'), 'description': survey.get('description'), 'origin': origin, 'lang': survey.get('lang'), 'basePath': base_path, 'exportedAt': now_iso()})
index.sort(key=lambda x: php_strcmp_key(x['permalink']))
write_json(f"{ws['root']}/migration/index.json", index)
write_json(f"{ws['root']}/migration/redirects.json", crawl['redirects'])
write_json(f"{ws['root']}/migration/failures.json", crawl['failures'])

# ---------- 5. Assets ----------
logmsg(f'downloading assets ({len(assets.queue)} queued)…')
assets.flush()
write_json(f"{ws['root']}/migration/assets.json", {'summary': assets.summary(), 'problems': assets.problems()})
kinds: dict = {}
for i in index:
    kinds[i['kind']] = kinds.get(i['kind'], 0) + 1
result = {
    'pages': len(pages), 'kinds': kinds, 'templates': len(groups),
    'shells': len(shells), 'fragments': len(fragments),
    'redirects': len(crawl['redirects']), 'failures': len(crawl['failures']),
    'queryPages': len([p for p in query_old if p in pages]),
    'crawlTruncated': crawl.get('truncated', 0),
    'restItemsNotCrawled': 0 if crawl.get('sample') else len([p for p in meta if p not in pages]),
    'sample': (crawl.get('sample') or {}).get('targets'),
    'assets': assets.summary(), 'pagesWithForms': len([i for i in index if i['forms']]),
}
write_json(f"{ws['root']}/migration/export.json", result)
print(json_encode(result, 4))
