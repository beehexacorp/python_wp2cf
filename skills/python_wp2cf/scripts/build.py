"""Step 4 — static build (replaces Astro). Usage: python build.py --out <workspace> [--preview]
content/pages/**/*.html + content/_data/*.json + public/  →  dist/ (what the Cloudflare Worker serves).
Each page = original <head> fragments + SEO tags, the theme shell, the page body. Also sitemap.xml, feed.xml, 404.html."""
import json, os, re, sys, time
from datetime import datetime, timezone
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'lib'))
from util import (cli_args, fail, workspace, read_json, list_files, parse_frontmatter, rrmdir, copy_tree, write_file, esc_html,
                  enc_path, logmsg, php_strcmp_key, real_or)

a = cli_args()
ws = workspace(real_or(a.get('out') or '.'))
preview = bool(a.get('preview')) or os.environ.get('PUBLIC_PREVIEW') == '1'
dist = f"{ws['root']}/dist"
site = read_json(f"{ws['data']}/site.json") or fail('no content/_data/site.json — run export.py first')
as_map = lambda x: x if isinstance(x, dict) else {}  # PHP writes an empty map as []
shells = as_map(read_json(f"{ws['data']}/shells.json", {}))
fragments = as_map(read_json(f"{ws['data']}/fragments.json", {}))
truthy = lambda v: v not in (None, False, 0, '', '0', [], {})

items = []
for rel in list_files(f"{ws['content']}/pages"):
    if not rel.endswith('.html'):
        continue
    with open(f"{ws['content']}/pages{rel}", encoding='utf-8', errors='surrogateescape', newline='') as f:
        fm, body = parse_frontmatter(f.read())
    if not truthy(fm.get('permalink')):
        continue
    items.append({**fm, 'body': body.rstrip('\n')})
items.sort(key=lambda i: php_strcmp_key(i['permalink']))

# most used shell — for pages that have none (404, new pages). Ties: the first one seen (PHP arsort is stable)
counts: dict = {}
for i in items:
    if truthy(i.get('shell')):
        counts[i['shell']] = counts.get(i['shell'], 0) + 1
top = sorted(counts.items(), key=lambda kv: -kv[1])
default_shell = shells[top[0][0]] if top else {'before': '', 'after': ''}


def mark_current(html, permalink):
    """Re-add WordPress "current menu item" state for this page (stripped so shells dedupe)."""
    rx = r'(<li[^>]*class=")([^"]*)("[^>]*>\s*<a[^>]*href="' + re.escape(permalink) + r'")'
    return re.sub(rx, lambda m: m.group(1) + m.group(2) + ' current-menu-item current_page_item' + m.group(3).replace('<a', '<a aria-current="page"', 1), html, flags=re.A)


frag = lambda ids: '\n'.join(fragments.get(i, '') for i in (ids or []))
attr = lambda s: s.replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;').replace('>', '&gt;')


def render(it, shells_map, def_shell):
    shell = {'before': '', 'after': ''} if truthy(it.get('fullBody')) else (
        shells_map[it['shell']] if truthy(it.get('shell')) and it['shell'] in shells_map else def_shell)
    title = esc_html(it.get('title') if it.get('title') is not None else '')
    fill = lambda h: mark_current(h, it['permalink']).replace('<!--WP2CF-TITLE-->', title)
    html = fill(shell['before']) + it['body'] + fill(shell['after'])
    # Old query URLs of this page (/blogs/?query-9-page=2, /?p=12): a static host serves this page for them, so send
    # the visitor to where that content lives now. Keys = content params only, sorted (see lib/util.py).
    alias = ''
    if truthy(it.get('queryAliases')):
        js = json.dumps(it['queryAliases'], separators=(',', ':'))  # PHP json_encode(…, JSON_UNESCAPED_SLASHES): \uXXXX for non-ASCII
        alias = ('<script id="wp2cf-query-alias">(function(m){var q=location.search.slice(1).split(\'&\').filter(function(x){return /^(query-\\d+-page|paged|page|page_id|p|cat|tag|author|m|year|monthnum|day|cpage|e-page-[\\w-]+|product-page)=[\\w-]+$/.test(x)}).sort().join(\'&\');if(q&&m[q])location.replace(m[q]+location.hash)})('
                 + js + ')</script>')
    t = it.get('title') if it.get('title') is not None else site['name']
    seo = it['seo'] if truthy(it.get('seo')) else '<title>' + esc_html(t) + '</title>'
    lang = it.get('lang') if it.get('lang') is not None else (site.get('lang') if site.get('lang') is not None else 'en')
    return ('<!doctype html>\n<html lang="' + attr(lang) + '">\n<head>\n<meta charset="utf-8" />\n'
            + (alias + '\n' if alias else '') + ('<meta name="robots" content="noindex, nofollow" />\n' if preview else '')
            + seo + '\n' + frag(it.get('head')) + '\n</head>\n<body class="' + attr(it.get('bodyClass') or '') + '">\n'
            + html + '\n' + frag(it.get('foot')) + '\n</body>\n</html>\n')


rrmdir(dist)
os.makedirs(dist, exist_ok=True)
copy_tree(ws['public'], dist)  # uploads, theme/plugin assets, _redirects, _headers

for it in items:
    d = it['permalink'].strip('/')
    write_file(f"{dist}/{'' if d == '' else d + '/'}index.html", render(it, shells, default_shell))

# 404: reuse the head (theme CSS) of the homepage so it looks like the site
home = next((i for i in items if i['permalink'] == site['basePath']), None) or (items[0] if items else {})
name = site['name']
write_file(f'{dist}/404.html', render({
    'permalink': '/404/', 'title': f'404 – {name}', 'head': home.get('head') or [], 'foot': home.get('foot') or [], 'lang': home.get('lang'), 'bodyClass': 'error404',
    'seo': '<title>' + esc_html(f'404 – {name}') + '</title><meta name="robots" content="noindex">',
    'body': '<section class="error-404 not-found" style="padding:4rem 1rem;text-align:center"><h1 class="page-title">404</h1><p>Page not found.</p><p><a href="' + attr(site['basePath']) + '">← ' + esc_html(name) + '</a></p></section>',
}, shells, {'before': '', 'after': ''}))

abs_url = lambda p: site['origin'].rstrip('/') + enc_path(p)
# sitemap.xml: indexable, non-paginated, non-query pages
urls = []
for i in items:
    if re.search(r'''<meta[^>]+name=["']robots["'][^>]+noindex''', i.get('seo') or '', re.I) or truthy(i.get('queryOf')) or re.search(r'/page/\d+/?$', i['permalink']):
        continue
    lm = i.get('modified') if i.get('modified') is not None else i.get('date')
    urls.append('<url><loc>' + esc_html(abs_url(i['permalink'])) + '</loc>' + ('<lastmod>' + lm[:10] + '</lastmod>' if truthy(lm) else '') + '</url>')
write_file(f'{dist}/sitemap.xml', '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + '\n'.join(urls) + '\n</urlset>\n')


def rss_date(s):
    try:
        t = datetime.fromisoformat(s.replace('Z', '+00:00'))
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return t.astimezone(timezone.utc).strftime('%a, %d %b %Y %H:%M:%S') + ' GMT'
    except ValueError:
        return time.strftime('%a, %d %b %Y %H:%M:%S', time.gmtime(0)) + ' GMT'


# feed.xml: 20 newest posts
posts = sorted([i for i in items if (i.get('kind') or '') == 'post' and truthy(i.get('date'))], key=lambda i: php_strcmp_key(i['date']), reverse=True)
entries = []
for p in posts[:20]:
    l = abs_url(p['permalink'])
    entries.append('<item><title>' + esc_html(p.get('title') or '') + f'</title><link>{l}</link><guid>{l}</guid><pubDate>' + rss_date(p['date'])
                   + '</pubDate><description>' + esc_html(p.get('excerpt') or '') + '</description></item>')
write_file(f'{dist}/feed.xml', '<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel><title>' + esc_html(site['name']) + '</title><link>'
           + esc_html(site['origin'].rstrip('/') + site['basePath']) + '</link><description>' + esc_html(site.get('description') or '') + '</description>\n'
           + '\n'.join(entries) + '\n</channel></rss>\n')

if preview:
    try:
        with open(f'{dist}/_headers', 'a') as f:
            f.write('\n/*\n  X-Robots-Tag: noindex, nofollow\n')
    except OSError:
        fail(f'cannot write {dist}/_headers (preview noindex header)')
logmsg(f'built {len(items)} pages → {dist}' + (' (preview, noindex)' if preview else ''))
print(json.dumps({'pages': len(items), 'dist': dist, 'preview': preview}).replace('/', '\\/'))
