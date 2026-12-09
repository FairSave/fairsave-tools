# Лицензии

Тексты лицензий всего, что этот репозиторий собирает, прибивает или перевыкладывает.
Каждый файл скопирован из того архива исходников, из которого собрана сборка (не перенабран).
В каждый zip нашей сборки ffmpeg те же тексты кладёт `scripts/package.py` (папка `LICENSES/`
внутри архива) — их показывает окно «О программе и лицензии» приложения.

| файл | что это | откуда | sha256 |
|---|---|---|---|
| `FFmpeg-COPYING.LGPLv2.1` | GNU LGPL 2.1 — лицензия нашей сборки FFmpeg (`ffmpeg -L`: «version 2.1 of the License, or (at your option) any later version») | ffmpeg-9.0.2.tar.xz → COPYING.LGPLv2.1 (байт в байт как src-tauri/licenses/ приложения) | `246041b6ecf9bc32…` |
| `FFmpeg-LICENSE.md` | пояснение FFmpeg, какие части под какой лицензией | ffmpeg-9.0.2.tar.xz → LICENSE.md | `2e1d16c72fd74e12…` |
| `libvpx-LICENSE` | BSD-3-Clause (VP9-энкодер, статически) | libvpx-1.17.0.tar.gz → LICENSE | `8267348d5af1262c…` |
| `libvpx-PATENTS` | патентный грант WebM | libvpx-1.17.0.tar.gz → PATENTS | `cc3273e0694ea589…` |
| `dav1d-COPYING` | BSD-2-Clause (AV1-декодер, статически) | dav1d-1.5.4.tar.xz → COPYING | `dd92c3c2247c5651…` |
| `SVT-AV1-LICENSE.md` | BSD-3-Clause-Clear (AV1-энкодер, статически) | SVT-AV1-v4.2.0.tar.gz → LICENSE.md | `0acc2fcb27472bdc…` |
| `SVT-AV1-PATENTS.md` | Alliance for Open Media Patent License 1.0 | SVT-AV1-v4.2.0.tar.gz → PATENTS.md | `20678ab104026591…` |
| `opus-COPYING` | BSD-3-Clause (Opus-энкодер, статически) | opus-1.6.1.tar.gz → COPYING | `01e1167d54a096d1…` |
| `deno-LICENSE.md` | MIT — deno (качается с upstream; при pins.deno.mirror = true перевыкладывается) | denoland/deno v2.9.7 → LICENSE.md | `f62497fffecc0852…` |
| `BtbN-FFmpeg-Builds-LGPLv3.txt` | GNU LGPL 3 — лицензия сборок BtbN для Windows (--enable-version3); мы их НЕ перевыкладываем | BtbN zip n9.0.2-28-g669f5ab083 win64 → LICENSE.txt | `da7eabb7bafdf7d3…` |

## Код самого репозитория

Лицензию на скрипты и `tools/` выбирает владелец (README, «Что решает владелец»): LGPL требует
опубликовать скрипты сборки, но не требует открытой лицензии на них. Пока файла лицензии
репозитория нет, действует «все права защищены».

