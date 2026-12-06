"""Step 1 — survey a public WordPress site. Usage: python survey.py <url> --out <workspace>
Writes migration/survey.json: REST availability, counts, post types, permalinks, theme/plugins, sitemaps, risks.
exit codes: 0 = WordPress, surveyed · 3 = not WordPress (report printed, nothing else done) · 1 = homepage unreachable"""
import os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'lib'))
from util import (cli_args, fail, workspace, http_get, http_json, site_hosts, site_path, query_path, write_json, logmsg,
                  php_trim, php_strcmp_key, json_encode, now_iso, parse_url)
from dom import dom, qs, qsa, attr, text_content

a = cli_args()
inp = a['_'][0] if a['_'] else None
if not inp or not a.get('out'):
    fail('usage: survey.py <url> --out <dir>', 2)
ws = workspace(a['out'])

home = http_get(inp if inp.startswith('http') else f'https://{inp}', {'tries': 2})
if home['status'] == 0:
    fail(f"homepage unreachable: {home['error']}")
if not home['ok']:
    fail(f"homepage HTTP {home['status']}")
pu = parse_url(home['url']) or {}
origin = f"{pu.get('scheme', 'https')}://{pu.get('host', '')}" + (f":{pu['port']}" if 'port' in pu else '')  # after redirects
hosts = site_hosts(origin)
html = home.text
doc = dom(html)

api_link = attr(qs(doc, 'link[rel="https://api.w.org/"]'), 'href')
rest, rest_root = None, None
for c in [x for x in [api_link, f'{origin}/wp-json/', f'{origin}/?rest_route=/'] if x]:
    try:
        d, _ = http_json(c)
        if isinstance(d, dict) and 'namespaces' in d:
            rest, rest_root = c, d
            break
    except Exception:
        pass


# ---------- Is this WordPress? Checked before anything else; a non-WordPress site stops here ----------
def wp_check():
    h = home['headers']
    gen = str(attr(qs(doc, 'meta[name=generator]'), 'content') or '')

    def same_site(rx):  # asset paths on this site (not hotlinked)
        for m in re.finditer(r'''(?:src|href)=["']([^"']*''' + rx + r'''[^"']*)["']''', html, re.I):
            if site_path(m.group(1), origin, hosts) is not None:
                return True
        return False
    signals = [
        # strong: any one of these is enough
        ['WordPress REST API (wp/v2) answers', 'strong', rest is not None and 'wp/v2' in ((rest_root or {}).get('namespaces') or [])],
        ['<meta name="generator"> says WordPress', 'strong', bool(re.match(r'^WordPress\b', gen, re.I | re.A))],
        ['REST discovery link (rel="https://api.w.org/") in HTML or Link header', 'strong', api_link is not None or 'api.w.org' in h.get('link', '')],
        # medium: two are needed
        ['/wp-content/ assets served from this site', 'medium', same_site('/wp-content/')],
        ['/wp-includes/ assets served from this site', 'medium', same_site('/wp-includes/')],
        ['RSD / xmlrpc.php link or X-Pingback header', 'medium', bool(re.search(r'xmlrpc\.php', html, re.I)) or 'x-pingback' in h],
        ['WordPress emoji / block library scripts', 'medium', bool(re.search(r'wp-emoji-release|wp-block-library|wpemojiSettings', html))],
    ]
    strong = [s for s in signals if s[1] == 'strong' and s[2]]
    medium = [s for s in signals if s[1] == 'medium' and s[2]]
    is_wp = bool(strong) or len(medium) >= 2
    hints = []  # what else it may be (markers only, for the report)
    for name, rx in {
        'Shopify': r'cdn\.shopify\.com|Shopify\.theme', 'Wix': r'static\.wixstatic\.com|wix-code', 'Squarespace': r'static1\.squarespace\.com|Squarespace',
        'Webflow': r'data-wf-site|webflow\.js|assets\.website-files\.com', 'Drupal': r'/sites/default/files/|Drupal\.settings|drupal\.js',
        'Joomla': r'/media/jui/|/media/system/js/|content="Joomla', 'Ghost': r'ghost-(?:url|portal)|content="Ghost', 'Next.js': r'__NEXT_DATA__|/_next/static/',
        'Nuxt': r'__NUXT__|/_nuxt/', 'Gatsby': r'___gatsby', 'Astro': r'/_astro/', 'Hugo': r'content="Hugo', 'Jekyll': r'content="Jekyll',
        'Magento': r'/static/version\d+/frontend/|mage/cookies|"Magento_\w+/js/', 'PrestaShop': r'var prestashop\b|/modules/ps_\w+/',
        'HubSpot CMS': r'/_hcms/|hubspotusercontent|hs-sites\.com', 'Framer': r'framerusercontent\.com',
    }.items():
        if re.search(rx, html, re.A):
            hints.append(name)
    if gen != '' and not re.match(r'^WordPress\b', gen, re.I | re.A):
        hints.insert(0, f'generator: {gen}')
    return {
        'isWordPress': is_wp,
        'rule': 'WordPress if at least 1 strong signal or 2 medium signals',
        'signals': [{'signal': s[0], 'weight': s[1], 'found': s[2]} for s in signals],
        'otherPlatformHints': list(dict.fromkeys(hints)),
        'server': h.get('server'), 'poweredBy': h.get('x-powered-by'),
        'finalUrl': home['url'], 'status': home['status'],
    }


wpc = wp_check()
if wpc['isWordPress']:
    logmsg('WordPress detected: ' + '; '.join(s['signal'] for s in wpc['signals'] if s['found']))
else:
    write_json(ws['survey'], {'input': inp, 'homeUrl': home['url'], 'origin': origin, 'surveyedAt': now_iso(), 'isWordPress': False, 'wordpressCheck': wpc})
    line = lambda s: f"  [{'x' if s['found'] else ' '}] {s['weight']:<6} {s['signal']}"
    sys.stderr.write('\n'.join([
        '', f'wp2cf: {origin} is NOT a WordPress site — nothing was migrated.', '',
        f"  URL checked : {home['url']} (HTTP {home['status']})",
        '  Rule        : ' + wpc['rule'], '  Signals     :',
        *[line(s) for s in wpc['signals']],
        '  Looks like  : ' + (', '.join(wpc['otherPlatformHints']) if wpc['otherPlatformHints'] else 'no known platform marker'),
        '  Server      : ' + (wpc['server'] or '-') + (f" / {wpc['poweredBy']}" if wpc['poweredBy'] else ''),
        f"  Report      : {ws['survey']}", '',
        'wp2cf only migrates WordPress sites. If this is WordPress behind a proxy or with these markers removed,',
        'check that the homepage HTML or /wp-json/ is reachable without login.', '',
    ]) + '\n')
    print(json_encode({'isWordPress': False, 'wordpressCheck': wpc}, 4))
    sys.exit(3)


def rest_url(route, q=''):
    if not rest:
        return None
    if 'rest_route=' in rest:
        return f'{origin}/?rest_route={route}' + (f'&{q}' if q else '')
    return rest.rstrip('/') + route + (f'?{q}' if q else '')


def total(route):
    r = http_get(rest_url(route, 'per_page=1'), {'accept': 'application/json'})
    if not r['ok']:
        return {'error': r['status']}
    v = r['headers'].get('x-wp-total')
    return int(re.match(r'\s*(-?\d*)', v).group(1) or 0) if v is not None else -1


counts: dict = {}
types: list = []
SKIP_TYPES = ['attachment', 'wp_block', 'wp_template', 'wp_template_part', 'wp_navigation', 'wp_font_family', 'wp_font_face', 'wp_global_styles', 'nav_menu_item']
if rest:
    try:
        d, _ = http_json(rest_url('/wp/v2/types'))
        for t in (d.values() if isinstance(d, dict) else d):
            if t.get('slug') not in SKIP_TYPES:
                types.append({'slug': t.get('slug'), 'rest_base': t.get('rest_base'), 'name': t.get('name'),
                              'hierarchical': t.get('hierarchical', False), 'viewable': t.get('viewable', True)})
    except Exception:
        types = [{'slug': 'post', 'rest_base': 'posts'}, {'slug': 'page', 'rest_base': 'pages'}]
    for t in types:
        counts[t['rest_base']] = total(f"/wp/v2/{t['rest_base']}")
    for r in ['categories', 'tags', 'users', 'media', 'comments']:
        counts[r] = total(f'/wp/v2/{r}')

# Sitemaps (recursive)
sitemap_urls, sitemap_queries, sitemap_files, seen_sm = {}, {}, {}, set()
sitemap_source = None
robots = http_get(f'{origin}/robots.txt', {'tries': 2})
sm_roots = [m.group(1) for m in re.finditer(r'^sitemap:\s*(\S+)', robots.text, re.I | re.M | re.A)] + [f'{origin}/wp-sitemap.xml', f'{origin}/sitemap_index.xml', f'{origin}/sitemap.xml']


def walk(url, depth=0):
    global sitemap_source
    if url in seen_sm or depth > 3:
        return
    seen_sm.add(url)
    r = http_get(url, {'tries': 2})
    body = r.text
    if not r['ok'] or not re.search(r'<(urlset|sitemapindex)', body):
        return
    sitemap_source = sitemap_source or url
    sitemap_files[url] = True
    locs = [m.group(1).replace('&amp;', '&') for m in re.finditer(r'<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]]+?)\s*(?:\]\]>)?\s*</loc>', body, re.A)]
    if '<sitemapindex' in body:
        for l in locs:
            walk(l, depth + 1)
    else:
        for l in locs:
            q = query_path(l, origin, hosts)
            if q:
                sitemap_queries[q['from']] = True
            else:
                p = site_path(l, origin, hosts)
                if p:
                    sitemap_urls[p] = True


for s in sm_roots:
    walk(s)  # robots.txt may list only one sub-sitemap; wp-sitemap.xml / Yoast's index has the rest

uniq = lambda rx: list(dict.fromkeys(m.group(1) for m in re.finditer(rx, html)))
theme = uniq(r'''/wp-content/themes/([^/'"]+)/''')
plugins = uniq(r'''/wp-content/plugins/([^/'"]+)/''')
body_class = attr(qs(doc, 'body'), 'class') or ''
fp = re.search(r'\bpage-id-(\d+)\b', body_class, re.A)
front_page_id = int(fp.group(1)) if fp else None

sample_post = None
if rest:
    try:
        d, _ = http_json(rest_url('/wp/v2/posts', 'per_page=1&_fields=link'))
        sample_post = d[0].get('link') if isinstance(d, list) and d else None
    except Exception:
        pass

risks = []
if not rest:
    risks.append('REST API disabled/blocked → fallback: crawl sitemap HTML (less metadata).')
has = lambda p: any(p in x for x in plugins)
if has('woocommerce') or any(t['slug'] == 'product' for t in types):
    risks.append('WooCommerce: cart/checkout/account cannot run on a static site. Catalog pages can be migrated; selling needs another platform.')
for p, n in [['contact-form-7', 'Contact Form 7'], ['wpforms', 'WPForms'], ['gravityforms', 'Gravity Forms'], ['ninja-forms', 'Ninja Forms'], ['fluentform', 'Fluent Forms'], ['elementor-pro', 'Elementor Pro forms']]:
    if has(p):
        risks.append(f'{n}: forms need a replacement endpoint (Worker / form service).')
for f in qsa(doc, 'form'):
    if not re.search('search', (attr(f, 'role') or '') + (attr(f, 'class') or '') + (attr(f, 'action') or ''), re.I):
        risks.append('Homepage has a non-search <form> → needs a replacement.')
        break
if qsa(doc, 'form[role=search], form.search-form, input[name=s]'):
    risks.append('Site search (?s=) will not work statically → replaced by client-side search or removed.')
if has('wpml') or has('polylang') or has('translatepress'):
    risks.append('Multilingual plugin detected → verify language URL prefixes and hreflang.')
if has('elementor'):
    risks.append('Elementor: per-page CSS + frontend JS are carried over; check sliders/popups/animations visually.')
if has('revslider') or has('LayerSlider'):
    risks.append('Slider plugin: JS-driven, check visually.')
if isinstance(counts.get('comments'), int) and counts['comments'] > 0:
    risks.append(f"{counts['comments']} public comments: kept as static HTML; new comments disabled.")
if isinstance(counts.get('media'), int) and counts['media'] > 15000:
    risks.append('Very large media library: Workers static assets max ~20k files per version — may need R2 for uploads.')

srt = lambda d: sorted(d, key=php_strcmp_key)
title_el = qs(doc, 'title')
survey = {
    'input': inp, 'homeUrl': home['url'], 'origin': origin, 'hosts': hosts, 'surveyedAt': now_iso(),
    'name': rest_root['name'] if rest_root and 'name' in rest_root else (attr(qs(doc, 'meta[property="og:site_name"]'), 'content') or php_trim(text_content(title_el))),
    'description': (rest_root or {}).get('description', ''),
    'lang': attr(qs(doc, 'html'), 'lang') or 'en',
    'generator': attr(qs(doc, 'meta[name=generator]'), 'content'),
    'isWordPress': True, 'wordpressCheck': wpc,
    'rest': rest, 'namespaces': (rest_root or {}).get('namespaces', []),
    'seoPlugin': next((n for n in (rest_root or {}).get('namespaces', []) if re.search(r'yoast|rankmath|aioseo|seopress', n, re.I)), None),
    'types': types, 'counts': counts,
    'frontPage': {'type': 'page', 'id': front_page_id} if front_page_id else {'type': 'posts'},
    'samplePost': sample_post, 'permalinkHint': (parse_url(sample_post) or {}).get('path') if sample_post else None,
    'theme': theme, 'plugins': plugins,
    'sitemap': {'source': sitemap_source, 'sources': list(sitemap_files), 'count': len(sitemap_urls)},
    'sitemapPaths': srt(sitemap_urls), 'sitemapQueries': srt(sitemap_queries),
    'risks': risks,
}
write_json(ws['survey'], survey)
logmsg(f"surveyed {origin}: REST {'yes' if rest else 'NO'}, {json_encode(counts)}, sitemap {len(sitemap_urls)} URLs, theme {','.join(theme)}")
print(json_encode({**survey, 'sitemapPaths': f'({len(sitemap_urls)} paths)'}, 4))
