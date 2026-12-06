"""Tiny static file server for the local visual compare (takes the place of `php -S` in the PHP edition).
Usage: python serve.py <dir> <port>. 127.0.0.1 only. /a/ → /a/index.html; unknown paths → 404.html."""
import http.server, os, sys, urllib.parse

ROOT = os.path.realpath(sys.argv[1] if len(sys.argv) > 1 else '.')
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8800


class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=ROOT, **k)

    def log_message(self, *a):
        pass

    def send_head(self):
        p = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        f = os.path.realpath(os.path.join(ROOT, p.lstrip('/')))
        if not f.startswith(ROOT):
            f = ROOT
        if os.path.isfile(f) or os.path.isfile(os.path.join(f, 'index.html')):
            if os.path.isdir(f) and not p.endswith('/'):
                self.path = p + '/' + ('?' + urllib.parse.urlsplit(self.path).query if '?' in self.path else '')
                f = os.path.join(f, 'index.html')
                return self._file(f, 200)
            return super().send_head()
        if os.path.isfile(f + '.html'):
            return self._file(f + '.html', 200)
        return self._file(os.path.join(ROOT, '404.html'), 404)

    def _file(self, f, code):
        if not os.path.isfile(f):
            self.send_error(404)
            return None
        fh = open(f, 'rb')
        self.send_response(code)
        self.send_header('Content-Type', self.guess_type(f))
        self.send_header('Content-Length', str(os.path.getsize(f)))
        self.end_headers()
        return fh


http.server.ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()
