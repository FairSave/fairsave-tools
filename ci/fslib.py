"""Общие помощники CI-скриптов fairsave-tools (только стандартная библиотека Python 3.9+).

Всё, что попадает в манифест, вычисляется из БАЙТОВ (размер, sha256, карта файлов,
minos), а не из конфигурации: конфигурация может врать, байты — нет.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile

FORMAT = 'fairsave-tools/1'
USER_AGENT = 'fairsave-tools-ci'

# Платформы — ровно как их называет приложение: std::env::consts::{OS}-{ARCH}.
PLATFORMS = ('macos-aarch64', 'macos-x86_64', 'windows-x86_64', 'windows-aarch64')


def vtuple(v):
    """'9.0.2-fs12' -> (9, 0, 2, 12); числа по порядку, всё прочее игнорируется."""
    return tuple(int(x) for x in re.findall(r'\d+', v or '0'))


def version_le(a, b):
    """Та же семантика, что manifest::version_le в приложении: недостающие части = 0."""
    def parse(v):
        out = []
        for part in re.split(r'[.+-]', v):
            m = re.match(r'\d*', part).group(0)
            out.append(int(m) if m else 0)
        return out
    x, y = parse(a), parse(b)
    n = max(len(x), len(y))
    x += [0] * (n - len(x))
    y += [0] * (n - len(y))
    return x <= y


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def safe_relative(path):
    """Путь внутри архива/папки установки: только обычные компоненты, без .., без абсолютных.

    Зеркалит manifest::safe_relative в приложении (D8 из матрицы подделок:
    «../../../bin/sh» в карте файлов отвергается)."""
    if not path or path.startswith(('/', '\\')) or '\\' in path or ':' in path:
        return False
    parts = path.split('/')
    return all(p not in ('', '.', '..') for p in parts)


def zip_facts(zip_path):
    """Размер, sha256, сумма распакованных байтов и список файлов архива."""
    blob_size = os.path.getsize(zip_path)
    digest = sha256_file(zip_path)
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        names = [i.filename for i in infos if not i.is_dir()]
        unpacked = sum(i.file_size for i in infos)
        for i in infos:
            mode = (i.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise SystemExit(f'{zip_path}: symlink {i.filename} (the app refuses archives with symlinks)')
            if not safe_relative(i.filename.rstrip('/')):
                raise SystemExit(f'{zip_path}: unsafe path {i.filename!r}')
    return {'size': blob_size, 'sha256': digest, 'unpacked_size': unpacked, 'names': names}


def zip_member_sha256(zip_path, names):
    out = {}
    with zipfile.ZipFile(zip_path) as zf:
        for n in names:
            h = hashlib.sha256()
            with zf.open(n) as f:
                for chunk in iter(lambda: f.read(1 << 20), b''):
                    h.update(chunk)
            out[n] = h.hexdigest()
    return out


def macho_minos(path):
    """minos из LC_BUILD_VERSION (vtool, есть в Xcode/CLT). None, если не Mach-O."""
    with open(path, 'rb') as f:
        magic = f.read(4)
    if magic not in (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xfe\xed\xfa\xcf', b'\xbe\xba\xfe\xca'):
        return None
    out = subprocess.run(['vtool', '-show-build', path], capture_output=True, text=True, check=False).stdout
    mins = re.findall(r'minos (\d+(?:\.\d+)*)', out)
    return max(mins, key=vtuple) if mins else None


def http_get(url, timeout=60):
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def download(url, dest, timeout=120):
    """Скачать в dest через .part; GitHub отдаёт 302 на CDN, urllib идёт по нему сам."""
    tmp = dest + '.part'
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, 'wb') as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    os.replace(tmp, dest)
    return dest


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def first_redirect(url):
    """Location первого 302 — без следования (D6: тег релиза без api.github.com и его 60 запросов/ч)."""
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        opener.open(urllib.request.Request(url, method='HEAD', headers={'User-Agent': USER_AGENT}), timeout=30)
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            return e.headers['Location']
        raise
    raise RuntimeError(f'no redirect from {url}')


def tag_from_location(location):
    """'https://github.com/o/r/releases/tag/v2.9.7' или '.../releases/download/v2.9.7/x' -> 'v2.9.7'."""
    m = re.search(r'/releases/(?:tag|download)/([^/]+)', location or '')
    if not m:
        raise ValueError(f'no release tag in Location {location!r}')
    return m.group(1)


def read_bytes(path):
    with open(path, 'rb') as f:
        return f.read()


def read_text(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def load_json(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        if default is not None:
            return default
        raise


def dump_json(obj, path=None):
    text = json.dumps(obj, indent=1, ensure_ascii=False) + '\n'
    if path is None:
        sys.stdout.write(text)
    else:
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
    return text


def gh_output(**kv):
    """Выходы шага GitHub Actions ($GITHUB_OUTPUT), а локально — в stdout."""
    path = os.environ.get('GITHUB_OUTPUT')
    lines = []
    for k, v in kv.items():
        v = '' if v is None else str(v)
        if '\n' in v:
            lines.append(f'{k}<<__FS_EOF__\n{v}\n__FS_EOF__')
        else:
            lines.append(f'{k}={v}')
    text = '\n'.join(lines) + '\n'
    if path:
        with open(path, 'a', encoding='utf-8') as f:
            f.write(text)
    else:
        sys.stdout.write(text)


def gh_summary(markdown):
    path = os.environ.get('GITHUB_STEP_SUMMARY')
    if path:
        with open(path, 'a', encoding='utf-8') as f:
            f.write(markdown.rstrip('\n') + '\n')
    else:
        sys.stderr.write(markdown.rstrip('\n') + '\n')


def gh_warning(message):
    # Аннотация видна на странице прогона; локально просто строка в stderr.
    sys.stderr.write(f'::warning::{message}\n')
