#!/usr/bin/env python3
"""Следующий манифест = опубликованный + записи этого прогона. Формат fairsave-tools/1.

Использование:
  make_manifest.py --current current.json --entries DIR --serial N \\
                   --url-prefix https://github.com/FairSave/fairsave-tools/releases/download/tools-N/ \\
                   [--pins ci/pins.json] [--out tools-manifest.json] [--now UNIX] [--allow-uncanaried]
                   [--require-all-targets]
  DIR/**/*.entry.json — по одной на сборку/прибитие (scripts/package.py, ci/pin_deno.py,
  ci/pin_windows.py). Рядом пишется <out>.assets.json — что обязано лечь в релиз.

Правила (select() приложения берёт ПЕРВУЮ запись, подходящую по имени/платформе/min_app/min_os):
  * serial = опубликованный + 1 — ровно тот, под который собран прогон (plan.py); иначе
    между планом и публикацией вышел другой манифест, и этот надо пересобрать;
  * каждая новая запись прошла канарейку на своей платформе (canary.ok), иначе отказ:
    x86_64 без запуска (кросс-сборка без Rosetta) и Windows без раннера не подписываются;
  * новые записи идут первыми; старая запись того же имени/платформы остаётся, только
    если у неё НИЖЕ min_app или min_os (старое приложение или старая ОС получат то,
    что у них запустится), и не больше keep_old таких;
  * записи компонентов/платформ, которые этот прогон не трогал, переносятся как есть
    (их URL указывают в прежние релизы — неизменяемые, поэтому живые);
  * archive.file (наш ассет) -> URL в этом релизе; source_file -> source в этом релизе
    (LGPL 2.1 §4: исходник «из того же места», что и бинарник);
  * --require-all-targets (CI): у каждой цели политики (pins: macos/windows — ffmpeg,
    deno — deno) в манифесте есть запись, иначе отказ до запроса одобрения: первый запуск
    приложения ждёт и ffmpeg, и deno (вживую 09.12 первый выпуск собирался без deno);
  * выход changed = true, только если состав отличается от опубликованного или пора
    переподписать (--heartbeat): иначе подписывать нечего (ревью r2 — кандидат BtbN,
    отвергнутый канарейкой, давал каждый день запрос одобрения на тот же состав).
"""
import argparse
import glob
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fslib  # noqa: E402

ORDER_NAME = {'ffmpeg': 0, 'deno': 1}
HELPER_FIELDS = ('canary', 'upstream')
MAX_MANIFEST = 256 * 1024  # manifest::MAX_MANIFEST приложения


def load_entries(entries_dir):
    paths = sorted(glob.glob(os.path.join(entries_dir, '**', '*.entry.json'), recursive=True))
    return [(p, fslib.load_json(p)) for p in paths]


def finalize(e, prefix, rehost_ok):
    """Запись сборщика -> запись манифеста: URL нашего релиза, source, без служебных полей."""
    e = json.loads(json.dumps(e))
    f = e['archive'].pop('file', None)
    if f:
        if not rehost_ok(e):
            raise SystemExit(f'{e["name"]} {e["platform"]}: archive.file set, but this component is not re-hosted')
        e['archive']['urls'] = e['archive'].get('urls', []) + [prefix + f]
    if not e['archive'].get('urls'):
        raise SystemExit(f'{e["name"]} {e["version"]} {e["platform"]}: no URL at all')
    sf = e.pop('source_file', None)
    if sf:
        e['source'] = prefix + sf
    for k in HELPER_FIELDS:
        e.pop(k, None)
    # порядок полей как в записи приложения (manifest::Entry) — манифест читает и человек
    keys = ['name', 'version', 'reports', 'platform', 'min_app', 'min_os', 'archive', 'unpacked_size', 'files',
            'file_sha256', 'license', 'source', 'macos_team_id']
    out = {k: e[k] for k in keys if k in e and e[k] is not None}
    extra = sorted(set(e) - set(keys))
    if extra:
        raise SystemExit(f'{e["name"]} {e["platform"]}: unknown fields {extra}')
    out['archive'] = {k: e['archive'][k] for k in ('urls', 'size', 'sha256')}
    return out


def build(cur, entries, serial, prefix, pins, now, allow_uncanaried=False):
    want = int(cur.get('serial', 0)) + 1
    if serial != want:
        raise SystemExit(f'serial {serial} != published {cur.get("serial", 0)} + 1: another manifest was published '
                         'after this run was planned - re-run the workflow')
    if not prefix.endswith('/') or f'/tools-{serial}/' not in prefix:
        raise SystemExit(f'--url-prefix must end with /tools-{serial}/: {prefix}')
    mirror_deno = bool(pins['deno'].get('mirror'))

    def rehost_ok(e):
        return e['name'] == 'ffmpeg' and e['platform'].startswith('macos') or (e['name'] == 'deno' and mirror_deno)

    new, assets, seen = [], [], set()
    for path, e in entries:
        key = (e['name'], e['platform'])
        if key in seen:
            raise SystemExit(f'two new entries for {key} ({path})')
        seen.add(key)
        canary = e.get('canary') or {}
        if not canary.get('ok') and not allow_uncanaried:
            raise SystemExit(f'{path}: {e["name"]} {e["version"]} {e["platform"]} did not pass a canary on its own '
                             f'platform ({canary}) - refusing to put it into a manifest')
        if e['archive'].get('file') and not rehost_ok(e):
            # deno без зеркала: архив не уходит в релиз, остаётся только upstream URL
            e = json.loads(json.dumps(e))
            e['archive'].pop('file')
        if e['archive'].get('file'):
            assets.append({'file': e['archive']['file'], 'size': e['archive']['size'], 'sha256': e['archive']['sha256']})
        if e.get('source_file'):
            assets.append({'file': e['source_file'], 'kind': 'source'})
        new.append(finalize(e, prefix, rehost_ok))
    new.sort(key=lambda e: (ORDER_NAME.get(e['name'], 9), fslib.PLATFORMS.index(e['platform'])))

    rebuilt = {(e['name'], e['platform']) for e in new}
    components = list(new)
    carried = 0
    old_keys = []
    for c in cur.get('components', []):
        k = (c['name'], c['platform'])
        if k not in old_keys:
            old_keys.append(k)
    for k in old_keys:
        olds = [c for c in cur['components'] if (c['name'], c['platform']) == k]
        if k not in rebuilt:
            components += olds
            carried += len(olds)
            continue
        n = next(e for e in new if (e['name'], e['platform']) == k)
        kept = [c for c in olds if c['version'] != n['version']
                and (fslib.vtuple(c['min_app']) < fslib.vtuple(n['min_app'])
                     or fslib.vtuple(c.get('min_os') or '0') < fslib.vtuple(n.get('min_os') or '0'))]
        components += kept[:pins['keep_old']]
        carried += len(kept[:pins['keep_old']])
    m = {'format': fslib.FORMAT, 'serial': serial, 'issued': int(now),
         'expires': int(now) + int(pins['valid_days']) * 86400, 'components': components}
    return m, assets, {'new': len(new), 'carried': carried}


def missing_targets(m, pins):
    """[(имя, платформа)] целей политики, для которых в манифесте нет ни одной записи."""
    want = [('ffmpeg', t['platform']) for t in pins['macos']['targets'] + pins['windows']['targets']]
    want += [('deno', t['platform']) for t in pins['deno']['targets']]
    have = {(c['name'], c['platform']) for c in m['components']}
    return [k for k in want if k not in have]


def content_changed(cur, m):
    """Состав отличается от опубликованного (serial, issued, expires — не в счёт; порядок
    внутри одного имени/платформы build() сохраняет, а между ними select() безразличен)."""
    def norm(components):
        return sorted(json.dumps(c, sort_keys=True) for c in components)
    return norm(m['components']) != norm(cur.get('components', []))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--current', required=True)
    ap.add_argument('--entries', required=True)
    ap.add_argument('--serial', required=True, type=int)
    ap.add_argument('--url-prefix', required=True)
    ap.add_argument('--pins', default=os.path.join(HERE, 'pins.json'))
    ap.add_argument('--out', default='tools-manifest.json')
    ap.add_argument('--now', type=int, default=int(time.time()))
    ap.add_argument('--allow-uncanaried', action='store_true',
                    help='local dev publisher only: accept entries whose canary did not run')
    ap.add_argument('--heartbeat', action='store_true',
                    help='re-sign the same content (plan: the manifest expires soon, or a manual heartbeat)')
    ap.add_argument('--require-all-targets', action='store_true',
                    help='CI: refuse a manifest that leaves a policy target without ffmpeg or deno')
    a = ap.parse_args(argv)
    if a.allow_uncanaried and os.environ.get('GITHUB_ACTIONS'):
        raise SystemExit('--allow-uncanaried is for the local dev publisher only')
    try:
        cur = fslib.load_json(a.current)
    except (FileNotFoundError, json.JSONDecodeError):
        cur = {'serial': 0, 'components': []}
    pins = fslib.load_json(a.pins)
    m, assets, stats = build(cur, load_entries(a.entries), a.serial, a.url_prefix, pins, a.now, a.allow_uncanaried)
    gaps = missing_targets(m, pins) if a.require_all_targets else []
    if gaps:
        raise SystemExit('refusing a manifest without ' + ', '.join(f'{n} for {p}' for n, p in gaps)
                         + ': the app waits for both ffmpeg and deno on first run (see the plan and pin-* jobs)')
    text = json.dumps(m, indent=1) + '\n'
    if len(text.encode()) > MAX_MANIFEST:
        raise SystemExit(f'manifest is {len(text.encode())} bytes: every app refuses above {MAX_MANIFEST}')
    with open(a.out, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    fslib.dump_json({'serial': m['serial'], 'assets': assets}, a.out + '.assets.json')
    changed = content_changed(cur, m) or a.heartbeat
    fslib.gh_output(changed='true' if changed else 'false')
    print(f'serial {m["serial"]}: {stats["new"]} new, {stats["carried"]} carried, {len(text)} bytes -> {a.out}'
          + ('' if changed else ' - the same content as published and no heartbeat due: nothing to sign'),
          file=sys.stderr)
    return 0


if __name__ == '__main__':
    sys.exit(main())
