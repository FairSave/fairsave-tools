#!/usr/bin/env python3
"""Что должен сделать этот прогон: чего нет, что устарело, что пора переподписать.

  plan.py --current <опубликованный манифест> [--force-ffmpeg V] [--force-deno V]
          [--force-windows TAG] [--heartbeat true|false]

Выходы шага: serial (опубликованный + 1), label (fs<serial>), ffmpeg и ffmpeg_sha256, deno,
macos_matrix / windows_matrix / deno_matrix, publish, heartbeat, attention — что само не поправится:
выпуск из-за этого не ждёт, но прогон краснеет, и GitHub пишет владельцу.

Для каждой платформы сравнивается запись, которую берёт свежее приложение, с самой новой
годной версией: не из known_bad и прожившей min_age_days. Срок манифеста подходит к концу —
heartbeat: тот же состав, новый срок.
"""
import argparse
import datetime
import json
import re
import sys
import time

import btbn
import fslib
import policy


def current_entry(cur, name, platform):
    """select() приложения берёт первую подходящую запись; дальше — запасные для старых систем."""
    return next((c for c in cur['components'] if (c['name'], c['platform']) == (name, platform)), None)


def ripe(offers, min_age_days, known_bad):
    """Годные из [(версия, возраст)], порядок тот же."""
    return [v for v, age in offers if v not in known_bad and age is not None and age >= min_age_days]


def outdated(cur, name, targets, offer, known_bad, version_of=lambda v: v):
    """Цели, которым нужен offer, и почему: записи нет, она известно плохая или старее."""
    legs, why = [], []
    for t in targets:
        e = current_entry(cur, name, t['platform'])
        have = e and version_of(e['version'])
        if have and have not in known_bad and fslib.vtuple(have) >= fslib.vtuple(offer):
            continue
        legs.append(dict(t))
        why.append(f'{t["platform"]} ' + (f'has {have}' + ' (known bad)' * (have in known_bad) if have else 'has nothing'))
    return legs, ', '.join(why)


def forced_legs(cur, name, targets, version, known_bad, version_of=lambda v: v):
    """Принудительно — для всех целей; старее опубликованного вернётся следующим же планом."""
    if version in known_bad:
        raise SystemExit(f'{name} {version} is in known_bad (ci/pins.json)')
    have = [version_of(e['version']) for t in targets if (e := current_entry(cur, name, t['platform']))]
    newer = max(have, key=fslib.vtuple, default=version)
    if fslib.vtuple(newer) > fslib.vtuple(version):
        fslib.gh_warning(f'{name} {version} is older than the published {newer}: list {newer} in known_bad '
                         '(ci/pins.json), or the next run offers it again')
    return [dict(t) for t in targets]


def plan_ffmpeg(cur, pins, offers, forced):
    """Наша сборка для macOS: (версия, матрица, пояснения)."""
    p = pins['ffmpeg']
    built = lambda v: v.split('-')[0]  # '9.0.2-fs12' -> '9.0.2'
    if forced:
        return forced, forced_legs(cur, 'ffmpeg', p['targets'], forced, p['known_bad'], built), [f'FFmpeg {forced}: forced']
    offer = next((v for v in offers if v not in p['known_bad']), None)
    if not offer:
        return '', [], [f'FFmpeg {p["line"]}: no release fits the policy']
    legs, why = outdated(cur, 'ffmpeg', p['targets'], offer, p['known_bad'], built)
    return (offer, legs, [f'FFmpeg {offer}: {why}']) if legs else ('', [], [])


def plan_deno(cur, pins, offers, forced):
    p = pins['deno']
    if forced:
        return forced, forced_legs(cur, 'deno', p['targets'], forced, p['known_bad']), [f'deno {forced}: forced']
    reasons = [f'deno {v} waits: {days(age)} of {p["min_age_days"]} days old'
               for v, age in offers if age is not None and age < p['min_age_days']]
    good = ripe(offers, p['min_age_days'], p['known_bad'])
    if not good:
        return '', [], reasons + ['deno: no release fits the policy']
    legs, why = outdated(cur, 'deno', p['targets'], good[0], p['known_bad'])
    return (good[0], legs, reasons + [f'deno {good[0]}: {why}']) if legs else ('', [], reasons)


def plan_windows(cur, pins, offers, forced):
    """Кандидаты для каждой платформы; какой годится, решает канарейка на раннере."""
    p = pins['windows']
    home = f'https://github.com/{p["repo"]}/releases/download/'
    legs, reasons = [], []
    tags = [tag for tag, *_ in offers]
    if forced and forced not in tags:
        raise SystemExit(f'--force-windows: {forced} is not one of {", ".join(tags)}: BtbN deletes daily builds in two '
                         'weeks; for an older month raise windows.months_back (ci/pins.json)')
    for t in p['targets']:
        e = current_entry(cur, 'ffmpeg', t['platform'])
        bad = p['known_bad'].get(t['platform'], [])
        url = e['archive']['urls'][0] if e else ''
        tag = btbn.tag_from_url(url)
        keep = tag if tag not in bad else None
        moved = keep and not url.startswith(home)
        here = [(x, age) for x, age, platforms in offers if t['platform'] in platforms]
        good = [x for x in ripe(here, p['min_age_days'], bad) if not keep or x > keep or (moved and x == keep)]
        if forced:
            good = [forced]
            if forced in bad:
                raise SystemExit(f'{t["platform"]}: {forced} is in known_bad (ci/pins.json)')
            if tag and forced < tag:
                fslib.gh_warning(f'{t["platform"]}: {forced} is older than the published {tag}: list {tag} in '
                                 'known_bad (ci/pins.json), or the next run offers it again')
        if good:
            legs.append(dict(t, candidates=' '.join(good)))
            reasons.append(f'{t["platform"]}: BtbN {", ".join(good)} (published: {tag or "nothing"}'
                           + ', from another address' * bool(moved) + ')')
    return legs, reasons


def silences(upstream, pins, now):
    """Ответы upstream, за которыми новая версия не видна: без этого прогон был бы зелёным — «нового нет»."""
    w, found = pins['windows'], []
    if not upstream['ffmpeg']:
        found.append(f'ffmpeg.org/releases lists no FFmpeg {pins["ffmpeg"]["line"]}')
    if not upstream['deno'] or [age for _, age in upstream['deno']][:2] == [None, None]:
        found.append('the newest releases of denoland/deno have no archive under the usual name')
    if upstream.get('moved'):
        # Перенаправление живёт, пока старое имя никто не занял: у пользователей пропадут загрузки
        return found + [f'{w["repo"]} has moved to {upstream["moved"]}: update windows.repo in ci/pins.json']
    newest, _, platforms = (upstream['btbn'] or [('', None, [])])[0]
    today = datetime.datetime.fromtimestamp(now, datetime.timezone.utc)
    month = (today.replace(day=1) - datetime.timedelta(days=1)).strftime('%Y-%m')
    if today.day > w['min_age_days'] and not newest.startswith(f'autobuild-{month}-'):
        found.append(f'{w["repo"]} has no build of {month}')
    missing = [t['platform'] for t in w['targets'] if t['platform'] not in platforms]
    if newest and missing:
        found.append(f'{newest} of BtbN has no {w["line"]} build for {", ".join(missing)}')
    return found


def decide(cur, pins, now, upstream, forced=None, heartbeat=False):
    """Решение по фактам upstream: {'ffmpeg': [версии], 'deno': [(версия, возраст)], 'btbn': [(тег, возраст,
    платформы, для которых в нём есть сборка нашей линии)], 'moved': новый адрес BtbN или None}."""
    forced = forced or {}
    serial = cur['serial'] + 1
    ffmpeg, macos, why_ffmpeg = plan_ffmpeg(cur, pins, upstream['ffmpeg'], forced.get('ffmpeg'))
    deno, denos, why_deno = plan_deno(cur, pins, upstream['deno'], forced.get('deno'))
    windows, why_windows = plan_windows(cur, pins, upstream['btbn'], forced.get('windows'))
    planned = {(name, t['platform']) for name, legs in (('ffmpeg', macos + windows), ('deno', denos)) for t in legs}
    kept = policy.without_known_bad(cur['components'], pins)
    dropped = [f'{c["name"]} {c["version"]} for {c["platform"]}' for c in cur['components'] if c not in kept]
    attention = silences(upstream, pins, now)
    attention += [f'{c["name"]} {c["version"]} for {c["platform"]} is known bad and stays published: nothing replaces it'
                  for c in kept if policy.is_known_bad(c, pins) and (c['name'], c['platform']) not in planned]
    days_left = (cur['expires'] - now) / 86400
    beat = heartbeat or days_left < pins['resign_days_left']
    return {
        'serial': serial, 'label': f'fs{serial}', 'days_left': days_left,
        'ffmpeg': ffmpeg, 'ffmpeg_sha256': pins['ffmpeg']['known_sha256'].get(ffmpeg, ''), 'deno': deno,
        'macos_matrix': macos, 'windows_matrix': windows, 'deno_matrix': denos,
        'heartbeat': beat, 'publish': bool(macos or windows or denos or beat or dropped),
        'attention': attention,
        'reasons': why_ffmpeg + why_deno + why_windows + [f'{d}: known bad, dropped' for d in dropped]
        + ['re-signing the same content'] * beat,
    }


def days(age):
    return 'unknown' if age is None else f'{age:.1f}'


def summary(d, upstream):
    offers = ', '.join(f'{v} ({days(age)} days old)' for v, age, *_ in upstream['deno'] + upstream['btbn'])
    lines = [f'### Plan: serial {d["serial"]}, the published one expires in {d["days_left"]:.0f} days',
             f'- upstream: FFmpeg {", ".join(upstream["ffmpeg"][:1])}; {offers}']
    lines += [f'- {r}' for r in d['reasons']] or ['- nothing to do']
    lines += [f'- **attention:** {a}' for a in d['attention']]
    return '\n'.join(lines + [f'- publish: **{d["publish"]}**'])


# ---------- сеть ----------

def ffmpeg_versions(html, line):
    """Релизы линии из листинга ffmpeg.org/releases, новые первыми."""
    found = set(re.findall(r'href="ffmpeg-(\d+\.\d+(?:\.\d+)*)\.tar\.xz"', html))
    return sorted((v for v in found if policy.in_line(v, line)), key=fslib.vtuple, reverse=True)


def deno_versions(tags, major, least):
    """Стабильные версии мажорной, не ниже least, новые первыми."""
    found = [t[1:] for t in tags if re.fullmatch(rf'v{major}\.\d+\.\d+', t)]
    return sorted((v for v in found if fslib.version_le(least, v)), key=fslib.vtuple, reverse=True)


def offers_until_ripe(names, url_of, min_age_days, known_bad, limit):
    """[(имя, возраст)] с самого нового до первого годного: возраст каждого — отдельный запрос."""
    offers = []
    for name in names[:limit]:
        offers.append((name, fslib.age_days(url_of(name))))
        if ripe(offers, min_age_days, known_bad):
            break
    return offers


def windows_offer(w, tag):
    url = btbn.asset_url(w['repo'], tag, 'checksums.sha256')
    age = fslib.age_days(url)
    return tag, age, btbn.platforms_with(fslib.http_get(url).decode('utf-8', 'replace'), w) if age is not None else []


def fetch_upstream(pins, today):
    repo = pins['windows']['repo']
    moved = fslib.redirect_of(f'https://github.com/{repo}')
    listing = fslib.http_get('https://ffmpeg.org/releases/').decode('utf-8', 'replace')
    d, w = pins['deno'], pins['windows']
    releases = 'https://github.com/denoland/deno/releases/download'
    month_ends = [] if moved else btbn.month_end_tags(btbn.ls_remote_tags(repo), today)[:w['months_back']]
    return {
        'ffmpeg': ffmpeg_versions(listing, pins['ffmpeg']['line']),
        'deno': offers_until_ripe(deno_versions(btbn.ls_remote_tags('denoland/deno'), d['major'], d['min']),
                                  lambda v: f'{releases}/v{v}/deno-aarch64-apple-darwin.zip',
                                  d['min_age_days'], d['known_bad'], limit=8),
        'btbn': [windows_offer(w, t) for t in month_ends],
        'moved': moved,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--current', required=True)
    ap.add_argument('--force-ffmpeg', default='')
    ap.add_argument('--force-deno', default='')
    ap.add_argument('--force-windows', default='')
    ap.add_argument('--heartbeat', default='false')
    a = ap.parse_args(argv)
    forced = {}
    for name, value, shape in (('ffmpeg', a.force_ffmpeg, r'\d+\.\d+(\.\d+)*'), ('deno', a.force_deno, r'\d+\.\d+\.\d+'),
                               ('windows', a.force_windows, btbn.TAG_RE.pattern)):
        if value and not re.fullmatch(shape, value):
            raise SystemExit(f'--force-{name}: {value!r} does not look like {shape}')
        forced[name] = value
    cur, pins, now = fslib.load_json(a.current), policy.load(), time.time()
    upstream = fetch_upstream(pins, time.strftime('%Y-%m-%d', time.gmtime(now)))
    d = decide(cur, pins, now, upstream, forced, a.heartbeat == 'true')
    fslib.gh_output(**{k: v if isinstance(v, (str, int)) and not isinstance(v, bool) else json.dumps(v)
                       for k, v in dict(d, attention='; '.join(d['attention'])).items()
                       if k not in ('reasons', 'days_left')})
    fslib.gh_summary(summary(d, upstream))
    return 0


if __name__ == '__main__':
    sys.exit(main())
