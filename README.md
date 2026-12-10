# fairsave-tools

Управляемые компоненты FairSave — **ffmpeg + ffprobe** и **deno** — собираются, прибиваются
по sha256, проверяются на своих платформах и публикуются **одним подписанным манифестом**.
Приложение берёт его по адресу

```
https://github.com/FairSave/fairsave-tools/releases/latest/download/tools-manifest.json   (+ .minisig)
```

проверяет подпись двумя вкомпилированными ключами (minisign, Ed25519) и ставит компоненты
само — пользователю не нужно ставить ffmpeg руками ни на macOS, ни на Windows.

| Компонент | macOS (arm64, x86_64) | Windows (x64, ARM64) |
|---|---|---|
| ffmpeg + ffprobe | **наша** LGPL 2.1 сборка FFmpeg 9.1 (`scripts/`): VideoToolbox, libvpx, dav1d, SVT-AV1, opus; arm64 zip 27.6 МБ | LGPL-сборка **BtbN** month-end `lgpl-shared` n9.1, качается с их релиза (82.8 / 59.3 МБ), sha256 наш |
| deno | официальный релиз denoland, sha256 наш, Developer ID `2H4KBF436B` | официальный релиз, Authenticode «Deno Land Inc.» |

Стоимость: $0 (публичный репозиторий — бесплатные раннеры, релизы без лимита трафика).

## Как устроено

```
plan ─┬─ build-macos   macos-15 (arm64), macos-15-intel (x86_64): сборка + канарейка
      ├─ pin-windows   windows-2025, windows-11-arm: BtbN month-end + канарейка на настоящем Windows
      └─ pin-deno      4 платформы: smoke с флагами yt-dlp + проверка подписи издателя
make-manifest   serial+1, LGPL-пакет, проверка кодом приложения — ДО одобрения
sign            environment «release»: ждёт ВАШЕГО одобрения; единственное место с ключом
verify          fs-verify: подпись прибитым ключом, serial растёт, LGPL-пакет на месте, min_os
publish         черновик → загрузка → публикация (релизы неизменяемые)
```

| Где | Что |
|---|---|
| `.github/workflows/tools-release.yml` | весь конвейер; действия прибиты по SHA коммита |
| `scripts/` | сборка ffmpeg для macOS: исходник FFmpeg проверяется подписью GPG с прибитым отпечатком `FCF986EA15E6E293A5644F10B4322F04D67658D8`, библиотеки — sha256; `MACOSX_DEPLOYMENT_TARGET=11.0`; нейтральный `--prefix` (в бинарнике 0 путей сборщика — в исследовательской сборке их было 61); Xcode прибита в `ci/pins.json` (16.4 — умолчание образов `macos-15` и `macos-15-intel`), поэтому байты не зависят от того, что GitHub сделает умолчанием завтра |
| `ci/` | `plan.py` (что делать), `entry.py` (запись манифеста из байтов архива), `pin_windows.py`, `pin_deno.py`, `canary.py`, `make_manifest.py`, `lgpl_bundle.py`, `pins.json` (политика), `trust.json` (= конфигурация приложения) |
| `tools/` | `fs-keygen`, `fs-sign`, `fs-verify`. `tools/src/manifest.rs` — **байт-в-байт копия** проверки из приложения (`src-tauri/src/manifest.rs`): CI не подпишет то, что приложение отвергнет |
| `local/` | локальный издатель для отладки (ниже) |
| `LICENSES/` | тексты лицензий всего, что здесь собирается или прибивается |

## Чек-лист владельца — один раз

### 1. Организация и репозиторий

1. Создайте на GitHub **отдельную организацию** (не там, где репозиторий приложения: снос
   одного не должен сносить другой). В названии — никакого «YouTube»/«YT».
2. Организация → Settings → Authentication security → **Require two-factor authentication**.
3. В ней **публичный** репозиторий `fairsave-tools` (обязательные ревьюеры окружения и раннер
   `windows-11-arm` на бесплатном плане есть только у публичных).
4. Репозиторий → Settings → General → Releases → **Enable release immutability**
   (опубликованный релиз нельзя изменить: ни подменить ассет, ни удалить исходники LGPL).
   **До первого запуска workflow**: по документации GitHub «immutability will only apply to
   future releases» — релиз, вышедший раньше, так и останется изменяемым.
5. Settings → Rules → Rulesets → новый для `main`: запретить force push и удаление.
6. Settings → Actions → General → Workflow permissions: **Read repository contents** (права
   job'ы просят сами; `contents: write` есть только у `publish`).
7. Там же, Actions permissions: **Allow enterprise, and select non-enterprise, actions** →
   «Allow actions created by GitHub». Workflow пользуется только действиями `actions/*`,
   и каждое прибито полным SHA коммита — чужое действие не запустится, даже если его допишут.

### 2. Ключи — офлайн, на своей машине (никогда в CI)

```sh
cargo build --release --manifest-path tools/Cargo.toml
tools/target/release/fs-keygen ~/fairsave-keys ci        # спросит пароль дважды
tools/target/release/fs-keygen ~/fairsave-keys backup    # другой пароль
```

Ввод пароля скрыт: что легло в пароль при вставке ⌘V (старый буфер, пробел на конце), не
видно. Пустой пароль (Enter на оба вопроса) `fs-keygen` не примет. Сразу после — проверить,
что пароль открывает ключ (спросит его так же скрыто; ничего не подписывает):

```sh
tools/target/release/fs-sign --check ~/fairsave-keys/ci.minisign.key
```

Каждый запуск печатает строку `PIN THIS (public, base64): RWQ…` — это открытый ключ.
`fs-keygen` отказывается работать в CI и не перезаписывает существующие ключи;
секретный файл получает права `0600`.

- `ci.minisign.key` + его пароль уходят в секреты (шаг 3).
- `backup.minisign.key` + пароль — **только офлайн** (флешка + менеджер паролей). Он нужен,
  если ключ CI скомпрометирован или потерян: приложения верят обоим ключам.

### 3. Окружение `release`

Settings → Environments → **New environment** `release`:

- **Required reviewers**: вы. «Prevent self-review» — выключено (вы единственный ревьюер).
- **Deployment branches and tags**: Selected branches → `main`.
- **Environment secrets**:
  - `TOOLS_MINISIGN_KEY` — всё содержимое `~/fairsave-keys/ci.minisign.key`, обе строки
    («untrusted comment: …» и сам ключ). Надёжнее не через буфер обмена, а файлом целиком:
    `gh secret set TOOLS_MINISIGN_KEY --env release --repo FairSave/fairsave-tools < ~/fairsave-keys/ci.minisign.key`.
    Одна строка из двух — отказ `sign` «the secret key has one line…» (в tools-1 так и было);
  - `TOOLS_MINISIGN_PASSWORD` — пароль ключа CI: тот, что вы дважды вводили в `fs-keygen … ci`.
    Не файл — ни ключ, ни `.pub` (во второй попытке tools-1 туда попал файл, и `sign` ответил
    только «Wrong password for that key»; теперь fs-sign называет это прямо). Надёжнее всего —
    одним вводом: пароль проверяется на ключе и тот же уходит в секрет, без формы GitHub, где
    лишний перевод строки или пробел не видно (zsh; в истории терминала пароля не остаётся):

    ```sh
    read -rs 'PW?Пароль ключа CI: '; echo
    FS_MINISIGN_PASSWORD="$PW" tools/target/release/fs-sign --check ~/fairsave-keys/ci.minisign.key \
      && printf '%s' "$PW" | gh secret set TOOLS_MINISIGN_PASSWORD --env release --repo FairSave/fairsave-tools
    unset PW
    ```

### 4. Прибить ключи и адрес — здесь и в приложении (одни и те же значения)

1. `ci/trust.json`: замените `REPLACE-…` на два открытых ключа (ключ CI первым) и имя
   организации. Пока там заглушки, `fs-verify` откажет любой публикации.
2. Пришлите **два открытых ключа и URL репозитория**, чтобы их вписали в приложение —
   `src-tauri/src/tools_config.rs`, `PRODUCTION`, поле в поле как `ci/trust.json`:
   `manifest_urls`, `pinned_keys`, `allowed_hosts`, `min_serial` (= 1 для первого выпуска;
   потом — serial манифеста, опубликованного к выходу версии приложения).
3. Проверка, что проверки манифеста в обоих репозиториях одинаковы:
   `tools/sync-verifier.sh --check ~/Desktop/FairSave` (изменилась в приложении →
   `tools/sync-verifier.sh ~/Desktop/FairSave` копирует и прогоняет тесты).

### 5. Первый запуск

```sh
git add -A && git commit -m "fairsave-tools"
git remote add origin git@github.com:FairSave/fairsave-tools.git
git push -u origin main
```

Actions → **tools-release** → Run workflow (ветка `main`). Первый выпуск собирает всё:
две сборки macOS (arm64 на M3 — 3–5 мин, на раннере ожидаемо в 2–3 раза дольше), Windows-канарейки,
deno на 4 платформах. Затем:

1. Откройте сводку job **make-manifest**: вывод `fs-verify --unsigned` и таблица компонентов.
2. Если всё ожидаемо — **Review deployments → release → Approve**. Не одобряйте то, чего
   не ждали: одобрение = подпись = код на машинах всех пользователей.
3. `verify` и `publish` создадут релиз `tools-1`; `latest` переключится на него только когда
   все ассеты загружены.
4. Проверка со своей машины:
   ```sh
   curl -fLO https://github.com/FairSave/fairsave-tools/releases/latest/download/tools-manifest.json
   curl -fLO https://github.com/FairSave/fairsave-tools/releases/latest/download/tools-manifest.json.minisig
   tools/target/release/fs-verify --trust ci/trust.json --manifest tools-manifest.json
   ```
5. В приложении (с вписанной конфигурацией): `cargo run --bin depctl -- tools sync`.

## Что дальше происходит само

- Ежедневно в 04:17 UTC `plan` смотрит: новый точечный релиз FFmpeg линии из `ci/pins.json` (с 09.12 — 9.1), новый deno
  мажорной версии 2 (не моложе 2 дней), новая month-end сборка BtbN, срок манифеста.
  Нечего делать — прогон заканчивается, одобрения не просит.
- Есть что — сборки, канарейки, и GitHub присылает запрос на одобрение `release`.
  **Это единственное ручное действие на выпуск.**
- Манифест действует 120 дней и переподписывается, когда остаётся меньше 30. Просроченный
  манифест никогда не меняет уже установленное у пользователя (только может засеять первую установку).
- Windows: канарейка перебирает month-end сборки от новых к старым и берёт первую, которая
  запустилась и умеет нужные кодеки. Не прошла ни одна — в манифесте остаётся прежняя запись.
  Сентябрьская ARM64 (падает при старте, upstream #675) уже в `pins.json` → `known_bad`.
- **Расписание GitHub выключает само**: «In a public repository, scheduled workflows are
  automatically disabled when no repository activity has occurred in 60 days» (документация
  GitHub). Чтобы не доводить — коммит в `main` хотя бы раз в два месяца. Если уже выключилось,
  коммит не поможет: Actions → tools-release → **Enable workflow**. Пользователи при этом
  ничего не теряют: установленное у них не ломается, просрочка манифеста не трогает
  установленное, а первую установку просроченный манифест всё ещё может засеять — просто
  нет обновлений, пока расписание выключено.

## Ручные запуски (Run workflow)

| Поле | Когда |
|---|---|
| `force_ffmpeg` | после правки рецепта в `scripts/` — пересобрать ту же версию (новая метка `fs<serial>`) |
| `force_deno` | взять deno сразу, без ожидания 2 дней; или откатить на прежний |
| `force_windows` | прибить конкретный тег BtbN (`autobuild-YYYY-MM-DD-HH-MM`), в том числе откатить |
| `heartbeat` | переподписать тот же состав (serial+1, новый срок) |

Откат на стороне сервера — это просто публикация прежней версии с бо́льшим serial:
манифест описывает желаемое состояние, а не «новее чем».

## Если что-то пошло не так

- **Не одобряйте** выпуск, если сводка `make-manifest` неожиданная. Отклонённый — ничего не публикует.
- **Канарейка Windows упала у всех кандидатов** — смотрите лог `pin-windows`; плохой тег
  добавьте в `ci/pins.json` → `windows.known_bad` (через PR, с причиной).
- **Intel-раннеры macOS закончились** (GitHub: «после ретайра образа macOS 15, осень 2027»):
  в `ci/pins.json` → `macos.targets` смените runner x86_64 на `macos-15`. Сборка и на
  Intel идёт в кросс-режиме той же прибитой Xcode, так что байты ожидаемо те же (не
  проверено: x86_64 здесь не запускался ни разу). Канарейка пойдёт под Rosetta 2, а без
  неё запись не будет подписана (так задумано: непроверенная сборка не уходит пользователям).
- **Сборка macOS упала с «the Xcode pinned in ci/pins.json is not on this runner image»**:
  GitHub убрал эту Xcode из образа. В `ci/pins.json` → `macos.targets[].developer_dir`
  впишите версию из списка в логе (README образов runner-images), PR, затем `force_ffmpeg`.
  Новая Xcode = новые байты: это новая сборка с новой меткой `fs<serial>`, как и должно быть.
- **`publish` упал на загрузке файлов**: черновик `tools-N` остаётся с частью файлов, `latest`
  не тронут — пользователи его не видят. Повтор (`gh run rerun <id> --failed`) удаляет черновик
  сам и загружает всё заново; опубликованный выпуск он не трогает.
- **`sign` упал с «Wrong password for that key»**: пароль не открывает ключ из секрета.
  Проверьте у себя: `tools/target/release/fs-sign --check ~/fairsave-keys/ci.minisign.key`.
  «OK … pinned first» — пароль верный, неверен секрет: задайте его одним вводом (шаг 3).
  Пароль не подходит и не вспоминается (ввод скрыт и в fs-keygen) — до первого выпуска это
  ничего не стоит: новый ключ CI (`fs-keygen ~/fairsave-keys ci2`), его открытый ключ —
  первым в `ci/trust.json` вместо старого, оба секрета заново, новый запуск.
- **Ключ CI скомпрометирован**: удалите секреты окружения; новые манифесты подписывайте
  резервным ключом офлайн (`FS_MINISIGN_PASSWORD=… fs-sign backup.minisign.key tools-manifest.json`);
  сгенерируйте новый ключ CI и выпустите версию приложения с новой парой прибитых ключей.

## Локальный издатель — отладка и E2E

Настоящие артефакты на этой машине, подпись DEV-ключом исследования
(`research-ffmpeg/delivery/proto/keys/`; его открытая часть `RWQwHo4Z…` вкомпилирована только в
debug-сборки приложения). Нужны Xcode CLT, `gpg` и `gpgv` (Homebrew `gnupg`), python3 ≥ 3.10,
cargo и сеть (подпись FFmpeg с ffmpeg.org, deno с GitHub). Первый запуск — около 8 минут
(замерено 2026-10-21 на загруженной машине: fs1 294 с, fs2 150 с; сборка библиотек кодеков —
ещё ~80 с, если её нет). Повторный — 3 с: готовые сборки и deno переиспользуются
(`--rebuild` собирает заново).

```sh
python3 local/publish.py   # сборки fs1 и fs2 (arm64), deno 2.9.7, манифесты serial 1, 2, 3 + fs-verify; публикует serial 1
local/start.sh             # http://127.0.0.1:8765/ с HTTP Range (журнал .local/serve.log)
local/use.sh 2             # «опубликовать» serial 2: обновление ffmpeg 9.1-fs1 → 9.1-fs2
local/use.sh 3             # serial 3: серверный откат обратно на fs1 (желаемое состояние, serial растёт)
local/use.sh 1             # вернуть исходное состояние
local/use.sh               # что опубликовано сейчас
local/stop.sh
FS_THROTTLE=400000 local/start.sh   # после stop: 400 КБ/с для проверки обрыва и докачки (1 МБ за 2.5 с)
```

`use.sh` переключает «latest» без перезапуска сервера. Что лежит в «релизах»:

| serial | ffmpeg | deno 2.9.7 | зачем |
|---|---|---|---|
| 1 | `9.1-fs1` из `tools-1/` | upstream GitHub, вторым адресом — копия в `tools-1/` | первая установка |
| 2 | `9.1-fs2` из `tools-2/` | та же запись, перенесена из serial 1 | обновление в фоне |
| 3 | снова `9.1-fs1`, URL из `tools-1/` | та же | серверный откат |

fs1 и fs2 — один исходник и одна конфигурация, разный `--extra-version`, поэтому заголовок
`yt-dlp -v` показывает, какая сборка активна: `ffmpeg 9.1-fs1` или `ffmpeg 9.1-fs2`.

Приложение (только debug-сборка): `FAIRSAVE_TOOLS_MANIFEST=http://127.0.0.1:8765/tools-manifest.json`.
Каталоги: `.build/` (сборка), `.local/www/tools-<serial>/` («релизы»), `.local/www/tools-manifest.json`
(«latest»). Оба в `.gitignore`; освободить место — `rm -rf .build .local`.

## Проверки

```sh
cargo test --manifest-path tools/Cargo.toml                       # проверка манифеста, подделки, векторы согласия
cargo clippy --manifest-path tools/Cargo.toml --all-targets -- -D warnings
python3 -m unittest discover -s ci/tests                          # CI-скрипты на снятых настоящих данных
python3 ci/check_workflow.py                                      # структура workflow (нужен PyYAML)
tools/sync-verifier.sh --check ~/Desktop/FairSave                 # проверка манифеста = копия приложения
actionlint .github/workflows/tools-release.yml
shellcheck -x scripts/*.sh local/*.sh tools/sync-verifier.sh
```

## LGPL: что лежит в каждом релизе с новой сборкой ffmpeg

LGPL 2.1 §4: исходник — «из того же места», что и бинарник. Поэтому в том же релизе:

- `ffmpeg-<версия>.tar.xz` + `.asc` (подпись upstream) — тот же файл и та же sha256, что в
  `BUILDINFO.json` внутри zip; FFmpeg не изменён — в `changes.diff` одна строка об этом (пустой
  файл GitHub в релиз не принимает: «HTTP 400: Bad Content-Length»; `git apply --allow-empty`
  берёт строку так же, как пустой файл);
- исходники libvpx, dav1d, SVT-AV1, opus (их BSD-тексты — в `LICENSES/` внутри zip);
- `fairsave-tools-build-scripts-<коммит>.tar.gz` — скрипты, которыми собрано (детерминированный архив);
- `configure-<версия>-<платформа>.txt`, `BUILDINFO-…json`, отчёты канареек;
- `SOURCES.md` — таблица всех файлов с sha256 и обе фразы:
  - в окне «О программе»: *This software uses libraries from the FFmpeg project under the LGPLv2.1*
  - на сайте: *This software uses code of FFmpeg licensed under the LGPLv2.1 and its source can be downloaded here* (ссылка на релиз).

Сборки BtbN (Windows) мы не перевыкладываем — их распространяет BtbN; в `SOURCES.md` —
ссылки на них и на коммит FFmpeg, из которого они собраны.

## Что проверено здесь, а что впервые выполнится на GitHub

Проверено на машине разработки (M3, macOS 27, 2026-10-21):

- вся цепочка с DEV-ключом: настоящая сборка arm64 (`scripts/build-macos.sh`, метки fs1 и fs2),
  канарейка, deno 2.9.7 с upstream, LGPL-пакет, манифесты serial 1–3 и `fs-verify` — тем же
  кодом проверки, что в приложении (`local/publish.py`);
- тесты `tools/` (матрица подделок, векторы согласия с кодом приложения) и `ci/` (на снятых
  настоящих данных upstream), `check_workflow.py`, actionlint, shellcheck;
- прибитые SHA действий сверены `git ls-remote` — каждое указывает на самый новый тег;
  на образах `windows-11-arm` есть Bash 5.2 и PowerShell 7.4, на `macos-15`/`macos-15-intel` —
  GnuPG 2.5 и Xcode 16.4 (README образов).

Ни разу не запускалось здесь — первый прогон на GitHub проверит впервые:

- сборка и канарейка **x86_64** (на этой машине нет Rosetta 2) — на `macos-15-intel`;
- канарейки **Windows** x64/ARM64 (`pin_windows.py` здесь проверен только разбором настоящего
  zip BtbN, без запуска) и `pin_deno.py` на трёх платформах, кроме macOS arm64;
- мягкие проверки `h264_videotoolbox` на ВМ раннера и `h264_mf` на Windows — только отчёт,
  выпуск они не блокируют;
- подпись в окружении `release`, attestation сборок и `gh release create/upload/edit`.

Первый прогон стоит запустить вручную и прочитать сводку `make-manifest` до одобрения.

## Что решает владелец

- Лицензия на код этого репозитория (скрипты, `tools/`) — см. `LICENSES/README.md`.
- Зеркалировать ли deno в своих релизах (`ci/pins.json` → `deno.mirror`, сейчас нет).
- Пол macOS: ffmpeg стартует с 11.0, deno 2.9.7 — с 12.0 (поэтому `--max-macos-min-os 12.0`).
- Когда поднимать Xcode в `ci/pins.json`: только осознанно (новые байты — новая сборка) или
  когда GitHub уберёт 16.4 из образов.
- Windows: сборки BtbN под LGPLv3 и без подписи Authenticode (риск Smart App Control);
  своя сборка — когда понадобятся libvpx на ARM64 или подпись.
- Юридическая проверка патентной стороны (H.264/HEVC/AAC) — лицензия LGPL её не решает.
