#!/usr/bin/env python3
"""Канарейка: установить архив ffmpeg, как это сделает приложение, и запустить его на его системе.

  canary.py <архив.zip>    запись — рядом, <архив.zip>.entry.json; прошедшей ставится отметка,
                           без которой make_manifest её не возьмёт

Обязательное — те же версия и лицензия, что проверит приложение, набор кодеков, контейнеров и
протоколов профиля (ci/pins.json), короткие кодирования и склейка перекодированной головы VP9 с
нетронутым хвостом. Аппаратные кодировщики — только в отчёт: у виртуальных машин их может не быть.
"""
import os
import re
import subprocess
import sys
import tempfile
import time

import archive
import fslib
import policy

LICENSE_BAD_FLAGS = ('--enable-gpl', '--enable-nonfree')


def first_line(out):
    return out.splitlines()[0] if out else ''


def configuration(version_out):
    return next((line for line in version_out.splitlines() if line.startswith('configuration:')), '')


def license_gate(program, version_out, license_out):
    """Причина отказа или None — как в приложении (supply/licenses.rs)."""
    for bad in LICENSE_BAD_FLAGS:
        if bad in configuration(version_out).split():
            return f'license gate: {program} has {bad}'
    text = ' '.join(license_out.split())  # -L переносит строки посреди названия лицензии
    if 'nonfree' in text or 'not legally redistributable' in text:
        return f'license gate: {program} -L says nonfree'
    if 'GNU Lesser General Public License' not in text or 'GNU General Public License' in text:
        return f'license gate: {program} -L is not LGPL'
    return None


def reports_version(line, before, reports):
    """Как в приложении: первое слово после before — reports, дальше разве что «-», «+» или «_»."""
    token = (line[len(before):].split() or [''])[0] if line.startswith(before) else ''
    return token == reports or token.startswith(tuple(reports + c for c in '-+_'))


def version_gate(program, version_out, reports):
    line = first_line(version_out)
    if reports_version(line, f'{program} version ', reports):
        return None
    return f'{program} -version: {line!r} does not report {reports!r}'


def after_rule(out, rule):
    lines = out.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip().startswith(rule)), len(lines))
    return lines[start + 1:]


def parse_codecs(out):
    """`-encoders`, `-decoders`: « V....D libvpx-vp9  …»."""
    rows = [line.split() for line in after_rule(out, '------')]
    return {r[1] for r in rows if len(r) >= 2 and re.fullmatch(r'[A-Z.]{6}', r[0])}


def parse_formats(out):
    """`-muxers`: «  E  mp4», «  Ed audiotoolbox» — флаги узнаются по месту, а не по словам."""
    rows = [re.match(r'^ ([D ][E ][d ]) +(\S+)', line) for line in after_rule(out, '---')]
    return {n for m in rows if m and m.group(1).strip() for n in m.group(2).split(',')}


def parse_protocols(out):
    """`-protocols`: заголовки «Input:» и «Output:», под ними по имени в строке."""
    return {s for line in out.splitlines() if (s := line.strip()) and ' ' not in s and not s.endswith(':')}


LISTS = {'encoders': parse_codecs, 'decoders': parse_codecs, 'muxers': parse_formats, 'protocols': parse_protocols}


class Runner:
    def __init__(self, timeout=60):
        self.timeout = timeout
        self.log = []

    def run(self, argv):
        """(успех, код, stdout, stderr)"""
        started = time.time()
        try:
            p = subprocess.run(argv, capture_output=True, text=True, errors='replace', timeout=self.timeout,
                               stdin=subprocess.DEVNULL)
            rc, out, err = p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired:
            rc, out, err = 'timeout', '', f'no answer in {self.timeout} s'
        except OSError as e:
            rc, out, err = 'cannot start', '', str(e)
        self.log.append({'argv': [os.path.basename(argv[0]), *argv[1:]], 'rc': rc,
                         'seconds': round(time.time() - started, 3), 'stderr_tail': err.strip()[-300:]})
        return rc == 0, rc, out, err


QUIET = ['-hide_banner', '-nostdin', '-y', '-v', 'error']
# С этим ключом приложение открывает всё скачанное: без него манифест DASH под видом видео увёл бы ffmpeg к чужому файлу
ONLY = '-format_whitelist'
FAST_VP9 = ['-c:v', 'libvpx-vp9', '-b:v', '0', '-crf', '40', '-deadline', 'realtime', '-cpu-used', '8']


def video(size):
    return ['-f', 'lavfi', '-i', f'testsrc2=size={size}:rate=24', '-t', '1']


SOUND = ['-f', 'lavfi', '-i', 'sine=frequency=440:duration=1']
# кодировщик: (вход, настройки, контейнер, кодек по мнению ffprobe)
ENCODE = {
    'libvpx-vp9': (video('128x72'), FAST_VP9, 'webm', 'vp9'),
    'libsvtav1': (video('128x72'), ['-c:v', 'libsvtav1', '-preset', '12', '-crf', '50'], 'mkv', 'av1'),
    'libaom-av1': (video('128x72'), ['-c:v', 'libaom-av1', '-cpu-used', '8', '-crf', '50', '-b:v', '0'], 'mkv', 'av1'),
    'libopus': (SOUND, ['-c:a', 'libopus', '-b:a', '64k'], 'opus', 'opus'),
    'aac': (SOUND, ['-c:a', 'aac', '-b:a', '96k'], 'm4a', 'aac'),
    'h264_videotoolbox': (video('320x240'), ['-c:v', 'h264_videotoolbox', '-b:v', '1M'], 'mp4', 'h264'),
    'h264_mf': (video('320x240'), ['-c:v', 'h264_mf', '-b:v', '1M'], 'mp4', 'h264'),
}


def ask_ffprobe(r, ffprobe, what, path):
    ok, _, out, _ = r.run([ffprobe, '-v', 'error', ONLY, 'mov,matroska,ogg', '-show_entries', what, '-of', 'csv=p=0', path])
    return first_line(out.strip()) if ok else ''


def duration(r, ffprobe, path):
    try:
        return float(ask_ffprobe(r, ffprobe, 'format=duration', path))
    except ValueError:
        return 0.0


def smart_cut(r, ffmpeg, ffprobe, work):
    """Отрезок 1.3–3.9 из VP9 с ключевыми кадрами раз в 2 с: голова до 2.0 — заново, хвост — как есть."""
    src, head, tail, out, parts = (os.path.join(work, f'cut-{n}') for n in
                                   ('src.webm', 'head.webm', 'tail.webm', 'out.webm', 'list.txt'))
    # Пути в списке concat ffmpeg считает от каталога списка, а не от текущего
    fslib.write_text(parts, ''.join(f"file '{os.path.basename(p)}'\n" for p in (head, tail)))
    for step in (
        ['-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=24', '-t', '4', *FAST_VP9, '-g', '48', '-keyint_min', '48', src],
        ['-ss', '1.3', '-to', '2.0', '-i', src, *FAST_VP9, head],
        ['-ss', '2.0', '-to', '3.9', '-i', src, '-c', 'copy', tail],
        ['-f', 'concat', '-safe', '0', '-i', parts, '-c', 'copy', out],
        ['-i', out, '-f', 'null', '-'],
    ):
        ok, rc, _, err = r.run([ffmpeg, *QUIET, *step])
        if not ok or (step[-1] == '-' and err.strip()):
            return f'smart cut, {" ".join(step[:4])}…: {rc} {err.strip()[-200:]}'
    got = duration(r, ffprobe, out)
    return None if abs(got - 2.6) <= 0.15 else f'smart cut: {got} s instead of 2.6'


def check(ffmpeg, ffprobe, reports, profile, work, runner=None):
    """Отчёт канарейки: {'ok', 'hard', 'soft', 'info', 'runs'}."""
    r = runner or Runner()
    hard, soft, info = [], [], {}
    for program, exe in (('ffmpeg', ffmpeg), ('ffprobe', ffprobe)):
        ok, rc, version, err = r.run([exe, '-hide_banner', '-version'])
        if not ok:
            hard.append(f'{program} -version: {rc} {err.strip()[-200:]}')
            continue
        info[program] = first_line(version)
        _, _, text, _ = r.run([exe, '-hide_banner', '-L'])
        hard += filter(None, [version_gate(program, version, reports), license_gate(program, version, text)])
    if not hard:
        mkv = os.path.join(work, 'smoke.mkv')  # та же проба, что у приложения при установке
        r.run([ffmpeg, *QUIET, *SOUND, '-c:a', 'pcm_s16le', mkv])
        if abs(duration(r, ffprobe, mkv) - 1.0) > 0.05:
            hard.append('a second of sound did not survive ffmpeg and ffprobe')
        for program, argv in (('ffmpeg', [ffmpeg, *QUIET, ONLY, 'mov', '-i', mkv, '-f', 'null', '-']),
                              ('ffprobe', [ffprobe, '-v', 'error', ONLY, 'mov', mkv])):
            if r.run(argv)[0]:
                hard.append(f'{program} ignores {ONLY}')
        for kind, parse in LISTS.items():
            have = parse(r.run([ffmpeg, '-hide_banner', f'-{kind}'])[2])
            info[kind] = len(have)
            missing = [n for n in profile[kind] if n not in have]
            if missing:
                hard.append(f'missing {kind}: {", ".join(missing)}')
        for encoder in profile['encode'] + profile['encode_soft']:
            source, options, ext, want = ENCODE[encoder]
            out = os.path.join(work, f'{encoder}.{ext}')
            _, rc, _, err = r.run([ffmpeg, *QUIET, *source, *options, out])
            got = ask_ffprobe(r, ffprobe, 'stream=codec_name', out)
            if got != want:
                (hard if encoder in profile['encode'] else soft).append(f'{encoder}: {got!r} ({rc}) {err.strip()[-160:]}')
        if profile['smart_cut']:
            hard += filter(None, [smart_cut(r, ffmpeg, ffprobe, work)])
    return {'reports': reports, 'ok': not hard, 'hard': hard, 'soft': soft, 'info': info, 'runs': r.log}


def smoke(zip_path, entry, pins, report_dir):
    """Установить архив по записи, прогнать, положить отчёт в report_dir и отметить запись."""
    platform = entry['platform']
    profile = pins['canary_profiles']['macos' if platform.startswith('macos') else platform]
    with tempfile.TemporaryDirectory(prefix='fs-canary-', ignore_cleanup_errors=True) as tmp:
        exe = archive.install(zip_path, entry, os.path.join(tmp, 'tool'))
        report = check(exe['ffmpeg'], exe['ffprobe'], entry['reports'], profile, tmp)
    fslib.dump_json(report, os.path.join(report_dir, f'canary-{entry["version"]}-{platform}.json'))
    print(f'canary {entry["version"]} {platform}: ok={report["ok"]} soft={report["soft"]} {report["info"]}')
    if not report['ok']:
        raise SystemExit(f'canary: {"; ".join(report["hard"])}')
    entry['canary'] = True


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    zip_path = sys.argv[1]
    entry_path = zip_path + '.entry.json'
    entry = fslib.load_json(entry_path)
    smoke(zip_path, entry, policy.load(), os.path.dirname(zip_path))
    fslib.dump_json(entry, entry_path)


if __name__ == '__main__':
    main()
