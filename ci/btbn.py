"""Сборки FFmpeg для Windows из релизов BtbN: какой тег брать и что в нём лежит.

Ежедневные сборки живут 14 дней, последняя сборка месяца — около двух лет, поэтому прибиваем
только последний тег закончившегося месяца: последний тег текущего ещё окажется ежедневным.
Подписей у BtbN нет; их место занимают наша сумма в подписанном манифесте, возраст сборки
(ci/pins.json, min_age_days) и канарейка на настоящей Windows.
"""
import re
import subprocess

TAG_RE = re.compile(r'^autobuild-(\d{4})-(\d{2})-(\d{2})-(\d{2})-(\d{2})$')


def parse_ls_remote(text):
    """Имена тегов из `git ls-remote --tags`."""
    refs = [line.split()[-1] for line in text.splitlines() if line.strip()]
    return [r[len('refs/tags/'):] for r in refs if r.startswith('refs/tags/') and not r.endswith('^{}')]


def ls_remote_tags(repo):
    out = subprocess.run(['git', 'ls-remote', '--tags', f'https://github.com/{repo}'],
                         capture_output=True, text=True, check=True, timeout=120).stdout
    return parse_ls_remote(out)


def month_end_tags(tags, today):
    """Последний тег каждого закончившегося месяца, новые первыми. today — 'YYYY-MM-DD'."""
    last = {}
    for t in tags:
        m = TAG_RE.match(t)
        month = m and f'{m.group(1)}-{m.group(2)}'
        if month and month < today[:7]:
            last[month] = max(t, last.get(month, ''))
    return [last[k] for k in sorted(last, reverse=True)]


def tag_date(tag):
    """'autobuild-2026-09-30-13-08' -> '20260930': дата, которую BtbN вшивает в версию."""
    return ''.join(TAG_RE.match(tag).groups()[:3])


def asset_url(repo, tag, asset):
    return f'https://github.com/{repo}/releases/download/{tag}/{asset}'


def tag_from_url(url):
    m = re.search(r'/releases/download/([^/]+)/[^/]+$', url)
    return m.group(1) if m and TAG_RE.match(m.group(1)) else None


def find_asset(checksums, line, arch, variant):
    """Архив линии и архитектуры из checksums.sha256 релиза."""
    rx = re.compile(rf'^ffmpeg-(?P<describe>n(?P<ffver>{re.escape(line)}(?:\.\d+)*)(?:-\d+-g(?P<hash>[0-9a-f]+))?)'
                    rf'-{re.escape(arch)}-{re.escape(variant)}-{re.escape(line)}\.zip$')
    hits = []
    for raw in checksums.splitlines():
        m = re.fullmatch(r'([0-9a-f]{64})\s+\*?(\S+)', raw.strip())
        name = m and rx.match(m.group(2))
        if name:
            hits.append({'asset': m.group(2), 'sha256': m.group(1), **name.groupdict()})
    if len(hits) != 1:
        raise LookupError(f'expected exactly one {arch}-{variant}-{line} asset, found {[h["asset"] for h in hits]}')
    return hits[0]


def platforms_with(checksums, w):
    """Для каких платформ политики (ci/pins.json, windows) в релизе есть сборка линии: в прежних тегах её нет."""
    found = []
    for platform, arch in w['btbn_arch'].items():
        try:
            find_asset(checksums, w['line'], arch, w['variant'])
        except LookupError:
            continue
        found.append(platform)
    return found


def version_for(asset, tag):
    """Каталог версии у приложения: '9.0.2-btbn20260930'."""
    return f'{asset["ffver"]}-btbn{tag_date(tag)}'


def reports_for(asset, tag):
    """Что напечатает `ffmpeg -version`: 'n9.0.2-28-g669f5ab083-20261019'."""
    return f'{asset["describe"]}-{tag_date(tag)}'


def source_for(asset):
    """Исходник FFmpeg ровно той ревизии, из которой собрано."""
    if asset['hash']:
        return f'https://github.com/FFmpeg/FFmpeg/commit/{asset["hash"]}'
    return f'https://github.com/FFmpeg/FFmpeg/tree/n{asset["ffver"]}'
