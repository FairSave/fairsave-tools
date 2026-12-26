"""Локальный издатель: Range так, как его просит докачка приложения; скрипты — исполняемые."""
import http.server
import os
import threading
import unittest
import urllib.error
import urllib.request

from support import REPO, Case
import serve


class Скрипты(Case):
    def test_исполняемые_и_с_bash(self):
        # Git хранит бит исполнения: без него шаг workflow и команда README — «permission denied»
        for folder in ('scripts', 'ci', 'local', 'tools'):
            for name in sorted(os.listdir(os.path.join(REPO, folder))):
                path = os.path.join(REPO, folder, name)
                if name.endswith('.sh') and name != 'common.sh' or name == 'publish.py':
                    self.assertTrue(os.access(path, os.X_OK), f'{folder}/{name}')
                    with open(path, encoding='utf-8') as f:
                        self.assertIn(f.readline().strip(), ('#!/bin/bash', '#!/usr/bin/env python3'), name)


class Сервер(Case):
    def setUp(self):
        root = self.tmp()
        self.data = bytes(range(256)) * 40
        os.makedirs(os.path.join(root, 'tools-1'))
        for name, data in (('tools-1/a.zip', self.data), ('tools-manifest.json', b'{}')):
            with open(os.path.join(root, name), 'wb') as f:
                f.write(data)
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), serve.make_handler(os.path.realpath(root), 0))
        self.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def get(self, path, ask=None, method='GET'):
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', method=method, headers={'Range': ask} if ask else {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers, e.read()

    def test_целиком_и_частями(self):
        for ask, status, part, where in (
            (None, 200, self.data, None),
            ('bytes=1000-', 206, self.data[1000:], 'bytes 1000-10239/10240'),
            ('bytes=1000-1099', 206, self.data[1000:1100], 'bytes 1000-1099/10240'),
            ('bytes=-10', 206, self.data[-10:], 'bytes 10230-10239/10240'),
            ('bytes=10240-', 416, b'', 'bytes */10240'),
        ):
            got, headers, body = self.get('/tools-1/a.zip', ask)
            self.assertEqual((got, body, headers['Content-Range']), (status, part, where))

    def test_чужие_пути_и_head(self):
        for path in ('/tools-1/../../etc/passwd', '/nope.zip', '/tools-1'):
            self.assertEqual(self.get(path)[0], 404)
        status, headers, body = self.get('/tools-manifest.json', method='HEAD')
        self.assertEqual((status, headers['Content-Length'], headers['Content-Type'], body), (200, '2', 'application/json', b''))


if __name__ == '__main__':
    unittest.main()
