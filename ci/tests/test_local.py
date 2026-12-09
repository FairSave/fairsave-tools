"""local/serve.py: Range так, как его ждёт докачка приложения (toolstore::download_resumable).
Сервер настоящий (ThreadingHTTPServer на свободном порту), клиент — urllib.
Плюс: всё, что README и workflow запускают напрямую, исполняемое."""
import http.server
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LOCAL = os.path.join(REPO, 'local')
sys.path.insert(0, LOCAL)
import serve  # noqa: E402


class Команды(unittest.TestCase):
    """Живая находка 2026-10-21: local/*.sh и local/*.py были созданы без бита исполнения —
    `local/start.sh` из README отвечал «permission denied», а publish.py падал на последнем
    шаге: «PermissionError: [Errno 13] Permission denied: '…/local/use.sh'». Git хранит бит
    исполнения, поэтому его и проверяем."""

    def test_команды_из_readme_исполняемые(self):
        with open(os.path.join(REPO, 'README.md'), encoding='utf-8') as f:
            readme = f.read()
        cmds = set()
        for block in re.findall(r'```sh\n(.*?)```', readme, re.S):
            for line in block.splitlines():
                # «FS_THROTTLE=400000 local/start.sh»: переменные окружения перед командой не в счёт
                words = [w for w in line.split() if not re.fullmatch(r'[A-Z_][A-Z0-9_]*=\S*', w)]
                if words and re.fullmatch(r'(local|scripts|tools|ci)/[\w./-]+', words[0]):
                    cmds.add(words[0])
        self.assertTrue({'local/start.sh', 'local/stop.sh', 'local/use.sh'} <= cmds, cmds)
        for c in sorted(cmds):
            p = os.path.join(REPO, c)
            if not os.path.isfile(p):
                continue  # tools/target/release/fs-* появляются после cargo build
            self.assertTrue(os.access(p, os.X_OK), f'{c}: README runs it directly, but it is not executable')

    def test_шелл_скрипты_исполняемые_и_с_bash(self):
        # workflow зовёт scripts/build-macos.sh, а тот — шаги 00…40 напрямую
        for d in ('scripts', 'local', 'tools'):
            for name in sorted(os.listdir(os.path.join(REPO, d))):
                if not name.endswith('.sh') or name == 'common.sh':
                    continue  # common.sh только подключается (source)
                p = os.path.join(REPO, d, name)
                self.assertTrue(os.access(p, os.X_OK), f'{d}/{name} is not executable')
                with open(p, encoding='utf-8') as f:
                    self.assertEqual(f.readline().strip(), '#!/bin/bash', f'{d}/{name}: shebang')


class Сервер(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp(prefix='fs-serve-')
        cls.data = bytes(range(256)) * 40  # 10 240 байт
        os.makedirs(os.path.join(cls.root, 'tools-1'))
        with open(os.path.join(cls.root, 'tools-1', 'a.zip'), 'wb') as f:
            f.write(cls.data)
        with open(os.path.join(cls.root, 'tools-manifest.json'), 'w') as f:
            f.write('{}')
        cls.srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), serve.make_handler(os.path.realpath(cls.root), 0))
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.root)

    def get(self, path, rng=None, method='GET'):
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', method=method)
        if rng:
            req.add_header('Range', rng)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_целиком_и_с_середины(self):
        st, h, body = self.get('/tools-1/a.zip')
        self.assertEqual((st, body, h['Accept-Ranges']), (200, self.data, 'bytes'))
        st, h, body = self.get('/tools-1/a.zip', 'bytes=1000-')
        self.assertEqual((st, body, h['Content-Range']), (206, self.data[1000:], 'bytes 1000-10239/10240'))
        st, h, body = self.get('/tools-1/a.zip', 'bytes=1000-1099')
        self.assertEqual((st, len(body), h['Content-Range']), (206, 100, 'bytes 1000-1099/10240'))
        st, h, body = self.get('/tools-1/a.zip', 'bytes=-10')
        self.assertEqual((st, body), (206, self.data[-10:]))

    def test_за_концом_файла_416_и_чужие_пути_404(self):
        st, h, _ = self.get('/tools-1/a.zip', 'bytes=10240-')
        self.assertEqual((st, h['Content-Range']), (416, 'bytes */10240'))
        self.assertEqual(self.get('/tools-1/../../etc/passwd')[0], 404)
        self.assertEqual(self.get('/nope.zip')[0], 404)

    def test_head_без_тела(self):
        st, h, body = self.get('/tools-manifest.json', method='HEAD')
        self.assertEqual((st, h['Content-Length'], body, h['Content-Type']), (200, '2', b'', 'application/json'))


if __name__ == '__main__':
    unittest.main()
