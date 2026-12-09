#!/usr/bin/env python3
"""Что должен сделать этот прогон tools-release. Без api.github.com (60 запросов/ч на IP).

Использование:
  plan.py --current current.json [--pins ci/pins.json] [--today YYYY-MM-DD]
          [--force-ffmpeg V] [--force-deno V] [--force-windows TAG] [--heartbeat true|false]
Выходы GitHub Actions ($GITHUB_OUTPUT; локально — stdout):
  serial          = опубликованный + 1 (номер будущего манифеста и тега tools-<serial>)
  label           = fs<serial>  (метка нашей сборки ffmpeg: «ffmpeg version 9.0.2-fs<serial>»)
  ffmpeg          = версия FFmpeg для сборки macOS или пусто
  ffmpeg_sha256   = прибитая сумма исходника, если известна (ci/pins.json)
  deno            = версия deno для прибития или пусто
  macos_matrix / windows_matrix / deno_matrix = JSON-списки для strategy.matrix.include
  publish         = true, если есть что публиковать (новое или пора переподписать)
  heartbeat       = true, если пора переподписать тот же состав (make_manifest --heartbeat)

Откуда факты (всё проверено вживую в исследовании):
  * FFmpeg: самый новый точечный релиз прибитой линии (pins.ffmpeg.line) в листинге
    https://ffmpeg.org/releases/. Новая МАЖОРНАЯ линия — решение человека: другие
    библиотеки, флаги configure, результаты smoke;
  * deno: тег из Location первого 302 https://github.com/denoland/deno/releases/latest,
    той же мажорной версии (yt-dlp прибивает флаги deno) и не моложе pins.deno.min_age_days
    (возраст — Last-Modified ассета на CDN: deno выходит еженедельно, пусть свежий
    релиз сначала поживёт у других). Если deno нет в выпуске хотя бы для одной цели
    (первый выпуск, новая цель), а latest ещё свежий, — предыдущий выпуск той же мажорной,
    который уже отлежался (теги — `git ls-remote --tags`): ждать с пустым местом нельзя;
  * Windows: теги BtbN из `git ls-remote --tags` -> последний тег каждого
    законченного месяца -> кандидаты новее прибитого, без известных плохих
    (pins.windows.known_bad); какой из них годится, решает канарейка на раннере.
Переподпись (heartbeat): срок манифеста кончается раньше чем через
pins.resign_days_left дней — тот же состав, serial+1, новый срок.
"""
import argparse
import email.utils
import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import btbn  # noqa: E402
import fslib  # noqa: E402

EMPTY = {'format': fslib.FORMAT, 'serial': 0, 'issued': 0, 'expires': 0, 'components': []}


def newest_ffmpeg(html, line):
    """Самый новый релиз линии из листинга ffmpeg.org/releases (href="ffmpeg-9.0.2.tar.xz")."""
    vs = set(re.findall(r'href="ffmpeg-(\d+\.\d+(?:\.\d+)*)\.tar\.xz"', html))
    ours = [v for v in vs if v == line or v.startswith(line + '.')]
    return max(ours, key=fslib.vtuple) if ours else None


DENO_TAG = re.compile(r'^v(\d+)\.\d+\.\d+$')


def deno_versions(tags, major):
    """Стабильные версии deno одной мажорной из тегов (std/…, rc и прочее — мимо), новые первыми."""
    vs = [t[1:] for t in tags if (m := DENO_TAG.match(t)) and int(m.group(1)) == major]
    return sorted(vs, key=fslib.vtuple, reverse=True)


def deno_asset(tag):
    return f'https://github.com/denoland/deno/releases/download/{tag}/deno-aarch64-apple-darwin.zip'


def ffmpeg_of(version):
    """'9.0.2-fs12' -> '9.0.2'; '9.0.2-btbn20260930' -> '9.0.2'."""
    return version.split('-')[0]


def current_entries(cur, name, prefix=''):
    return [c for c in cur.get('components', []) if c.get('name') == name and c.get('platform', '').startswith(prefix)]


def decide(cur, pins, today, now, upstream, force=None, heartbeat=False):
    """Чистое решение по фактам upstream: {'ffmpeg', 'deno', 'deno_age_days', 'btbn_tags'}."""
    force = force or {}
    serial = int(cur.get('serial', 0)) + 1
    out = {'serial': serial, 'label': f'fs{serial}', 'reasons': []}

    # ---- FFmpeg (наша сборка macOS)
    ff_new = force.get('ffmpeg') or upstream.get('ffmpeg')
    targets = pins['macos']['targets']
    have = {c['platform']: ffmpeg_of(c['version']) for c in current_entries(cur, 'ffmpeg', 'macos-')}
    build = ''
    if ff_new:
        if force.get('ffmpeg'):
            build, why = ff_new, f'forced FFmpeg {ff_new}'
        elif any(t['platform'] not in have for t in targets):
            build, why = ff_new, f'FFmpeg {ff_new}: a macOS platform has no entry yet'
        elif any(fslib.vtuple(ff_new) > fslib.vtuple(v) for v in have.values()):
            build, why = ff_new, f'FFmpeg {ff_new} is newer than {sorted(set(have.values()))}'
        else:
            why = None
        if build:
            out['reasons'].append(why)
    out['ffmpeg'] = build
    out['ffmpeg_sha256'] = pins['ffmpeg'].get('known_sha256', {}).get(build, '') if build else ''
    out['macos_matrix'] = [dict(t) for t in targets] if build else []

    # ---- deno (официальные сборки, наша сумма)
    dn = force.get('deno') or upstream.get('deno')
    deno = ''
    if dn:
        dn = dn.lstrip('v')
        major_ok = fslib.vtuple(dn)[0] == pins['deno']['major'] and fslib.version_le(pins['deno']['min'], dn)
        have_dn = {c['platform']: c['version'] for c in current_entries(cur, 'deno')}
        age = upstream.get('deno_age_days')
        old_enough = force.get('deno') or (age is not None and age >= pins['deno']['min_age_days'])
        # Полнота — по целям политики, а не по всем платформам, которые код умеет:
        # иначе урезанная политика (без Intel-Mac и Windows ARM) каждый день видела бы
        # «deno отсутствует» и просила одобрить выпуск без изменений.
        missing = [t['platform'] for t in pins['deno']['targets'] if t['platform'] not in have_dn]
        newer = any(fslib.vtuple(dn) > fslib.vtuple(v) for v in have_dn.values())
        if not major_ok:
            out['reasons'].append(f'deno {dn} ignored: outside major {pins["deno"]["major"]} / min {pins["deno"]["min"]}')
        elif force.get('deno') or ((missing or newer) and old_enough):
            deno = dn
            out['reasons'].append(f'deno {dn}' + (' (forced)' if force.get('deno') else
                                                  f': missing on {missing}' if missing else f' is newer than {sorted(set(have_dn.values()))}'))
        elif missing and (prev := deno_fallback(upstream, pins, have_dn)):
            # Вживую 09.12: deno 2.9.9 вышел за 15 часов до первого прогона — план ждал, и
            # первый выпуск собирался без deno вовсе (а первый запуск приложения ждёт его).
            deno = prev[0]
            out['reasons'].append(f'deno {dn} waits ({days(age)} of {pins["deno"]["min_age_days"]} days old), but '
                                  f'missing on {missing}: previous {prev[0]} ({days(prev[1])} days old)')
        elif missing or newer:
            out['reasons'].append(f'deno {dn} waits: {days(age)} of {pins["deno"]["min_age_days"]} days old')
    out['deno'] = deno
    out['deno_matrix'] = [dict(t) for t in pins['deno']['targets']] if deno else []

    # ---- Windows: BtbN month-end
    w = pins['windows']
    month_ends = btbn.month_end_tags(upstream.get('btbn_tags', []), today)
    win = []
    for t in w['targets']:
        plat = t['platform']
        cur_e = next((c for c in current_entries(cur, 'ffmpeg', plat) if c['platform'] == plat), None)
        cur_tag = btbn.tag_from_url(cur_e['archive']['urls'][0]) if cur_e else None
        if force.get('windows'):
            cands = [force['windows']]
        else:
            cands = btbn.candidates(month_ends, cur_tag, w.get('known_bad', {}).get(plat, []), w['months_back'])
        if cands:
            win.append(dict(t, candidates=' '.join(cands), required='false' if cur_e else 'true'))
            out['reasons'].append(f'{plat}: BtbN candidates {cands} (pinned now: {cur_tag})')
    out['windows_matrix'] = win

    # ---- переподпись
    days_left = (int(cur.get('expires', 0)) - now) / 86400
    beat = heartbeat or (cur.get('serial', 0) > 0 and days_left < pins['resign_days_left'])
    if beat:
        out['reasons'].append(f'heartbeat: the manifest expires in {days_left:.0f} days')
    out['publish'] = bool(build or deno or win or beat)
    out['heartbeat'] = bool(beat)
    out['current'] = {'serial': cur.get('serial', 0), 'expires_in_days': round(days_left, 1)}
    return out


def summary(d, up, today):
    """Сводка плана для страницы прогона (markdown)."""
    cur = d['current']
    # Без опубликованного манифеста срока нет: expires = 0 давал «expires in -20796.8 days»
    # (вживую, первый выпуск 09.12).
    state = (f'published {cur["serial"]}, expires in {cur["expires_in_days"]} days' if cur['serial']
             else 'nothing published yet')
    lines = [f'### tools-release plan: serial {d["serial"]} ({state})',
             f'- upstream: FFmpeg {up.get("ffmpeg")}, deno {up.get("deno")} '
             f'({days(up.get("deno_age_days"))} days old), BtbN month-ends {btbn.month_end_tags(up["btbn_tags"], today)[:3]}']
    lines += [f'- {r}' for r in d['reasons']] or ['- nothing to do']
    lines.append(f'- publish: **{d["publish"]}**')
    return '\n'.join(lines)


def days(age):
    return 'unknown' if age is None else f'{age:.1f}'


def deno_fallback(upstream, pins, have_dn):
    """(версия, возраст) самого нового предыдущего выпуска, который уже отлежался, — или None.
    Не ниже pins.deno.min и не ниже уже опубликованного где-либо (откат deno — только руками)."""
    d = pins['deno']
    for v, age in upstream.get('deno_prev', []):
        if fslib.vtuple(v)[0] != d['major'] or not fslib.version_le(d['min'], v):
            continue
        if any(fslib.vtuple(v) < fslib.vtuple(h) for h in have_dn.values()):
            return None
        if age is not None and age >= d['min_age_days']:
            return v, age
    return None


# ---------- сеть ----------

def fetch_upstream(pins, want_deno_age=True):
    up = {}
    html = fslib.http_get('https://ffmpeg.org/releases/').decode('utf-8', 'replace')
    up['ffmpeg'] = newest_ffmpeg(html, pins['ffmpeg']['line'])
    tag = fslib.tag_from_location(fslib.first_redirect('https://github.com/denoland/deno/releases/latest'))
    up['deno'] = tag.lstrip('v')
    if want_deno_age:
        up['deno_age_days'] = asset_age_days(deno_asset(tag))
        if (up['deno_age_days'] or 0) < pins['deno']['min_age_days']:
            # Запасные для deno_fallback: предыдущие выпуски, пока не встретится отлежавшийся (≤ 3).
            up['deno_prev'] = []
            for v in deno_versions(btbn.ls_remote_tags('denoland/deno'), pins['deno']['major']):
                if fslib.vtuple(v) >= fslib.vtuple(up['deno']):
                    continue
                age = asset_age_days(deno_asset('v' + v))
                up['deno_prev'].append((v, age))
                if (age is not None and age >= pins['deno']['min_age_days']) or len(up['deno_prev']) == 3:
                    break
    up['btbn_tags'] = btbn.ls_remote_tags(pins['windows']['repo'])
    return up


def asset_age_days(url):
    """Возраст ассета по Last-Modified CDN (вживую: deno 2.9.7 — «Wed, 16 Sep 2026 18:41:11 GMT»)."""
    req = urllib.request.Request(url, method='HEAD', headers={'User-Agent': fslib.USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r:
        lm = r.headers.get('Last-Modified')
    if not lm:
        return None
    return (time.time() - email.utils.parsedate_to_datetime(lm).timestamp()) / 86400


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--current', required=True)
    ap.add_argument('--pins', default=os.path.join(HERE, 'pins.json'))
    ap.add_argument('--today', default=time.strftime('%Y-%m-%d', time.gmtime()))
    ap.add_argument('--force-ffmpeg', default='')
    ap.add_argument('--force-deno', default='')
    ap.add_argument('--force-windows', default='')
    ap.add_argument('--heartbeat', default='false')
    a = ap.parse_args(argv)
    pins = fslib.load_json(a.pins)
    try:
        cur = fslib.load_json(a.current)
    except (FileNotFoundError, json.JSONDecodeError):
        cur = dict(EMPTY)
    force = {'ffmpeg': a.force_ffmpeg.strip(), 'deno': a.force_deno.strip(), 'windows': a.force_windows.strip()}
    if force['windows'] and not btbn.TAG_RE.match(force['windows']):
        raise SystemExit(f'--force-windows wants an autobuild-YYYY-MM-DD-HH-MM tag, got {force["windows"]!r}')
    if force['ffmpeg'] and not re.fullmatch(r'\d+\.\d+(?:\.\d+)*', force['ffmpeg']):
        raise SystemExit(f'--force-ffmpeg wants a version like 9.0.2, got {force["ffmpeg"]!r}')
    if force['deno'] and not re.fullmatch(r'v?\d+\.\d+\.\d+', force['deno']):
        raise SystemExit(f'--force-deno wants a version like 2.9.7, got {force["deno"]!r}')
    up = fetch_upstream(pins)
    d = decide(cur, pins, a.today, time.time(), up, force, a.heartbeat == 'true')
    fslib.gh_output(serial=d['serial'], label=d['label'], ffmpeg=d['ffmpeg'], ffmpeg_sha256=d['ffmpeg_sha256'],
                    deno=d['deno'], macos_matrix=json.dumps(d['macos_matrix']),
                    windows_matrix=json.dumps(d['windows_matrix']), deno_matrix=json.dumps(d['deno_matrix']),
                    publish='true' if d['publish'] else 'false', heartbeat='true' if d['heartbeat'] else 'false')
    fslib.gh_summary(summary(d, up, a.today))
    return 0


if __name__ == '__main__':
    sys.exit(main())
