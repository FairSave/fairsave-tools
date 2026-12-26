"""Общие помощники CI-скриптов fairsave-tools (только стандартная библиотека Python 3.9+)."""
import email.utils
import hashlib
import json
import os
import re
import struct
import sys
import time
import urllib.error
import urllib.request
import zipfile

FORMAT = 'fairsave-tools/1'
USER_AGENT = 'fairsave-tools-ci'
# Как их называет приложение: std::env::consts::{OS}-{ARCH}
PLATFORMS = ('macos-aarch64', 'macos-x86_64', 'windows-x86_64', 'windows-aarch64')
# Фраза для «О программе» из юридического чек-листа FFmpeg (ffmpeg.org/legal.html)
ABOUT = 'This software uses libraries from the FFmpeg project under the LGPLv2.1'
MACHO_64 = b'\xcf\xfa\xed\xfe'
MACHO_MAGIC = (MACHO_64, b'\xca\xfe\xba\xbe', b'\xfe\xed\xfa\xcf', b'\xbe\xba\xfe\xca')

# Рецепт сборки: по нему считается имя архива скриптов, и он же целиком лежит в релизе
RECIPE = ('scripts', 'ci', '.github/workflows')
RECIPE_SKIP = ('__pycache__', 'tests')


# ---------- версии ----------

def vtuple(v):
    """'9.0.2-fs12' -> (9, 0, 2, 12): только числа, по порядку."""
    return tuple(int(x) for x in re.findall(r'\d+', v or '0'))


def version_le(a, b):
    """Как manifest::version_le приложения: недостающие части — нули."""
    def parse(v):
        return [int(re.match(r'\d*', part).group(0) or 0) for part in re.split(r'[.+-]', v)]
    x, y = parse(a), parse(b)
    n = max(len(x), len(y))
    return x + [0] * (n - len(x)) <= y + [0] * (n - len(y))


# ---------- файлы ----------

def read_bytes(path):
    with open(path, 'rb') as f:
        return f.read()


def read_text(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def write_text(path, text):
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)


def load_json(path):
    return json.loads(read_text(path))


def dump_json(obj, path):
    write_text(path, json.dumps(obj, indent=1, ensure_ascii=False) + '\n')


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_stream(f):
    h = hashlib.sha256()
    for chunk in iter(lambda: f.read(1 << 20), b''):
        h.update(chunk)
    return h.hexdigest()


def sha256_file(path):
    with open(path, 'rb') as f:
        return sha256_stream(f)


def recipe_files(repo):
    """Файлы рецепта: [(путь от корня, исполняемый ли)]."""
    found = [os.path.join(repo, 'LICENSE')]
    for top in RECIPE:
        for root, dirs, files in os.walk(os.path.join(repo, top)):
            dirs[:] = [d for d in dirs if d not in RECIPE_SKIP]
            found += [os.path.join(root, f) for f in files if f != '.DS_Store']
    return sorted((os.path.relpath(p, repo).replace(os.sep, '/'), os.access(p, os.X_OK)) for p in found)


def recipe_name(repo):
    """Имя архива скриптов: тот же рецепт — то же имя, и BUILDINFO сборки называет его заранее."""
    lines = [f'{rel}\0{int(exe)}\0{sha256_file(os.path.join(repo, rel))}\n' for rel, exe in recipe_files(repo)]
    return f'fairsave-tools-build-scripts-{sha256_bytes("".join(lines).encode())[:12]}'


# ---------- архивы ----------

def safe_relative(path):
    """Как manifest::safe_relative приложения: только обычные части, без «..», дисков и корня."""
    if not path or path.startswith(('/', '\\')) or '\\' in path or ':' in path:
        return False
    return all(p not in ('', '.', '..') for p in path.split('/'))


def zip_facts(zip_path):
    """Размер, sha256, объём распакованного и имена файлов; ссылки и опасные пути — отказ."""
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
    for i in infos:
        if (i.external_attr >> 16) & 0o170000 == 0o120000:
            raise SystemExit(f'{zip_path}: symlink {i.filename} (the app refuses archives with symlinks)')
        if not safe_relative(i.filename.rstrip('/')):
            raise SystemExit(f'{zip_path}: unsafe path {i.filename!r}')
    return {'size': os.path.getsize(zip_path), 'sha256': sha256_file(zip_path),
            'unpacked_size': sum(i.file_size for i in infos), 'names': [i.filename for i in infos if not i.is_dir()]}


def zip_member_sha256(zip_path, names):
    out = {}
    with zipfile.ZipFile(zip_path) as zf:
        for n in names:
            with zf.open(n) as f:
                out[n] = sha256_stream(f)
    return out


def macho_minos(data):
    """Самая старая macOS, на которой запустится программа, — из её LC_BUILD_VERSION; не нашлась — None."""
    if data[:4] != MACHO_64:
        return None
    at, commands = 32, struct.unpack_from('<I', data, 16)[0]
    for _ in range(commands):
        command, size = struct.unpack_from('<II', data, at)
        if command == 0x32:  # LC_BUILD_VERSION: команда, размер, платформа, minos (xxxx.yy.zz)
            minos = struct.unpack_from('<I', data, at + 12)[0]
            return f'{minos >> 16}.{minos >> 8 & 255}' + (f'.{minos & 255}' if minos & 255 else '')
        at += size
    return None


# ---------- сеть (без api.github.com: у него 60 запросов в час на адрес) ----------

def request(url, method='GET'):
    return urllib.request.Request(url, method=method, headers={'User-Agent': USER_AGENT})


def http_get(url, timeout=60):
    with urllib.request.urlopen(request(url), timeout=timeout) as r:
        return r.read()


def download(url, dest, timeout=120):
    with urllib.request.urlopen(request(url), timeout=timeout) as r, open(dest, 'wb') as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    return dest


def age_days(url):
    """Сколько дней файлу — по Last-Modified; None, если его нет."""
    try:
        with urllib.request.urlopen(request(url, 'HEAD'), timeout=60) as r:
            modified = r.headers.get('Last-Modified')
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    return (time.time() - email.utils.parsedate_to_datetime(modified).timestamp()) / 86400 if modified else None


def redirect_of(url):
    """Куда ведёт адрес, если он переехал, иначе None."""
    class Stay(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        urllib.request.build_opener(Stay).open(request(url, 'HEAD'), timeout=60).close()
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            return e.headers['Location']
        raise
    return None


# ---------- GitHub Actions; локально — stdout и stderr ----------

def gh_output(**values):
    lines = ''.join(f'{k}={"" if v is None else v}\n' for k, v in values.items())
    if lines.count('\n') != len(values):
        raise ValueError(f'a step output must be one line: {values}')
    path = os.environ.get('GITHUB_OUTPUT')
    if not path:
        sys.stdout.write(lines)
        return
    with open(path, 'a', encoding='utf-8') as f:
        f.write(lines)


def gh_summary(markdown):
    path = os.environ.get('GITHUB_STEP_SUMMARY')
    if not path:
        sys.stderr.write(markdown.rstrip('\n') + '\n')
        return
    with open(path, 'a', encoding='utf-8') as f:
        f.write(markdown.rstrip('\n') + '\n')


def gh_warning(message):
    sys.stderr.write(f'::warning::{message}\n')
