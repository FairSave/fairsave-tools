# fairsave-tools

Инструменты приложения FairSave — **ffmpeg с ffprobe** и **deno**. Каждый собран или прибит по sha256, запущен на своей
платформе и назван в **одном подписанном манифесте**. Приложение берёт его по адресу

```
https://github.com/FairSave/fairsave-tools/releases/latest/download/tools-manifest.json   (+ .minisig)
```

сверяет подпись с двумя вкомпилированными ключами (minisign) и ставит инструменты само.

| | macOS: arm64, x86_64 | Windows: x64, ARM64 |
|---|---|---|
| ffmpeg и ffprobe | наша сборка под LGPL 2.1+ (`scripts/`): VideoToolbox, libvpx, dav1d, SVT-AV1, Opus | сборка [BtbN](https://github.com/FFmpeg-Builds/FFmpeg-Builds) `lgpl-shared` под LGPL 3+, качается с её релиза |
| deno | официальный релиз, подпись Developer ID | официальный релиз, подпись Authenticode |

## Как выходит выпуск

```
checks → plan ─┬─ build-macos    сборка ffmpeg и её канарейка
               ├─ pin-windows    сборка BtbN и её канарейка на Windows
               ├─ pin-deno       подпись издателя, запуск с флагами yt-dlp
               └─ attention      красный, если что-то само не поправится; выпуска не держит
make-manifest    чужие архивы — ещё раз, манифест с номером на единицу больше, пакет LGPL, проверка кодом приложения
sign             ждёт одобрения владельца; единственный job, который видит ключ
publish          черновик → загрузка → публикация
```

По понедельникам `plan` сравнивает опубликованный манифест с тем, что вышло: точечный релиз FFmpeg, deno старше двух
дней, сборка BtbN за закончившийся месяц старше недели. Нового нет — прогон заканчивается сам. Есть — собирает,
проверяет и просит одобрения; это единственное ручное действие. Прогон, который так и не одобрили, заменяет следующий.

Платформа, у которой сборка или канарейка не прошла, остаётся при опубликованной версии, остальные выходят. Прогон при
этом красный — о красных GitHub пишет владельцу.

Манифест действует 120 дней и за 30 до конца переподписывается. Просроченный не трогает того, что уже установлено у
пользователей, — останавливаются только обновления.

| Где | Что |
|---|---|
| `ci/pins.json` | политика: версии, возраст, раннеры, что обязано уметь ffmpeg |
| `ci/trust.json` | ключи и адреса — те же, что вкомпилированы в приложение |
| `ci/` | план, записи манифеста, канарейка, пакет LGPL; `ci/tests` — на снятых настоящих ответах |
| `scripts/` | сборка ffmpeg для macOS: исходник — по подписи FFmpeg, библиотеки — по sha256, Xcode прибита |
| `tools/` | `fs-keygen`, `fs-sign`, `fs-verify`; `tools/src/manifest.rs` — проверка манифеста из приложения, байт в байт |
| `local/` | издатель на своей машине, под отладочным ключом |

### Одобрить

1. Откройте прогон: в сводке — номер, sha256 манифеста, что изменилось с прошлого выпуска и что проверено.
2. Ожидаемо — Review deployments → `release` → Approve and deploy. Одобрение — это подпись, а подпись — код на машинах
   всех пользователей. Неожиданно — Reject: не выйдет ничего.

### Запустить вручную

Actions → tools-release → Run workflow:

| Поле | Когда |
|---|---|
| ничего | проверить, что вышло, не дожидаясь понедельника |
| `force_ffmpeg` | собрать ту же версию заново — после правки `scripts/` или смены Xcode |
| `force_deno`, `force_windows` | взять версию сразу, не дожидаясь её возраста |
| `heartbeat` | переподписать тот же состав: новый номер и срок |

### Откатить

Впишите плохую версию в `known_bad` её компонента в `ci/pins.json` (у Windows — тег, отдельно для каждой платформы) и
запустите workflow. План возьмёт самую новую из остальных, даже если она старше опубликованной; номер выпуска растёт,
поэтому приложения примут и её. Одного `force_*` мало: следующий прогон снова предложит плохую версию.

Плохая — первая в своей линии? Верните ещё и `line` на прежнюю: `9.1` → `9.0`. Пока заменить её нечем, она остаётся
опубликованной, а `attention` напоминает об этом каждый прогон.

### Если что-то пошло не так

- **`attention`** — в его строке, что не так: новой версии не видно (сайт отвечает иначе, чем раньше) или плохую нечем
  заменить. Остальное вышло как обычно.
- **`build-macos`, `pin-windows`, `pin-deno`** — эта платформа осталась при прежней версии; причина — в журнале job.
  Сборка BtbN не подходит и дальше — её тег в `known_bad`, и прогоны перестанут краснеть.
- **`REFUSE: …` в make-manifest или sign** — выпуск нарушает правило, оно названо в той же строке. «replayed or old
  manifest» в `sign` — пока прогон ждал, вышел другой выпуск: запустите новый.
- **«… is published with sha256 …, now it is …»** — под той же версией у издателя лежит другой архив. Одобрять нечего:
  выясните, что случилось, а версию — в `known_bad`.
- **«.github/workflows has changed since this run began»** — workflow поправили, пока прогон ждал: запустите новый.
- **`sign`: «Wrong password»** — секреты не подходят друг другу. Проверьте пароль у себя:
  `fs-sign --check ~/fairsave-keys/ci.minisign.key`. Подходит — задайте секреты заново (ниже).
- **`publish` упал** — `gh run rerun <id> --failed`: черновик удалится, файлы загрузятся снова. До публикации
  пользователи ничего не видят.
- **«… is not on this runner image»** — GitHub убрал прибитую Xcode. Впишите другую из списка в журнале в `developer_dir`
  и запустите с `force_ffmpeg`.
- **«… has moved to …»** — репозиторий BtbN переименован. Новый адрес добавьте к прежним — в `allowed_urls` приложения и
  `ci/trust.json`, в `tools/src/lint.rs`: на прежнем держатся уже вышедшие записи. Когда приложение с ним выйдет, смените
  `windows.repo`: версии без этого адреса новых записей не примут.
- **Раннеров macOS на Intel не стало** — `runner` у x86_64 смените на `macos-15`: сборка и так кросс-компиляция, а
  канарейка пойдёт под Rosetta 2.
- **Прогонов по понедельникам нет** — GitHub выключает расписание после 60 дней без активности в репозитории: Actions →
  tools-release → Enable workflow.
- **Ключ CI потерян или украден** — удалите секреты окружения. Выпуски подписывайте резервным ключом, его приложение
  знает: скачайте артефакт `release` из прогона, `fs-sign backup.minisign.key release/tools-manifest.json`, дальше —
  команды job `publish`. Новый ключ CI сначала выходит с приложением и только потом — в `ci/trust.json` и секреты:
  версии, которые его не знают, подписанного им не примут. Украденному верят все версии, в которых он есть.

## Настройка — один раз

Репозиторий публичный: раннеры, одобрения окружений и `windows-11-arm` бесплатны только для таких. Организация — своя,
с обязательной двухфакторной аутентификацией.

**Settings**
- General: Enable release immutability — до первого выпуска; Wikis — выключены.
- Rules → Rulesets: для `main` и для тегов `tools-*` — Restrict deletions и Block force pushes.
- Actions → General: только действия GitHub, Require actions to be pinned to a full-length commit SHA, Require approval
  for all external contributors, Workflow permissions — Read repository contents.
- Advanced Security: Private vulnerability reporting, Dependabot alerts, Secret Protection с Push protection.

**Ключи** — на своей машине, никогда в CI:

```sh
cargo build --release --manifest-path tools/Cargo.toml
tools/target/release/fs-keygen ~/fairsave-keys ci        # пароль — дважды, ввод скрыт
tools/target/release/fs-keygen ~/fairsave-keys backup    # другой пароль; этот ключ — только офлайн
```

Каждая команда печатает `PIN THIS: RWQ…` — открытый ключ. Оба, ключ CI первым, идут в `ci/trust.json` и в приложение
(`src-tauri/src/supply/config.rs`, `PRODUCTION`) вместе с адресами: ключа или адреса, которых нет в приложении, оно не
примет.

**Окружение `release`** (Settings → Environments): Required reviewers — владелец, Deployment branches — только `main`,
Allow administrators to bypass configured protection rules — выключено. Секретов два; пароль проверяется на ключе и
уходит в секрет одним вводом:

```sh
gh secret set TOOLS_MINISIGN_KEY --env release --repo FairSave/fairsave-tools < ~/fairsave-keys/ci.minisign.key
read -rs 'PW?Пароль ключа CI: '; echo
FS_MINISIGN_PASSWORD="$PW" tools/target/release/fs-sign --check ~/fairsave-keys/ci.minisign.key \
  && printf '%s' "$PW" | gh secret set TOOLS_MINISIGN_PASSWORD --env release --repo FairSave/fairsave-tools
unset PW
```

Подписывает GitHub, поэтому одобрение защищает от чужой правки кода, но не от захвата учётной записи владельца.

## Проверить выпуск у себя

```sh
curl -fLO https://github.com/FairSave/fairsave-tools/releases/latest/download/tools-manifest.json
curl -fLO https://github.com/FairSave/fairsave-tools/releases/latest/download/tools-manifest.json.minisig
tools/target/release/fs-verify --trust ci/trust.json --manifest tools-manifest.json
```

## Локальный издатель

Настоящие сборки под отладочным ключом — проверить установку, обновление и откат в приложении без GitHub. Нужны Xcode
или её Command Line Tools, `gnupg` из Homebrew, Python 3.10+ и cargo. С нуля — около 10 минут, потом — секунды.

```sh
local/publish.py       # три выпуска: первая установка, обновление ffmpeg, откат
local/start.sh         # http://127.0.0.1:8765/
local/use.sh 2         # «опубликовать» обновление; 3 — откат, 1 — снова первая установка
local/stop.sh
```

Отладочный ключ в репозиторий не входит: `FS_DEV_KEY` — его файл, `FS_DEV_PASSWORD_FILE` — файл с паролем. Свой создаёт
`fs-keygen <каталог> dev`; открытую половину впишите в `local/dev-trust.json` и в отладочную конфигурацию приложения
(`src-tauri/src/supply/config.rs`, `mod dev`).

Приложение — отладочная сборка с `FAIRSAVE_TOOLS_MANIFEST=http://127.0.0.1:8765/tools-manifest.json`; оборванную
загрузку проверяют с `FS_THROTTLE=400000 local/start.sh`. Место освобождает `rm -rf .build .local`.

## Проверки

Их же гоняет `checks.yml`: на каждый push и перед каждым выпуском.

```sh
python3 -m unittest discover -b -s ci/tests          # правилам workflow нужен PyYAML
shellcheck -x scripts/*.sh ci/*.sh local/*.sh tools/*.sh && actionlint    # версии — в checks.yml
cd tools && cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test
```

`tools/sync-verifier.sh --check <репозиторий FairSave>` сверяет с приложением `manifest.rs`, ключи и адреса; без
`--check` ещё и копирует `manifest.rs`.

## LGPL

LGPL 2.1 требует отдавать исходники оттуда же, откуда бинарники. В каждом релизе с нашей сборкой ffmpeg лежат исходник
FFmpeg с подписью, исходники libvpx, dav1d, SVT-AV1 и Opus, скрипты сборки, строка configure и `SOURCES.md` с суммами и
командой, которой сборку повторить. FFmpeg не изменён — об этом `changes.diff`. Чего не хватает, `fs-verify` назовёт до
одобрения.

Сборки BtbN и deno мы не раздаём, в `SOURCES.md` — ссылки. Тексты лицензий ffmpeg и библиотек — внутри каждого нашего
архива.

## Лицензия

LGPL-2.1-or-later (`LICENSE`) — на всё, что лежит в этом репозитории: скрипты сборки — часть исходников, которых требует
LGPL 2.1 (§0), и отдаются на её условиях (§4).
