#!/usr/bin/env python3
"""Локальный «GitHub Releases» для отладки: статика с HTTP Range на 127.0.0.1.

Использование: serve.py <каталог> [--port 8765] [--throttle BYTES_PER_S]
  GET и HEAD; Range «bytes=A-B», «bytes=A-», «bytes=-N» -> 206 + Content-Range;
  диапазон за концом файла -> 416 (как CDN GitHub). http.server из стандартной
  библиотеки Range не умеет — а приложение докачивает прерванные загрузки именно
  Range (вживую на CDN: 206, content-range bytes 1000-1099/53923637).
  --throttle замедляет отдачу: проверить прерывание и докачку (исследование: клиент
  убит на 1 179 648 из 3 181 514 байт, повторный запуск продолжил с этого места).
Слушает ТОЛЬКО 127.0.0.1: dev-конфигурация приложения и не примет другой адрес.
Основа — research-ffmpeg/delivery/scripts/serve.py.
"""
import argparse
import http.server
import os
import re
import sys
import time

TYPES = {'.json': 'application/json', '.minisig': 'text/plain; charset=utf-8', '.md': 'text/markdown; charset=utf-8',
         '.txt': 'text/plain; charset=utf-8', '.diff': 'text/plain; charset=utf-8', '.asc': 'text/plain; charset=utf-8',
         '.zip': 'application/zip', '.xz': 'application/x-xz', '.gz': 'application/gzip'}


def make_handler(root, throttle):
    class H(http.server.BaseHTTPRequestHandler):
        server_version = 'fairsave-dev-releases'
        protocol_version = 'HTTP/1.1'

        def log_message(self, fmt, *args):
            sys.stderr.write('%s %s\n' % (time.strftime('%H:%M:%S'), fmt % args))
            sys.stderr.flush()

        def resolve(self):
            rel = self.path.split('?', 1)[0].lstrip('/')
            p = os.path.realpath(os.path.join(root, rel))
            if not (p == root or p.startswith(root + os.sep)) or not os.path.isfile(p):
                return None
            return p

        def empty(self, code, extra=()):
            self.send_response(code)
            for k, v in extra:
                self.send_header(k, v)
            self.send_header('Content-Length', '0')
            self.end_headers()

        def do_HEAD(self):
            self.serve(body=False)

        def do_GET(self):
            self.serve(body=True)

        def serve(self, body):
            p = self.resolve()
            if p is None:
                return self.empty(404)
            size = os.path.getsize(p)
            start, end, code = 0, size - 1, 200
            rng = self.headers.get('Range')
            if rng:
                m = re.fullmatch(r'bytes=(\d*)-(\d*)', rng.strip())
                if not m or (m.group(1) == '' and m.group(2) == ''):
                    return self.empty(416, [('Content-Range', f'bytes */{size}')])
                if m.group(1) == '':          # bytes=-N: последние N байт
                    n = int(m.group(2))
                    start, end = max(0, size - n), size - 1
                else:
                    start = int(m.group(1))
                    end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
                if start >= size or start > end:
                    return self.empty(416, [('Content-Range', f'bytes */{size}')])
                code = 206
            self.send_response(code)
            self.send_header('Content-Type', TYPES.get(os.path.splitext(p)[1], 'application/octet-stream'))
            self.send_header('Content-Length', str(end - start + 1))
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Last-Modified', self.date_time_string(int(os.path.getmtime(p))))
            if code == 206:
                self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
            self.end_headers()
            if not body:
                return
            with open(p, 'rb') as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(64 * 1024, left))
                    if not chunk:
                        break
                    left -= len(chunk)
                    try:
                        self.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        return
                    if throttle:
                        time.sleep(len(chunk) / throttle)
    return H


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('root')
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--throttle', type=int, default=0, help='bytes per second, 0 = unlimited')
    a = ap.parse_args(argv)
    root = os.path.realpath(a.root)
    if not os.path.isdir(root):
        raise SystemExit(f'no such directory: {root}')
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', a.port), make_handler(root, a.throttle))
    srv.daemon_threads = True
    sys.stderr.write(f'serving {root} on http://127.0.0.1:{a.port}/ (throttle {a.throttle or "off"})\n')
    sys.stderr.flush()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
