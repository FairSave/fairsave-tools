#!/usr/bin/env python3
"""Канарейка ffmpeg/ffprobe: запустить бинарники на целевой ОС ДО подписи манифеста.

Зачем: сентябрьская (2026-09-30) month-end сборка BtbN для Windows ARM64 падает
при старте (exit 5, upstream #675), а хранится до ~2028 — слепое «бери последнюю
month-end» отправило бы всем пользователям Windows on ARM неработающий ffmpeg.
Набор кодеков BtbN тоже меняется от месяца к месяцу, поэтому проверяем не только
`-version`, но и наличие нужного (research windows-lgpl).

Проверки (жёсткие — провал = эта сборка не подписывается):
  1. ворота версии: первая строка `ffmpeg -version` начинается с «ffmpeg version <reports>»
     (то же правило, что smoke-тест приложения);
  2. ворота лицензии — у ffmpeg и у ffprobe: в строке configuration нет
     --enable-gpl/--enable-nonfree, а `-L` говорит «GNU Lesser General Public License»
     и не «GNU General Public License»;
  3. функционально: 1 с lavfi-звука -> matroska -> ffprobe читает длительность 1.0;
  4. обязательные энкодеры/декодеры/мюксеры/протоколы присутствуют;
  5. короткие кодирования обязательными энкодерами и мини-smart-cut VP9
     (голова перекодируется, хвост копируется, concat) — если libvpx-vp9 обязателен.
Мягкие (только отчёт): аппаратные энкодеры (h264_videotoolbox на VM раннера,
h264_mf на Windows — оба открытые вопросы исследования).

Использование:
  canary.py --ffmpeg PATH --ffprobe PATH --reports VERSION --profile macos|windows-x86_64|windows-aarch64
            [--work DIR] [--json OUT]
Профили (что обязательно) — в ci/pins.json, ключ canary_profiles.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))

LICENSE_BAD_FLAGS = ('--enable-gpl', '--enable-nonfree')


def license_gate(version_out, license_out, program='ffmpeg'):
    """None — годится; иначе причина отказа. Ровно правила приложения
    (managed.rs: license_gate_configuration + license_gate_text) — CI не должен
    подписать то, что приложение отвергнет на smoke-тесте. Приложение гоняет шлюз и
    по ffprobe: он едет в том же архиве, но собран мог быть иначе (ревью r1)."""
    conf = next((l for l in version_out.splitlines() if l.startswith('configuration:')), '')
    words = conf.split()
    prefix = '' if program == 'ffmpeg' else f'{program} '
    for bad in LICENSE_BAD_FLAGS:
        if bad in words:
            return f'license gate: {prefix}build has {bad}'
    # `ffmpeg -L` переносит строки: «...GNU Lesser General Public\nLicense as published...»
    lic = ' '.join(license_out.split())
    if 'nonfree' in lic or 'not legally redistributable' in lic:
        return f'license gate: {program} -L says nonfree'
    if 'GNU Lesser General Public License' not in lic or 'GNU General Public License' in lic:
        return f'license gate: {program} -L is not LGPL'
    return None


def reports_version(first_line, prog, reports):
    """Ровно managed.rs::reports_version приложения: первое слово после «<prog>» равно
    reports или продолжает его через «-», «+», «_» («9.0.2-fs1» не подходит к «9.0.2-fs10»)."""
    if not first_line.startswith(prog):
        return False
    rest = first_line[len(prog):].split()
    token = rest[0] if rest else ''
    return token == reports or (token.startswith(reports) and token[len(reports):len(reports) + 1] in ('-', '+', '_'))


def version_gate(program, version_out, reports):
    first = version_out.splitlines()[0] if version_out else ''
    if not reports_version(first, f'{program} version ', reports):
        return f'{program} -version: {first!r} does not report {reports!r} (the app\'s smoke test would refuse it)'
    return None


def parse_codec_list(out):
    """Имена из `-encoders`/`-decoders`: строки вида « V....D libvpx-vp9  ...» после « ------»."""
    names = set()
    seen_rule = False
    for line in out.splitlines():
        if line.strip().startswith('------'):
            seen_rule = True
            continue
        if not seen_rule:
            continue
        parts = line.split()
        if len(parts) >= 2 and re.fullmatch(r'[A-Z.]{6}', parts[0]):
            names.add(parts[1])
    return names


FORMAT_ROW = re.compile(r'^ ([D ][E ][d ]) +(\S+)')


def parse_formats(out):
    """Имена из `-muxers`/`-demuxers`: три колонки флагов «DEd» и имя (через запятую):
    «  E  mp4», « DE  matroska,webm», « D d avfoundation». Флаги — по позициям, не по
    словам: у устройств «D d» второе слово — флаг, а не имя."""
    names = set()
    seen_rule = False
    for line in out.splitlines():
        if not seen_rule:
            seen_rule = line.strip().startswith('---')
            continue
        m = FORMAT_ROW.match(line)
        if m and m.group(1).strip():
            names.update(m.group(2).split(','))
    return names


def parse_protocols(out):
    """`-protocols`: «Input:» / «Output:» и имена по одному в строке."""
    names, section = set(), None
    for line in out.splitlines():
        s = line.strip()
        if s in ('Input:', 'Output:'):
            section = s
            continue
        if section and s and ' ' not in s:
            names.add(s)
    return names


def read_text(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


class Runner:
    def __init__(self, timeout=60):
        self.timeout = timeout
        self.log = []

    def run(self, argv, ok_codes=(0,)):
        t = time.time()
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=self.timeout,
                               stdin=subprocess.DEVNULL, errors='replace')
            rc, out, err = p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired:
            rc, out, err = -999, '', f'timeout after {self.timeout} s'
        except OSError as e:
            rc, out, err = -998, '', f'cannot start: {e}'
        dt = time.time() - t
        self.log.append({'argv': [os.path.basename(argv[0])] + argv[1:], 'rc': rc, 'seconds': round(dt, 3),
                         'stderr_tail': err.strip()[-300:]})
        return rc in ok_codes, rc, out, err


def probe_duration(r, ffprobe, path):
    ok, _, out, _ = r.run([ffprobe, '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', path])
    try:
        return float(out.strip()) if ok else None
    except ValueError:
        return None


def probe_codec(r, ffprobe, path):
    ok, _, out, _ = r.run([ffprobe, '-v', 'error', '-show_entries', 'stream=codec_name', '-of', 'csv=p=0', path])
    return out.strip().splitlines()[0] if ok and out.strip() else None


# Короткие тесты кодирования: энкодер -> (аргументы входа, аргументы кодирования, расширение, ожидаемый codec_name)
ENCODE_TESTS = {
    'libvpx-vp9': (['-f', 'lavfi', '-i', 'testsrc2=size=128x72:rate=24', '-t', '1'],
                   ['-c:v', 'libvpx-vp9', '-b:v', '0', '-crf', '40', '-deadline', 'realtime', '-cpu-used', '8'], 'webm', 'vp9'),
    'libsvtav1': (['-f', 'lavfi', '-i', 'testsrc2=size=128x72:rate=24', '-t', '1'],
                  ['-c:v', 'libsvtav1', '-preset', '12', '-crf', '50'], 'mkv', 'av1'),
    'libaom-av1': (['-f', 'lavfi', '-i', 'testsrc2=size=128x72:rate=24', '-t', '1'],
                   ['-c:v', 'libaom-av1', '-cpu-used', '8', '-crf', '50', '-b:v', '0'], 'mkv', 'av1'),
    'libopus': (['-f', 'lavfi', '-i', 'sine=frequency=440:duration=1'], ['-c:a', 'libopus', '-b:a', '64k'], 'opus', 'opus'),
    'aac': (['-f', 'lavfi', '-i', 'sine=frequency=440:duration=1'], ['-c:a', 'aac', '-b:a', '96k'], 'm4a', 'aac'),
    'h264_videotoolbox': (['-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=24', '-t', '1'],
                          ['-c:v', 'h264_videotoolbox', '-b:v', '1M'], 'mp4', 'h264'),
    'h264_mf': (['-f', 'lavfi', '-i', 'testsrc2=size=320x240:rate=24', '-t', '1'],
                ['-c:v', 'h264_mf', '-b:v', '1M'], 'mp4', 'h264'),
    'mov_text': (None, None, None, None),  # проверяется только наличием
}


def smart_cut(r, ffmpeg, ffprobe, work):
    """Мини-smart-cut как в исследовании: источник VP9 с ключевыми кадрами каждые 2 с;
    отрезок 1.3–3.9: голова 1.3–2.0 перекодируется, хвост 2.0–3.9 копируется, concat."""
    src = os.path.join(work, 'sc-src.webm')
    head = os.path.join(work, 'sc-head.webm')
    tail = os.path.join(work, 'sc-tail.webm')
    out = os.path.join(work, 'sc-out.webm')
    lst = os.path.join(work, 'sc-list.txt')
    steps = [
        [ffmpeg, '-hide_banner', '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=24',
         '-t', '4', '-c:v', 'libvpx-vp9', '-g', '48', '-keyint_min', '48', '-b:v', '0', '-crf', '40',
         '-deadline', 'realtime', '-cpu-used', '8', src],
        [ffmpeg, '-hide_banner', '-nostdin', '-y', '-v', 'error', '-ss', '1.3', '-to', '2.0', '-i', src,
         '-c:v', 'libvpx-vp9', '-b:v', '0', '-crf', '30', '-deadline', 'realtime', '-cpu-used', '8', head],
        [ffmpeg, '-hide_banner', '-nostdin', '-y', '-v', 'error', '-ss', '2.0', '-to', '3.9', '-i', src, '-c', 'copy', tail],
    ]
    for s in steps:
        ok, rc, _, err = r.run(s)
        if not ok:
            return f'smart-cut step failed (rc {rc}): {err.strip()[-200:]}'
    # Пути в списке concat ffmpeg считает от каталога самого списка, а не от cwd: при
    # относительном work (pin_windows: out\unpacked-…\.canary) путь удваивался, и все
    # кандидаты win64 отвергались «Error opening input» (вживую, windows-2025, 09.12).
    # Части лежат рядом со списком — в нём только их имена.
    with open(lst, 'w', encoding='utf-8') as f:
        f.write(f"file '{os.path.basename(head)}'\nfile '{os.path.basename(tail)}'\n")
    ok, rc, _, err = r.run([ffmpeg, '-hide_banner', '-nostdin', '-y', '-v', 'error', '-f', 'concat', '-safe', '0',
                            '-i', lst, '-c', 'copy', out])
    if not ok:
        return f'smart-cut concat failed (rc {rc}): {err.strip()[-200:]}'
    ok, _, _, err = r.run([ffmpeg, '-hide_banner', '-nostdin', '-v', 'error', '-i', out, '-f', 'null', '-'])
    if not ok or err.strip():
        return f'smart-cut result does not decode cleanly: {err.strip()[-200:]}'
    d = probe_duration(r, ffprobe, out)
    if d is None or abs(d - 2.6) > 0.15:
        return f'smart-cut duration {d}, want ~2.6 s'
    return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--ffmpeg', required=True)
    ap.add_argument('--ffprobe', required=True)
    ap.add_argument('--reports', required=True, help='what the binary must print after "ffmpeg version "')
    ap.add_argument('--profile', required=True)
    ap.add_argument('--pins', default=os.path.join(HERE, 'pins.json'))
    ap.add_argument('--work')
    ap.add_argument('--json')
    a = ap.parse_args(argv)
    profile = json.loads(read_text(a.pins))['canary_profiles'][a.profile]
    work = a.work or tempfile.mkdtemp(prefix='fs-canary-')
    os.makedirs(work, exist_ok=True)
    r = Runner()
    hard, soft, info = [], [], {}

    ok, rc, vout, verr = r.run([a.ffmpeg, '-hide_banner', '-version'])
    if not ok:
        hard.append(f'ffmpeg -version exit {rc}: {verr.strip()[-200:]}')
    else:
        info['version_line'] = vout.splitlines()[0]
        info['configuration'] = next((l for l in vout.splitlines() if l.startswith('configuration:')), '')
        e = version_gate('ffmpeg', vout, a.reports)
        if e:
            hard.append(e)
        _, _, lout, _ = r.run([a.ffmpeg, '-hide_banner', '-L'])
        e = license_gate(vout, lout)
        if e:
            hard.append(e)
    ok, rc, pout, perr = r.run([a.ffprobe, '-hide_banner', '-version'])
    e = version_gate('ffprobe', pout, a.reports) if ok else f'ffprobe -version exit {rc}: {perr.strip()[-200:]}'
    if e:
        hard.append(e)
    if ok:
        _, _, plout, _ = r.run([a.ffprobe, '-hide_banner', '-L'])
        e = license_gate(pout, plout, 'ffprobe')
        if e:
            hard.append(e)

    if not hard:
        # то же, что smoke-тест приложения: lavfi -> matroska -> ffprobe
        mkv = os.path.join(work, 'smoke.mkv')
        ok, rc, _, err = r.run([a.ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                                'sine=frequency=440:duration=1', '-c:a', 'pcm_s16le', '-f', 'matroska', mkv])
        d = probe_duration(r, a.ffprobe, mkv) if ok else None
        if d is None or abs(d - 1.0) > 0.05:
            hard.append(f'functional smoke: duration {d} (rc {rc}) {err.strip()[-200:]}')

        lists = {}
        for kind, flag, parser in (('encoders', '-encoders', parse_codec_list), ('decoders', '-decoders', parse_codec_list),
                                   ('muxers', '-muxers', parse_formats), ('protocols', '-protocols', parse_protocols)):
            _, _, out, _ = r.run([a.ffmpeg, '-hide_banner', flag])
            lists[kind] = parser(out)
            missing = [n for n in profile.get(kind, []) if n not in lists[kind]]
            if missing:
                hard.append(f'missing {kind}: {", ".join(missing)}')
        info['counts'] = {k: len(v) for k, v in lists.items()}
        _, _, hw, _ = r.run([a.ffmpeg, '-hide_banner', '-hwaccels'])
        info['hwaccels'] = [l.strip() for l in hw.splitlines()[1:] if l.strip()]

        for enc in profile.get('encode', []) + profile.get('encode_soft', []):
            spec = ENCODE_TESTS.get(enc)
            if not spec or spec[0] is None:
                continue
            target = hard if enc in profile.get('encode', []) else soft
            if enc not in lists.get('encoders', set()):
                target.append(f'encoder {enc} not present')
                continue
            inp, args, ext, want = spec
            out = os.path.join(work, f'enc-{enc}.{ext}')
            ok, rc, _, err = r.run([a.ffmpeg, '-hide_banner', '-nostdin', '-y', '-v', 'error'] + inp + args + [out])
            got = probe_codec(r, a.ffprobe, out) if ok else None
            if got != want:
                target.append(f'encode {enc}: got {got!r} (rc {rc}) {err.strip()[-160:]}')
            else:
                info.setdefault('encoded', []).append(enc)
        if profile.get('smart_cut'):
            e = smart_cut(r, a.ffmpeg, a.ffprobe, work)
            if e:
                hard.append(e)
            else:
                info['smart_cut'] = 'ok'

    report = {'profile': a.profile, 'reports': a.reports, 'ok': not hard, 'hard_failures': hard,
              'soft_failures': soft, 'info': info, 'runs': r.log}
    text = json.dumps(report, indent=1, ensure_ascii=False)
    if a.json:
        with open(a.json, 'w', encoding='utf-8') as f:
            f.write(text + '\n')
    print(text)
    if not a.work:
        shutil.rmtree(work, ignore_errors=True)
    return 0 if not hard else 1


if __name__ == '__main__':
    sys.exit(main())
