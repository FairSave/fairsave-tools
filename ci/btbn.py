"""BtbN/FFmpeg-Builds: выбор month-end сборки для Windows (research windows-lgpl, всё вживую).

Почему month-end: util/prunetags.sh держит KEEP_LATEST=14 дневных тегов и
KEEP_MONTHLY=24 последних тега каждого месяца. Дневной URL умирает через 14 дней
(autobuild-2026-10-06 отдал 404 через две недели), месячный живёт ~24 месяца
(autobuild-2024-11-30 отвечал 206). Поэтому прибиваем ТОЛЬКО последний тег
ЗАКОНЧИВШЕГОСЯ месяца: последний тег текущего месяца ещё станет дневным и умрёт.

Подписи у BtbN нет (ни .asc, ни attestation): доверие — наш sha256 в нашем
подписанном манифесте, плюс канарейка на настоящем Windows (сентябрьская
month-end для ARM64 падает при старте с кодом 5 — upstream #675).

Только стандартная библиотека; сетевые функции отделены от чистых (тесты — на
настоящих снятых данных в ci/tests/fixtures).
"""
import re
import subprocess

TAG_RE = re.compile(r'^autobuild-(\d{4})-(\d{2})-(\d{2})-(\d{2})-(\d{2})$')


def parse_ls_remote(text):
    """Имена тегов из `git ls-remote --tags` (без ^{})."""
    tags = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].startswith('refs/tags/') and not parts[1].endswith('^{}'):
            tags.append(parts[1][len('refs/tags/'):])
    return tags


def tag_date(tag):
    """'autobuild-2026-09-30-13-08' -> '20260930' (дата сборки = --extra-version BtbN)."""
    m = TAG_RE.match(tag)
    if not m:
        raise ValueError(f'not an autobuild tag: {tag!r}')
    return ''.join(m.groups()[:3])


def month_end_tags(tags, today):
    """Последний тег каждого ЗАКОНЧИВШЕГОСЯ месяца, новые первыми. today = 'YYYY-MM-DD'."""
    this_month = today[:7]
    last = {}
    for t in tags:
        m = TAG_RE.match(t)
        if not m:
            continue
        month = f'{m.group(1)}-{m.group(2)}'
        if month >= this_month:
            continue
        if month not in last or t > last[month]:
            last[month] = t
    return [last[k] for k in sorted(last, reverse=True)]


def candidates(month_ends, current_tag, known_bad, months_back):
    """Кандидаты новее текущего прибитого тега, без известных плохих, не больше months_back."""
    out = []
    for t in month_ends[:months_back]:
        if current_tag and t <= current_tag:
            break
        if t in known_bad:
            continue
        out.append(t)
    return out


ASSET_RE_T = r'^ffmpeg-n(?P<ffver>{line}(?:\.\d+)*)(?:-(?P<n>\d+)-g(?P<hash>[0-9a-f]+))?-{arch}-{variant}-{line}\.zip$'


def find_asset(checksums_text, line, btbn_arch, variant):
    """Ассет ветки (n9.0…) под архитектуру из checksums.sha256 релиза: (имя, sha256, разбор)."""
    rx = re.compile(ASSET_RE_T.format(line=re.escape(line), arch=re.escape(btbn_arch), variant=re.escape(variant)))
    hits = []
    for raw in checksums_text.splitlines():
        parts = raw.split()
        if len(parts) != 2 or not re.fullmatch(r'[0-9a-f]{64}', parts[0]):
            continue
        name = parts[1].lstrip('*')
        m = rx.match(name)
        if m:
            hits.append((name, parts[0], m.groupdict()))
    if len(hits) != 1:
        raise LookupError(f'expected exactly one {btbn_arch}-{variant}-{line} asset, found {[h[0] for h in hits]}')
    name, sha, g = hits[0]
    describe = name[len('ffmpeg-'):].split(f'-{btbn_arch}-')[0]
    return {'asset': name, 'sha256': sha, 'describe': describe, 'ffver': g['ffver'], 'hash': g['hash']}


def version_for(ffver, tag):
    """Имя каталога версии в хранилище приложения: '9.0.2-btbn20260930'."""
    return f'{ffver}-btbn{tag_date(tag)}'


def source_for(asset_info):
    """Исходник FFmpeg ровно той ревизии, из которой собрано (LGPL: «соответствующий»)."""
    if asset_info.get('hash'):
        return f'https://github.com/FFmpeg/FFmpeg/commit/{asset_info["hash"]}'
    return f'https://github.com/FFmpeg/FFmpeg/tree/n{asset_info["ffver"]}'


def asset_url(repo, tag, asset):
    return f'https://github.com/{repo}/releases/download/{tag}/{asset}'


def tag_from_url(url):
    """Тег прибитой сборки из URL записи манифеста (…/releases/download/<tag>/<asset>)."""
    m = re.search(r'/releases/download/([^/]+)/[^/]+$', url or '')
    return m.group(1) if m and TAG_RE.match(m.group(1)) else None


def ls_remote_tags(repo):
    """Теги репозитория без api.github.com (у API 60 запросов/ч на IP)."""
    out = subprocess.run(['git', 'ls-remote', '--tags', f'https://github.com/{repo}'],
                         capture_output=True, text=True, check=True, timeout=120).stdout
    return parse_ls_remote(out)


def expected_reports(asset_info, tag):
    """Что напечатает `ffmpeg -version`: «n9.0.2-28-g669f5ab083-20261019» (describe из имени
    ассета + дата сборки, её BtbN вшивает --extra-version). Канарейка сверяет с настоящим
    выводом; расхождение даты (сборка через полночь) видно сразу."""
    return f'{asset_info["describe"]}-{tag_date(tag)}'
