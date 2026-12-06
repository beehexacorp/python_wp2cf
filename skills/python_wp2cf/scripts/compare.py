"""Step 6 — visual comparison old vs new. Usage:
  python compare.py --out <workspace> --target <http://127.0.0.1:8800 | https://preview…> [--n 12] [--paths /a/,/b/] [--height 3000]
Screenshots: Playwright via Node (scripts/shot.mjs scrolls the page, so lazy-loaded images load, and freezes
animations); otherwise a Chrome/Chromium binary (WP2CF_CHROME, or on PATH, or a Playwright download) driven from the
command line — that cannot scroll, so lazy-loaded content may differ: treat its numbers as a rough guide.
Screenshots both sites at desktop (1366) and mobile (390), computes the % of differing pixels, writes
migration/compare/<slug>-<vp>.png (old | new | diff side by side) and migration/compare/report.json.
Pixel work uses Pillow when installed (fast), else a pure-Python PNG codec (same numbers, much slower).
The agent then LOOKS at the worst images and fixes templates/CSS."""
import glob, json, os, shutil, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'lib'))
from util import cli_args, fail, workspace, read_json, write_json, rrmdir, slugify, rawurlencode, logmsg, real_or, json_encode
from png import read_png, write_png, MtRand

try:
    from PIL import Image, ImageChops, ImageMath
except ImportError:
    Image = None

a = cli_args()
ws = workspace(real_or(a.get('out') or '.'))
if not a.get('target') or a['target'] is True:
    fail('usage: compare.py --out <dir> --target <url>', 2)
out_dir = f"{ws['root']}/migration/compare"


def skip(reason, fix):
    """No way to take screenshots: still write report.json (one "skipped" row with the reason)"""
    rrmdir(out_dir)
    write_json(f'{out_dir}/report.json', [{'skipped': True, 'reason': reason, 'fix': fix}])
    fail(f'compare skipped: {reason}. {fix}', 2)


def find_chrome():
    for b in [x for x in [os.environ.get('WP2CF_CHROME'), 'chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable', 'chrome'] if x]:
        p = b if os.path.isabs(b) and os.path.exists(b) else shutil.which(b)
        if p:
            return p
    for p in sorted(glob.glob(os.path.expanduser('~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome'))):
        return p
    return None


chrome = find_chrome()
node = shutil.which('node')
use_pw = False
if node and not os.environ.get('WP2CF_NO_PLAYWRIGHT'):
    fd, t = tempfile.mkstemp(suffix='.json', prefix='wp2cf-probe-')
    os.write(fd, b'[]'); os.close(fd)
    use_pw = subprocess.run([node, f'{HERE}/shot.mjs', t], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    os.unlink(t)
if not use_pw and not chrome:
    skip('no browser: Node is not installed (Playwright) and no Chrome/Chromium binary was found' if not node
         else ('no browser: WP2CF_NO_PLAYWRIGHT is set and no Chrome/Chromium binary was found' if os.environ.get('WP2CF_NO_PLAYWRIGHT')
               else 'no browser: Playwright is not installed for Node and no Chrome/Chromium binary was found'),
         'Install Playwright (npm i -g playwright && npx playwright install chromium) or a Chrome/Chromium binary, or set WP2CF_CHROME=/path/to/chrome')
logmsg('screenshots via ' + ('Playwright' if use_pw else f'Chrome CLI ({chrome}): no scrolling, numbers are a rough guide')
       + ('' if Image else '; Pillow not installed: slow pure-Python pixel diff'))

survey = read_json(ws['survey'])
index = read_json(f"{ws['root']}/migration/index.json", [])
rrmdir(out_dir)
os.makedirs(out_dir, exist_ok=True)
H = int(a.get('height', 3000))

if a.get('paths') and a['paths'] is not True:
    paths = str(a['paths']).split(',')
else:
    n = int(a.get('n', 12))
    by_kind = {}
    for i in index:
        by_kind.setdefault(i['kind'], i['permalink'])
    sel = dict.fromkeys([(read_json(f"{ws['data']}/site.json", {}) or {}).get('basePath', '/'), *by_kind.values()])
    rest = [i['permalink'] for i in index if i['permalink'] not in sel]
    rng = MtRand(7)  # same seed and generator as PHP mt_srand(7)/mt_rand: both editions pick the same pages
    while len(sel) < n and rest:
        sel[rest.pop(rng.range(0, len(rest) - 1))] = None
    paths = list(sel)

VIEWPORTS = [['desktop', 1366, None], ['mobile', 390, 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1']]


def shot(url, w, h, ua, file):
    cmd = [chrome, '--headless=new', '--no-sandbox', '--disable-gpu', '--hide-scrollbars', '--force-device-scale-factor=1',
           f'--window-size={w},{h}', '--virtual-time-budget=' + (os.environ.get('WP2CF_WAIT_MS') or '15000'), '--run-all-compositor-stages-before-draw', f'--screenshot={file}']
    if ua:
        cmd.append(f'--user-agent={ua}')
    cmd.append(url)
    if os.path.exists(file):
        os.unlink(file)
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
    except subprocess.TimeoutExpired:
        pass
    return os.path.isfile(file) and os.path.getsize(file) > 0


tmp = tempfile.mkdtemp(prefix='wp2cf-compare-')
jobs = []
# query pages were exported under a static path (/blog/?paged=2 → /blog/page/2/): screenshot the old site at its
# original URL (crawl.json queries: static path → old URL)
cq = (read_json(f"{ws['root']}/migration/crawl.json", {}) or {}).get('queries')
old_url_of = cq if isinstance(cq, dict) else {}
encp = lambda p: '/'.join(rawurlencode(x) for x in p.split('/'))
for vp, w, ua in VIEWPORTS:
    for p in paths:
        enc = encp(p)
        old = old_url_of.get(p)
        if old is None:
            old_enc = enc
        else:
            b, sep, q = old.partition('?')
            old_enc = encp(b) + sep + q
        jobs.append({'vp': vp, 'path': p, 'width': w, 'ua': ua, 'url': survey['origin'].rstrip('/') + old_enc, 'out': f'{tmp}/{len(jobs)}-old.png'})
        jobs.append({'vp': vp, 'path': p, 'width': w, 'ua': ua, 'url': str(a['target']).rstrip('/') + enc, 'out': f'{tmp}/{len(jobs)}-new.png'})
done = {}
if use_pw:
    with open(f'{tmp}/jobs.json', 'w') as f:
        json.dump([{'url': j['url'], 'width': j['width'], 'height': 900, 'ua': j['ua'], 'out': j['out']} for j in jobs], f)
    r = subprocess.run([node, f'{HERE}/shot.mjs', f'{tmp}/jobs.json'], capture_output=True, text=True)
    line = next((l for l in reversed(r.stdout.strip().split('\n')) if l.startswith('[')), '[]')
    try:
        for x in json.loads(line):
            done[x['out']] = bool(x.get('ok'))
    except ValueError:
        pass
else:
    for j in jobs:
        done[j['out']] = shot(j['url'], j['width'], H, j['ua'], j['out'])


def diff_pillow(fa, fb, w, file):
    A, B = Image.open(fa).convert('RGB'), Image.open(fb).convert('RGB')
    if use_pw:
        ha, hb = A.height, B.height
    else:  # last row that is not (almost) white — content height inside the fixed-size screenshot
        def content_height(im):
            r, g, b = [x.point(lambda v: 255 if v < 250 else 0) for x in im.split()]
            box = ImageChops.lighter(ImageChops.lighter(r, g), b).getbbox()
            return box[3] if box else 1
        ha, hb = content_height(A), content_height(B)
    hh = min(5000 if use_pw else H, max(ha, hb))
    ca, cb = Image.new('RGB', (w, hh), (255, 255, 255)), Image.new('RGB', (w, hh), (255, 255, 255))
    ca.paste(A.crop((0, 0, min(w, A.width), min(hh, A.height))), (0, 0))
    cb.paste(B.crop((0, 0, min(w, B.width), min(hh, B.height))), (0, 0))
    dr, dg, db = [x.convert('I') for x in ImageChops.difference(ca, cb).split()]
    mask = ImageMath.lambda_eval(lambda e: (e['r'] + e['g'] + e['b'] > 48) * 255, r=dr, g=dg, b=db).convert('L')
    bad = mask.histogram()[255]
    r1, g1, b1 = [x.convert('I') for x in ca.split()]
    grey = ImageMath.lambda_eval(lambda e: (e['r'] + e['g'] + e['b']) / 15 + 200, r=r1, g=g1, b=b1).convert('L').convert('RGB')
    panel = Image.composite(Image.new('RGB', (w, hh), (255, 0, 0)), grey, mask)
    out = Image.new('RGB', (w * 3 + 20, hh), (136, 136, 136))
    out.paste(ca, (0, 0)); out.paste(cb, (w + 10, 0)); out.paste(panel, (w * 2 + 20, 0))
    out.save(file)
    return bad, hh, ha, hb


def diff_pure(fa, fb, w, file):
    A, B = read_png(fa), read_png(fb)
    if not A or not B:
        return None

    def content_height(im):
        iw, ih, rows = im
        for y in range(ih - 1, -1, -1):
            row = rows[y]
            for x in range(0, iw, 3):
                if row[x * 3] < 250 or row[x * 3 + 1] < 250 or row[x * 3 + 2] < 250:
                    return y + 1
        return 1
    ha, hb = (A[1], B[1]) if use_pw else (content_height(A), content_height(B))
    hh = min(5000 if use_pw else H, max(ha, hb))
    white = b'\xff' * (w * 3)
    canvas = lambda im, y: (im[2][y][:w * 3] + white)[:w * 3] if y < im[1] else white
    bad, out_rows, cache = 0, [], {}
    grey_sep, sep = b'\x88' * 30, b'\x88' * 30
    for y in range(hh):
        r1, r2 = canvas(A, y), canvas(B, y)
        if r1 == r2:
            if r1 not in cache:
                cache[r1] = bytes(200 + (r1[k] + r1[k + 1] + r1[k + 2]) // 15 for k in range(0, w * 3, 3) for _ in range(3))
            panel = cache[r1]
        else:
            pb = bytearray(w * 3)
            for k in range(0, w * 3, 3):
                d = abs(r1[k] - r2[k]) + abs(r1[k + 1] - r2[k + 1]) + abs(r1[k + 2] - r2[k + 2])
                if d > 48:
                    bad += 1
                    pb[k:k + 3] = b'\xff\x00\x00'
                else:
                    v = 200 + (r1[k] + r1[k + 1] + r1[k + 2]) // 15
                    pb[k] = pb[k + 1] = pb[k + 2] = v
            panel = bytes(pb)
        out_rows.append(r1 + grey_sep + r2 + sep + panel)
    write_png(file, w * 3 + 20, hh, out_rows)
    return bad, hh, ha, hb


report = []
for k in range(0, len(jobs), 2):
    jo, jn = jobs[k], jobs[k + 1]
    ok_o, ok_n = bool(done.get(jo['out'])), bool(done.get(jn['out']))
    r = {'path': jo['path'], 'viewport': jo['vp'], 'old': 'ok' if ok_o else 'screenshot failed', 'new': 'ok' if ok_n else 'screenshot failed'}
    if ok_o and ok_n:
        w = jo['width']
        file = f"{out_dir}/{slugify(jo['path']) if jo['path'].strip('/') != '' else 'home'}-{jo['vp']}.png"
        try:
            res = diff_pillow(jo['out'], jn['out'], w, file) if Image else diff_pure(jo['out'], jn['out'], w, file)
        except Exception as e:
            logmsg('diff failed', jo['path'], str(e))
            res = None
        if res:
            bad, hh, ha, hb = res
            r.update({'diffPct': round(100 * bad / (w * hh), 2), 'heightOld': ha, 'heightNew': hb, 'image': 'migration/compare/' + os.path.basename(file)})
    report.append(r)
    logmsg(f"compare {jo['vp']} {jo['path']} → {r.get('diffPct', r['new'])}%")
rrmdir(tmp)
report.sort(key=lambda x: -x.get('diffPct', 999))
write_json(f'{out_dir}/report.json', report)
ok = [x for x in report if 'diffPct' in x]
print(json_encode({'samples': len(report), 'avgDiffPct': round(sum(x['diffPct'] for x in ok) / len(ok), 2) if ok else None, 'worst': report[:6]}, 4))
