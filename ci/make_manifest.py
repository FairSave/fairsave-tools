#!/usr/bin/env python3
"""Следующий манифест: опубликованный, в котором заменено то, что собрал этот прогон.

  NEEDS='<toJSON(needs)>' make_manifest.py --current FILE --serial N --url-prefix URL --out FILE
                                           [--heartbeat true|false]

Приложение берёт первую запись, подходящую ему по версии и системе, поэтому новые идут первыми, а
прежняя остаётся за ними, только если запустится там, где новая не пойдёт. Выходы шага: changed —
состав другой или пора переподписать, artifacts — номера артефактов с файлами релиза.
"""
import argparse
import json
import os
import sys
import tempfile
import time

import btbn
import fslib
import legs
import pin_deno
import pin_windows
import policy

FIELDS = ('name', 'version', 'reports', 'platform', 'min_app', 'min_os', 'archive', 'unpacked_size', 'files',
          'file_sha256', 'license', 'source', 'macos_team_id')
MAX_MANIFEST = 256 * 1024  # manifest::MAX_MANIFEST приложения


def key(c):
    return c['name'], c['platform']


def release_entry(e, prefix):
    """Запись сборщика -> запись манифеста: файлы этого релиза получают адреса."""
    if e.get('canary') is not True:
        raise SystemExit(f'{e["name"]} {e["version"]} {e["platform"]} did not pass a canary on its own platform')
    a = e['archive']
    urls = a['urls'] + ([prefix + a['file']] if 'file' in a else [])
    e = dict(e, archive={'urls': urls, 'size': a['size'], 'sha256': a['sha256']})
    if 'source_file' in e:
        e['source'] = prefix + e['source_file']
    return {k: e[k] for k in FIELDS if k in e}


def recount(entries, pins):
    """Записи архивов, которые раздаём не мы, — ещё раз: архив качается с того же адреса, запись считается заново.
    Job, который его проверял, запускал чужую программу: верим ему только в том, что она работает."""
    for e in entries:
        with tempfile.TemporaryDirectory(prefix='fs-recount-') as tmp:
            if e['name'] == 'deno':
                _, mine = pin_deno.fetch(e['version'], e['platform'], pins, tmp)
            elif e['platform'] in pins['windows']['btbn_arch']:
                _, mine = pin_windows.fetch(btbn.tag_from_url(e['archive']['urls'][0]), e['platform'], pins, tmp)
            else:
                continue
        if dict(mine, canary=True) != e:
            raise SystemExit(f'{e["name"]} {e["version"]} {e["platform"]}: the job reported {json.dumps(e)}, '
                             f'the archive says {json.dumps(mine)}')


def carried(components, new, keep_old):
    """Что остаётся от опубликованного."""
    def lower(old, field):
        return fslib.vtuple(old.get(field)) < fslib.vtuple(fresh[key(old)].get(field))
    fresh = {key(e): e for e in new}
    kept, spare = [], {}
    for c in components:
        if key(c) in fresh:
            older = c['version'] != fresh[key(c)]['version'] and (lower(c, 'min_app') or lower(c, 'min_os'))
            if not older or spare.get(key(c), 0) == keep_old:
                continue
            spare[key(c)] = spare.get(key(c), 0) + 1
        kept.append(c)
    return kept


def build(cur, entries, serial, prefix, pins, now):
    if serial != cur['serial'] + 1:
        raise SystemExit(f'serial {serial} was planned, but {cur["serial"]} is published now: start a new run')
    new = [release_entry(e, prefix) for e in entries]
    if len({key(e) for e in new}) != len(new):
        raise SystemExit(f'two new entries for one platform: {[key(e) for e in new]}')
    new.sort(key=lambda e: (e['name'] != 'ffmpeg', fslib.PLATFORMS.index(e['platform'])))
    was = policy.without_known_bad(cur['components'], pins, new)
    return {'format': fslib.FORMAT, 'serial': serial, 'issued': now, 'expires': now + pins['valid_days'] * 86400,
            'components': new + carried(was, new, pins['keep_old'])}


def render(m):
    text = json.dumps(m, indent=1) + '\n'
    if len(text) > MAX_MANIFEST:
        raise SystemExit(f'{len(text)} bytes: every app refuses a manifest above {MAX_MANIFEST}')
    return text


def missing_targets(m, pins):
    """Платформы политики без ffmpeg или deno: первый запуск приложения ждёт оба."""
    want = [('ffmpeg', t['platform']) for t in pins['ffmpeg']['targets'] + pins['windows']['targets']]
    want += [('deno', t['platform']) for t in pins['deno']['targets']]
    have = {key(c) for c in m['components']}
    return [k for k in want if k not in have]


def same_content(cur, m):
    def content(components):
        return sorted(json.dumps(c, sort_keys=True) for c in components)
    return content(cur['components']) == content(m['components'])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--current', required=True)
    ap.add_argument('--serial', required=True, type=int)
    ap.add_argument('--url-prefix', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--heartbeat', default='false')
    a = ap.parse_args(argv)
    cur, pins = fslib.load_json(a.current), policy.load()
    entries, artifacts = legs.collect(json.loads(os.environ['NEEDS']))
    recount(entries, pins)
    m = build(cur, entries, a.serial, a.url_prefix, pins, int(time.time()))
    gaps = missing_targets(m, pins)
    if gaps:
        raise SystemExit('nothing to offer: ' + ', '.join(f'{name} for {platform}' for name, platform in gaps))
    fslib.write_text(a.out, render(m))
    changed = a.heartbeat == 'true' or not same_content(cur, m)
    fslib.gh_output(changed=json.dumps(changed), artifacts=','.join(artifacts))
    fslib.gh_summary(f'- serial {a.serial}: {len(entries)} new entries of {len(m["components"])}'
                     + ('' if changed else '; the same content as published, nothing to sign'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
