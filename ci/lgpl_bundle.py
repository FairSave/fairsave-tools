#!/usr/bin/env python3
"""Собрать каталог релиза tools-<serial>: манифест, наши архивы и ПОЛНЫЙ LGPL-пакет.

Использование:
  lgpl_bundle.py --manifest tools-manifest.json --dist DIR --out release/ [--repo .] [--url-prefix URL]
  DIR — всё, что прислали сборки (рекурсивно): zip, BUILDINFO-*.json, configure-*.txt,
  canary-*.json и исходники (ffmpeg-<v>.tar.xz + .asc, библиотеки).

Что требует LGPL 2.1 и чек-лист ffmpeg.org/legal.html (READ в исследовании), и где это:
  * §4: объектный код из «назначенного места» -> исходник оттуда же: архив FFmpeg
    (+ .asc upstream) лежит В ТОМ ЖЕ релизе, что и zip, а запись манифеста ссылается на него;
  * «distribute the source even if unmodified», «source must correspond exactly»: тот же
    файл и та же sha256, что записаны в BUILDINFO.json внутри zip;
  * §0 «complete source ... plus the scripts used to control compilation and installation»:
    fairsave-tools-build-scripts-<id>.tar.gz — scripts/, ci/, workflow, LICENSES/ ровно
    того коммита, которым собрано (детерминированный tar: одинаковое дерево = одинаковые байты);
  * строка configure — configure-<version>-<platform>.txt; changes.diff — без изменений (FFmpeg не
    правим): одна строка об этом, потому что пустой файл GitHub в релиз не принимает;
  * исходники и лицензии КАЖДОЙ сторонней библиотеки (libvpx, dav1d, SVT-AV1, opus — BSD,
    их тексты обязательны) — архивы из BUILDINFO third_party, тексты — в zip/LICENSES/;
  * SOURCES.md — фраза для окна «О программе», фраза для сайта и таблица файлов с sha256.
Windows-сборки BtbN мы не перевыкладываем (распространитель — BtbN): в SOURCES.md — ссылки.
"""
import argparse
import gzip
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import fslib  # noqa: E402

ABOUT = 'This software uses libraries from the FFmpeg project under the LGPLv2.1'
WEBSITE = 'This software uses code of FFmpeg licensed under the LGPLv2.1 and its source can be downloaded here'
SCRIPT_TREES = ('scripts', 'ci', 'LICENSES', '.github/workflows')
SCRIPT_FILES = ('README.md',)
SKIP_DIRS = ('__pycache__', 'tests', '.build', '.local')


def find(dists, name):
    hits = []
    for dist in dists:
        for root, _, files in os.walk(dist):
            if name in files:
                hits.append(os.path.join(root, name))
    return hits


# Изменений в FFmpeg нет, но пустой changes.diff GitHub в релиз не принимает: HTTP 400 «Bad
# Content-Length» — publish tools-1 (10.12) упал на нём уже после одобрения. Строка текста —
# тот же ноль изменений: `git apply --allow-empty` берёт её так же, как пустой файл.
CHANGES_DIFF = (b'No changes: FFmpeg is built from the unmodified upstream source published in this release, '
                b'so the diff is empty (this line is here because GitHub does not accept empty release files).\n')


def empty_files(out):
    """Пустые файлы каталога релиза: GitHub их не загрузит, а publish упал бы после одобрения."""
    return sorted(n for n in os.listdir(out)
                  if os.path.isfile(os.path.join(out, n)) and os.path.getsize(os.path.join(out, n)) == 0)


def find_one(dists, name, sha256=None):
    """Файл по имени; если копий несколько (обе сборки macOS прислали исходники) — все одинаковые."""
    hits = find(dists, name)
    if not hits:
        raise SystemExit(f'{name}: not found under {dists}')
    sums = {fslib.sha256_file(h) for h in hits}
    if len(sums) != 1:
        raise SystemExit(f'{name}: {len(hits)} different copies under {dists}')
    got = sums.pop()
    if sha256 and got != sha256:
        raise SystemExit(f'{name}: sha256 {got}, expected {sha256}')
    return hits[0], got


def scripts_id(repo):
    sha = os.environ.get('GITHUB_SHA')
    if not sha:
        r = subprocess.run(['git', '-C', repo, 'rev-parse', 'HEAD'], capture_output=True, text=True)
        dirty = subprocess.run(['git', '-C', repo, 'status', '--porcelain', '--', *SCRIPT_TREES, *SCRIPT_FILES],
                               capture_output=True, text=True)
        if r.returncode == 0 and not dirty.stdout.strip():
            sha = r.stdout.strip()
    return sha[:12] if sha else 'worktree'


def scripts_tarball(repo, out_dir):
    """Детерминированный tar.gz: сортировка, mtime 0, uid/gid 0, права 0644/0755, gzip без времени."""
    members = []
    for top in SCRIPT_TREES:
        base = os.path.join(repo, top)
        for root, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for f in sorted(files):
                if not f.endswith('.pyc'):
                    members.append(os.path.relpath(os.path.join(root, f), repo))
    members += [f for f in SCRIPT_FILES if os.path.isfile(os.path.join(repo, f))]
    sid = scripts_id(repo)
    name = f'fairsave-tools-build-scripts-{sid}.tar.gz'
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w', format=tarfile.PAX_FORMAT) as tar:
        for rel in sorted(members):
            full = os.path.join(repo, rel)
            data = fslib.read_bytes(full)
            ti = tarfile.TarInfo(f'fairsave-tools-{sid}/{rel}')
            ti.size = len(data)
            ti.mtime = 0
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = ''
            ti.mode = 0o755 if os.access(full, os.X_OK) else 0o644
            tar.addfile(ti, io.BytesIO(data))
    path = os.path.join(out_dir, name)
    with open(path, 'wb') as f:
        with gzip.GzipFile(filename='', mode='wb', fileobj=f, mtime=0, compresslevel=9) as gz:
            gz.write(raw.getvalue())
    return name, len(members)


def buildinfo_of(zip_path):
    with zipfile.ZipFile(zip_path) as z:
        return json.loads(z.read('BUILDINFO.json'))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--manifest', required=True)
    ap.add_argument('--dist', required=True, action='append', help='where the builds put their files (repeatable)')
    ap.add_argument('--out', required=True)
    ap.add_argument('--repo', default=REPO)
    a = ap.parse_args(argv)
    m = fslib.load_json(a.manifest)
    assets = fslib.load_json(a.manifest + '.assets.json')
    if assets['serial'] != m['serial']:
        raise SystemExit('assets list belongs to another serial')
    os.makedirs(a.out, exist_ok=True)
    shutil.copyfile(a.manifest, os.path.join(a.out, 'tools-manifest.json'))
    rows = []  # (файл, байты, sha256, что это)

    def put(src, name, what, sha=None):
        dst = os.path.join(a.out, name)
        if os.path.abspath(src) != os.path.abspath(dst):
            shutil.copyfile(src, dst)
        rows.append((name, os.path.getsize(dst), sha or fslib.sha256_file(dst), what))

    built = []
    for it in assets['assets']:
        if it.get('kind') == 'source':
            continue
        src, sha = find_one(a.dist, it['file'], it['sha256'])
        if os.path.getsize(src) != it['size']:
            raise SystemExit(f'{it["file"]}: size {os.path.getsize(src)} != {it["size"]}')
        put(src, it['file'], 'archive (what the app downloads)', sha)
        if it['file'].startswith('ffmpeg-'):
            built.append((it['file'], buildinfo_of(src)))

    lgpl = []
    if built:
        sources = {}
        for zname, bi in built:
            s = bi['source']
            sources[s['file']] = (s['sha256'], f'FFmpeg {bi["ffmpeg_version"]} source (unmodified upstream release)')
            sources[s['signature']] = (None, f'upstream OpenPGP signature of {s["file"]} (key {s["signed_by"]})')
            for t in bi['third_party']:
                sources[t['source_file']] = (t['sha256'], f'{t["name"]} {t["version"]} source ({t["license"]})')
            v, p = bi['version'], bi['platform']
            for extra, what in ((f'configure-{v}-{p}.txt', f'configure line of {zname}'),
                                (f'BUILDINFO-{v}-{p}.json', f'build record of {zname} (toolchain, file hashes, sources)'),
                                (f'canary-{v}-{p}.json', f'canary report of {zname} (run on {p})')):
                src, _ = find_one(a.dist, extra)
                put(src, extra, what)
            lgpl.append(bi)
        for name, (sha, what) in sorted(sources.items()):
            src, got = find_one(a.dist, name, sha)
            put(src, name, what, got)
        # FFmpeg не изменён (чек-лист ffmpeg.org/legal.html требует сам файл): см. CHANGES_DIFF
        with open(os.path.join(a.out, 'changes.diff'), 'wb') as f:
            f.write(CHANGES_DIFF)
        rows.append(('changes.diff', len(CHANGES_DIFF), fslib.sha256_bytes(CHANGES_DIFF), 'changes to FFmpeg: none'))
        sname, count = scripts_tarball(a.repo, a.out)
        rows.append((sname, os.path.getsize(os.path.join(a.out, sname)),
                     fslib.sha256_file(os.path.join(a.out, sname)), f'build scripts of this release ({count} files)'))

    # отчёты канареек Windows и deno — доказательство, что прибитое запускалось
    for c in sorted({os.path.basename(p) for p in glob_canaries(a.dist, m)} - {r[0] for r in rows}):
        src, _ = find_one(a.dist, c)
        put(src, c, 'canary report (binaries run on their own platform before signing)')

    write_sources_md(a.out, m, rows, lgpl)
    write_notes_md(a.out, m, rows)
    empty = empty_files(a.out)
    if empty:
        raise SystemExit(f'empty release files (GitHub refuses them on upload, after the approval): {empty}')
    print(json.dumps({'serial': m['serial'], 'files': len(rows) + 3, 'lgpl_builds': len(lgpl)}))
    return 0


def glob_canaries(dists, manifest):
    """Отчёты канареек для записей ЭТОГО манифеста (у локального издателя в dist лежат и чужие)."""
    want = {f'canary-{c["version"]}-{c["platform"]}.json' for c in manifest['components']}
    out = []
    for dist in dists:
        for root, _, files in os.walk(dist):
            out += [os.path.join(root, f) for f in files if f in want]
    return out


def write_sources_md(out, m, rows, lgpl):
    L = [f'# FairSave tools {m["serial"]}: sources and licenses', '']
    if lgpl:
        L += ['FairSave builds `ffmpeg` and `ffprobe` for macOS from unmodified FFmpeg sources.',
              f'In the app\'s About box: *"{ABOUT}"*.',
              f'On the website: *"{WEBSITE}"* (link to this release).', '',
              'The builds are configured with `--disable-gpl --disable-version3 --disable-nonfree`; '
              '`ffmpeg -L` reports the GNU Lesser General Public License version 2.1 or later. '
              'They link the BSD-licensed libvpx, dav1d, SVT-AV1 and Opus statically; their license '
              'texts are in `LICENSES/` inside each zip.', '',
              'To rebuild bit-for-bit on macOS: unpack the build scripts below, put the source archives '
              'into `.build/src/`, then `FS_BUILD_LABEL=<fsN> scripts/build-macos.sh <arm64|x86_64>` '
              '(the exact toolchain is recorded in BUILDINFO).', '']
        for bi in lgpl:
            L += [f'## ffmpeg {bi["version"]} ({bi["platform"]})', '', '```', bi['configure'], '```', '']
    L += ['## Files', '', '| file | bytes | sha256 | what |', '|---|---:|---|---|']
    L += [f'| `{n}` | {s:,} | `{h}` | {w} |' for n, s, h, w in rows]
    win = [c for c in m['components'] if c['name'] == 'ffmpeg' and c['platform'].startswith('windows')]
    if win:
        L += ['', '## Windows builds (not hosted here)', '',
              'For Windows the app downloads LGPL builds made by BtbN/FFmpeg-Builds directly from their '
              'GitHub releases, pinned by sha256 in the signed manifest. Source of the exact FFmpeg revision:', '']
        L += [f'- `{c["platform"]}` {c["version"]}: {c["archive"]["urls"][0]} — source {c.get("source")}' for c in win]
    L += ['', '## deno', '', 'deno is downloaded from the official denoland/deno releases (MIT license, '
          'https://github.com/denoland/deno/blob/main/LICENSE.md), pinned by our own sha256.', '']
    with open(os.path.join(out, 'SOURCES.md'), 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(L) + '\n')


def write_notes_md(out, m, rows):
    L = [f'Signed tools manifest **serial {m["serial"]}** (format `{m["format"]}`).', '',
         '| component | version | platform | min_os | bytes |', '|---|---|---|---|---:|']
    L += [f'| {c["name"]} | `{c["version"]}` | {c["platform"]} | {c.get("min_os", "-")} | {c["archive"]["size"]:,} |'
          for c in m['components']]
    L += ['', 'Verify: `fs-verify --trust ci/trust.json --manifest tools-manifest.json` (tools/ in this repo). '
          'Sources and licenses: SOURCES.md.']
    with open(os.path.join(out, 'NOTES.md'), 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(L) + '\n')


if __name__ == '__main__':
    sys.exit(main())
