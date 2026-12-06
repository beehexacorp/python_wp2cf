"""Downloads same-site static assets into public/ at the SAME path, so every old URL keeps working.
CSS is parsed for url()/@import and fetched recursively; absolute site URLs inside CSS are relativized."""
from __future__ import annotations

import os
import re

from util import site_path, http_many, relativize, logmsg, enc_path, php_trim

ASSET_EXT = re.compile(r'\.(jpe?g|png|gif|webp|avif|svg|ico|bmp|tiff?|css|js|mjs|json|map|woff2?|ttf|otf|eot|mp4|webm|ogg|mp3|wav|m4a|pdf|docx?|xlsx?|pptx?|zip|rar|7z|csv|txt|xml|gz)$', re.I)
MAX_FILE = 25 * 1024 * 1024  # Workers static assets per-file limit
_ABS = re.compile(r'''(?:https?:)?//[^\s"'()<>,]+|(?<=["'(\s,=])/(?!/)[^\s"'()<>,]+''', re.A)
_REL = re.compile(r'''\b(?:src|href|data-src|data-lazy-src|poster)=["']([^"'\s]+)["']|\bsrcset=["']([^"']+)["']''', re.I | re.A)
_CSS = re.compile(r'''url\(\s*(['"]?)([^'")]+)\1\s*\)|@import\s+(['"])([^'"]+)\3''')


class Assets:
    def __init__(self, origin, hosts, public_dir, concurrency=8, base_path='/'):
        self.origin, self.hosts, self.public_dir, self.concurrency, self.base_path = origin, hosts, public_dir, concurrency, base_path
        self.seen: dict = {}   # path => 'ok' | 'pending' | 'missing:404' | 'too-large' | 'error'
        self.queue: dict = {}  # ordered set

    def is_asset(self, p) -> bool:
        return bool(p) and bool(ASSET_EXT.search(p)) and not p.startswith('/wp-admin') and not p.startswith('/wp-json') \
            and (p.startswith(self.base_path) or bool(re.match(r'^/(wp-content|wp-includes)/', p)))  # subdirectory installs: stay inside the site

    def _add(self, p):
        if self.is_asset(p) and p not in self.seen:
            self.queue[p] = True

    def collect(self, s: str, base: str | None = None) -> None:
        """Scan an HTML/CSS/JSON string for same-site asset URLs and queue them."""
        if not s:
            return
        base = base or self.origin
        s = s.replace('\\/', '/')
        for m in _ABS.finditer(s):
            u = re.sub(r'[.;]+$', '', m.group(0).replace('&amp;', '&'))
            self._add(site_path(u, base, self.hosts))
        # relative references (images/logo.png, ../uploads/x.jpg) in HTML attributes, resolved against base,
        # which should be the URL of the page the HTML comes from
        for m in _REL.finditer(s):
            cands = [re.split(r'\s+', php_trim(x), flags=re.A)[0] for x in m.group(2).split(',')] if m.group(2) else [m.group(1)]
            for u in cands:
                u = u.replace('&amp;', '&')
                if u == '' or u[0] in '/#?{' or re.match(r'^[a-z][a-z0-9+.-]*:', u, re.I):
                    continue
                self._add(site_path(u, base, self.hosts))

    def flush(self) -> None:
        while self.queue:
            batch = list(self.queue)
            self.queue = {}
            todo = {}
            for p in batch:
                if p in self.seen:
                    continue
                dest = self.public_dir + p
                size = os.path.getsize(dest) if os.path.isfile(dest) else 0
                if size > 0 and not p.endswith('.css'):
                    self.seen[p] = 'ok'
                    continue
                self.seen[p] = 'pending'
                todo[p] = self.origin.rstrip('/') + enc_path(p)
            keys = list(todo)
            for i in range(0, len(keys), 40):
                chunk = {k: todo[k] for k in keys[i:i + 40]}
                res = http_many(chunk, self.concurrency, 3)
                for p, r in res.items():
                    self.store(p, chunk[p], r)

    def store(self, p, url, r) -> None:
        if not r['ok']:
            self.seen[p] = f"missing:{r['status']}" if r['status'] else 'error'
            if not r['status']:
                logmsg('asset error', p, r['error'])
            return
        if len(r['body']) > MAX_FILE:
            self.seen[p] = 'too-large'
            logmsg('too large (>25MB), left on origin:', p)
            return
        dest = self.public_dir + p
        body = r['body']
        if p.endswith('.css'):
            css = body.decode('latin-1')  # byte-preserving: only ASCII is rewritten
            self.collect_css(css, url)
            body = relativize(css, self.hosts).encode('latin-1')
        try:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, 'wb') as f:
                f.write(body)
        except OSError:
            self.seen[p] = 'error'
            logmsg('asset not written', p, '(a file and a folder share this path, or the disk is full)')
            return
        self.seen[p] = 'ok'

    def collect_css(self, css: str, base: str) -> None:
        for x in _CSS.finditer(css):
            u = php_trim(x.group(2) or x.group(4) or '')
            if u == '' or u.startswith('data:'):
                continue
            self._add(site_path(u, base, self.hosts))

    def summary(self) -> dict:
        s: dict = {}
        for v in self.seen.values():
            k = v.split(':')[0]
            s[k] = s.get(k, 0) + 1
        return s

    def problems(self) -> list:
        return [{'path': p, 'status': v} for p, v in self.seen.items() if v != 'ok']
