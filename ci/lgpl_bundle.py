#!/usr/bin/env python3
"""Каталог релиза: манифест, архивы, которые он называет по адресу этого релиза, и пакет LGPL.

  lgpl_bundle.py --manifest FILE --url-prefix URL --dist DIR --out DIR

LGPL 2.1 (§4, §0) и чек-лист ffmpeg.org/legal.html требуют отдавать исходники оттуда же, откуда
бинарники, и ровно те, из которых собрано: архив FFmpeg с подписью, архивы библиотек, скрипты
сборки, строку configure и файл правок. Сборки BtbN и deno мы не раздаём — на них ссылки.
"""
import argparse
import gzip
import io
import json
import os
import shutil
import sys
import tarfile
import zipfile

import fslib

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEBSITE = 'This software uses code of FFmpeg licensed under the LGPLv2.1 and its source can be downloaded here'
# Правок нет, но пустой файл GitHub в релиз не принимает
NO_CHANGES = 'No changes: FFmpeg is built from the unmodified upstream source published in this release.\n'


def scripts_tarball(repo):
    """(имя, байты): без времени и владельцев, одно и то же дерево — одни и те же байты."""
    name, raw = fslib.recipe_name(repo), io.BytesIO()
    with tarfile.open(fileobj=raw, mode='w', format=tarfile.PAX_FORMAT) as tar:
        for rel, executable in fslib.recipe_files(repo):
            data = fslib.read_bytes(os.path.join(repo, rel))
            info = tarfile.TarInfo(f'{name}/{rel}')
            info.size, info.mode = len(data), 0o755 if executable else 0o644
            tar.addfile(info, io.BytesIO(data))
    return f'{name}.tar.gz', gzip.compress(raw.getvalue(), 9, mtime=0)


def buildinfo(zip_path):
    with zipfile.ZipFile(zip_path) as z:
        return json.loads(z.read('BUILDINFO.json'))


class Bundle:
    def __init__(self, dist, out):
        self.dist, self.out = dist, out
        self.rows = {}  # файл -> (размер, sha256, что это)
        os.makedirs(out, exist_ok=True)

    def found(self, name):
        return [os.path.join(root, name) for d in self.dist for root, _, files in os.walk(d) if name in files]

    def copy(self, name, what, sha256=None):
        """Файл из того, что прислали сборки: копий может быть несколько, все обязаны совпасть."""
        paths = self.found(name)
        sums = {fslib.sha256_file(p) for p in paths}
        if len(sums) != 1 or (sha256 and sums != {sha256}):
            raise SystemExit(f'{name}: want one file with sha256 {sha256 or "any"}, found {sorted(sums) or "none"}')
        shutil.copyfile(paths[0], self.note(name, os.path.getsize(paths[0]), sums.pop(), what))

    def write(self, name, data, what):
        data = data.encode() if isinstance(data, str) else data
        with open(self.note(name, len(data), fslib.sha256_bytes(data), what), 'wb') as f:
            f.write(data)

    def note(self, name, size, sha256, what):
        if not size:
            raise SystemExit(f'{name} is empty: GitHub does not accept empty release files')
        self.rows[name] = (size, sha256, what)
        return os.path.join(self.out, name)


def lgpl_package(b, builds, repo):
    """Всё, что обязано лежать рядом с нашими сборками ffmpeg."""
    scripts, tarball = scripts_tarball(repo)
    for archive, info in builds:
        if info['build_scripts']['file'] != scripts:
            raise SystemExit(f'{archive} was built by {info["build_scripts"]["file"]}, these scripts are {scripts}')
        build = f'{info["version"]}-{info["platform"]}'
        b.write(f'configure-{build}.txt', info['configure'] + '\n', f'configure line of {archive}')
        b.write(f'BUILDINFO-{build}.json', json.dumps(info, indent=2) + '\n', f'build record of {archive}')
        source = info['source']
        b.copy(source['file'], f'FFmpeg {info["ffmpeg_version"]} source, unmodified', source['sha256'])
        b.copy(source['signature'], f'signature of {source["file"]}, key {source["signed_by"]}')
        for lib in info['third_party']:
            b.copy(lib['source_file'], f'{lib["name"]} {lib["version"]} source ({lib["license"]})', lib['sha256'])
    b.write('changes.diff', NO_CHANGES, 'changes to FFmpeg: none')
    b.write(scripts, tarball, 'build scripts (LGPL 2.1 or later)')


def sources_md(m, b, builds):
    lines = [f'# FairSave tools {m["serial"]}: sources and licenses', '']
    if builds:
        lines += [
            'FairSave builds `ffmpeg` and `ffprobe` for macOS from unmodified FFmpeg sources.',
            f'In the app\'s About box: *"{fslib.ABOUT}"*.', f'On a website: *"{WEBSITE}"* (link to this release).', '',
            'They are configured with `--disable-gpl --disable-version3 --disable-nonfree`: `ffmpeg -L` reports the '
            'GNU Lesser General Public License version 2.1 or later. libvpx, dav1d, SVT-AV1 and Opus are linked '
            'statically; their license texts are in `LICENSES/` inside each zip.', '',
            'To rebuild the same bytes, unpack the build scripts on a Mac with the Xcode recorded in BUILDINFO and run '
            'the command of the build:', '']
    for _, info in builds:
        arch = {'macos-aarch64': 'arm64', 'macos-x86_64': 'x86_64'}[info['platform']]
        label = info['version'][len(info['ffmpeg_version']) + 1:]
        lines += [f'## ffmpeg {info["version"]} ({info["platform"]})', '', '```sh',
                  f'FFMPEG_VERSION={info["ffmpeg_version"]} FS_BUILD_LABEL={label} scripts/build-macos.sh {arch}', '```',
                  '', 'configure:', '', '```', info['configure'], '```', '']
    lines += ['## Files', '', '| file | bytes | sha256 | what |', '|---|---:|---|---|']
    lines += [f'| `{name}` | {size:,} | `{sha}` | {what} |' for name, (size, sha, what) in b.rows.items()]
    lines += ['', '## Not hosted here', '']
    lines += [f'- {c["name"]} {c["version"]}, {c["platform"]}: {c["archive"]["urls"][0]} — source {c["source"]}'
              for c in m['components'] if c['name'] == 'deno' or c['platform'].startswith('windows')]
    lines += ['', 'The Windows builds of FFmpeg are made by BtbN (LGPL 3 or later), deno by Deno Land Inc. '
              '(MIT). The app downloads them from their own releases and checks them against the sha256 in the signed '
              'manifest.']
    return '\n'.join(lines) + '\n'


def notes_md(m):
    lines = [f'Signed tools manifest, serial {m["serial"]}.', '',
             '| component | version | platform | oldest system | bytes |', '|---|---|---|---|---:|']
    lines += [f'| {c["name"]} | `{c["version"]}` | {c["platform"]} | {c.get("min_os", "")} | {c["archive"]["size"]:,} |'
              for c in m['components']]
    return '\n'.join(lines + ['', 'Sources and licenses: SOURCES.md. To check the signature, build `tools/` and run '
                              '`fs-verify --trust ci/trust.json --manifest tools-manifest.json`.']) + '\n'


def bundle(manifest, prefix, dist, out, repo=REPO):
    m = fslib.load_json(manifest)
    b = Bundle(dist, out)
    builds = []
    for c in m['components']:
        for name in [u[len(prefix):] for u in c['archive']['urls'] if u.startswith(prefix)]:
            b.copy(name, f'{c["name"]} for {c["platform"]}: what the app downloads', c['archive']['sha256'])
            if c['name'] == 'ffmpeg':
                builds.append((name, buildinfo(os.path.join(out, name))))
        report = f'canary-{c["version"]}-{c["platform"]}.json'
        if b.found(report):
            b.copy(report, 'canary: the archive installed and run on its own platform before signing')
    if builds:
        lgpl_package(b, builds, repo)
    b.write('SOURCES.md', sources_md(m, b, builds), 'this file')
    b.write('NOTES.md', notes_md(m), 'release notes')
    b.write('tools-manifest.json', fslib.read_bytes(manifest), 'the manifest')
    return b


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--manifest', required=True)
    ap.add_argument('--url-prefix', required=True)
    ap.add_argument('--dist', required=True)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    b = bundle(a.manifest, a.url_prefix, [a.dist], a.out)
    print('\n'.join(f'{size:>12,}  {name}' for name, (size, _, _) in b.rows.items()))


if __name__ == '__main__':
    sys.exit(main())
