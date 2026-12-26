#!/usr/bin/env python3
"""Что каждый job матрицы отдаёт make-manifest: запись манифеста и номер артефакта.

  legs.py <платформа> <номер артефакта> <файл записи>    выход шага leg_<платформа>

Запись идёт выходом job, а не файлом артефакта: файлу из чужого архива в манифест не попасть.
Упавший job выпуска не держит: у его платформы остаётся опубликованное, а прогон и так красный.
"""
import json
import sys

import btbn
import fslib


def output(platform):
    return 'leg_' + platform.replace('-', '_')


def planned(job, plan, leg, e):
    if job == 'pin-windows':
        return btbn.tag_from_url(e['archive']['urls'][0]) in leg['candidates'].split()
    return e['version'] == (plan['deno'] if job == 'pin-deno' else f'{plan["ffmpeg"]}-{plan["label"]}')


def collect(needs):
    """(записи, артефакты) платформ, которые назначил план и которые прошли. needs — toJSON(needs) из workflow."""
    plan = needs['plan']['outputs']
    entries, artifacts = [], []
    for job, matrix, name in (('build-macos', 'macos_matrix', 'ffmpeg'), ('pin-windows', 'windows_matrix', 'ffmpeg'),
                              ('pin-deno', 'deno_matrix', 'deno')):
        for leg in json.loads(plan[matrix]):
            platform = leg['platform']
            report = json.loads(needs[job]['outputs'].get(output(platform)) or 'null')
            if not report:
                if needs[job]['result'] == 'success':
                    raise SystemExit(f'{job}: {platform} was planned and reported nothing')
                fslib.gh_warning(f'{job}: {platform} did not pass, what is published for it stays')
                continue
            e = report['entry']
            if (e['name'], e['platform']) != (name, platform) or not planned(job, plan, leg, e):
                raise SystemExit(f'{job}: {platform} answered with {e["name"]} {e["version"]} {e["platform"]}, '
                                 'which nobody planned')
            entries.append(e)
            artifacts.append(report['artifact'])
    return entries, [a for a in artifacts if a]


def main():
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    platform, artifact, path = sys.argv[1:]
    fslib.gh_output(**{output(platform): json.dumps({'artifact': artifact, 'entry': fslib.load_json(path)})})


if __name__ == '__main__':
    main()
