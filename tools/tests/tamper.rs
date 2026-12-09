//! Матрица подделок (спека §4) на стороне издателя: подписи делаются ВО ВРЕМЯ
//! теста свежими ключами; записи — настоящие (сборка fs1 этого репозитория,
//! BtbN 2026-10-19 win64 lgpl-shared, deno 2.9.7 с их настоящими sha256 и размерами).
//! Те же классы отказов, что исследование прогнало вживую (D1–D10):
//! перевёрнутый байт, replay, чужой serial в подписи, чужой ключ, 300 КБ,
//! URL вне списка, «../../../bin/sh» в карте файлов, min_os/min_app/платформа, сроки.
#[path = "support/verdict.rs"]
mod verdict;

use fairsave_tools::manifest::{accept, check_entry, select, Freshness, Manifest, Trust, MAX_MANIFEST};
use fairsave_tools::{lint, sign_manifest, trusted_comment};
use std::process::Command;
use verdict::class;

const NOW: u64 = 1_792_500_000; // 2026-10-20

struct Keys {
    sk: minisign::SecretKey,
    b64: String,
}

fn keys() -> Keys {
    let kp = minisign::KeyPair::generate_unencrypted_keypair().unwrap();
    Keys { b64: kp.pk.to_base64(), sk: kp.sk }
}

fn trust(k: &Keys, min_serial: u64) -> Trust {
    Trust::new(
        &[k.b64.as_str()],
        min_serial,
        &[
            "https://github.com/fairsave/fairsave-tools/releases/download/",
            "https://github.com/denoland/deno/releases/download/",
            "https://github.com/BtbN/FFmpeg-Builds/releases/download/",
        ],
    )
    .unwrap()
}

/// Подпись с произвольным trusted comment — так, как подписал бы ошибшийся или злой издатель.
fn sign_with_comment(bytes: &[u8], k: &Keys, comment: &str) -> String {
    minisign::sign(None, &k.sk, std::io::Cursor::new(bytes), Some(comment), None).unwrap().into_string()
}

fn manifest(serial: u64) -> Manifest {
    let text = format!(
        r#"{{
 "format": "fairsave-tools/1", "serial": {serial}, "issued": 1792400000, "expires": 1802768000,
 "components": [
  {{"name": "ffmpeg", "version": "9.0.2-fs1", "reports": "9.0.2-fs1", "platform": "macos-aarch64",
    "min_app": "0.1.0", "min_os": "11.0",
    "archive": {{"urls": ["https://github.com/fairsave/fairsave-tools/releases/download/tools-1/ffmpeg-9.0.2-fs1-macos-aarch64.zip"],
                "size": 27229784, "sha256": "15d86ebf633b77d628dc55d9f58b600153f535a1e2cf806d203c632faa2f4912"}},
    "unpacked_size": 58436660, "files": {{"ffmpeg": "bin/ffmpeg", "ffprobe": "bin/ffprobe"}},
    "file_sha256": {{"bin/ffmpeg": "f2d501c208ebf51530c64b50a8395050f407d8128ba9b2a578383853ce804c74",
                     "bin/ffprobe": "51838c4f6459fc880d729162ba8aabd7a1fd9458a48c95147127e79176d17db9"}},
    "license": "LGPL-2.1-or-later",
    "source": "https://github.com/fairsave/fairsave-tools/releases/download/tools-1/ffmpeg-9.0.2.tar.xz"}},
  {{"name": "ffmpeg", "version": "9.0.2-btbn20261019", "reports": "n9.0.2-28-g669f5ab083-20261019", "platform": "windows-x86_64",
    "min_app": "0.1.0",
    "archive": {{"urls": ["https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-10-19-13-06/ffmpeg-n9.0.2-28-g669f5ab083-win64-lgpl-shared-9.0.zip"],
                "size": 77232683, "sha256": "557513674c1628d82cad40515d75bc28d26c4730582b4029b018c4a1ff77a49c"}},
    "unpacked_size": 191015245,
    "files": {{"ffmpeg": "ffmpeg-n9.0.2-28-g669f5ab083-win64-lgpl-shared-9.0/bin/ffmpeg.exe",
               "ffprobe": "ffmpeg-n9.0.2-28-g669f5ab083-win64-lgpl-shared-9.0/bin/ffprobe.exe"}},
    "file_sha256": {{"ffmpeg-n9.0.2-28-g669f5ab083-win64-lgpl-shared-9.0/bin/ffmpeg.exe": "45f8120f4d03de0c140b0f955574958df73859a2d64f9f18b5f9c1f9165c15f8",
                     "ffmpeg-n9.0.2-28-g669f5ab083-win64-lgpl-shared-9.0/bin/ffprobe.exe": "b1b78608e5031ad0d6e81c9ef8ecb24a919838aaae406622bd79b94363dac5eb"}},
    "license": "LGPL-3.0-or-later", "source": "https://github.com/FFmpeg/FFmpeg/commit/669f5ab083"}},
  {{"name": "deno", "version": "2.9.7", "reports": "2.9.7", "platform": "macos-aarch64", "min_app": "0.1.0", "min_os": "12.0",
    "archive": {{"urls": ["https://github.com/denoland/deno/releases/download/v2.9.7/deno-aarch64-apple-darwin.zip"],
                "size": 38469316, "sha256": "5cd46d6268f6f78f5d88bdc7159d20bd44cdaa4b3303474839f87ec6fe7ae25c"}},
    "unpacked_size": 80982000, "files": {{"deno": "deno"}}, "license": "MIT", "macos_team_id": "2H4KBF436B"}}
 ]
}}"#
    );
    serde_json::from_str(&text).unwrap()
}

fn bytes(m: &Manifest) -> Vec<u8> {
    serde_json::to_vec_pretty(m).unwrap()
}

#[test]
fn честный_манифест_принимается() {
    let k = keys();
    let b = bytes(&manifest(31));
    let sig = sign_manifest(&b, &k.sk).unwrap();
    assert!(sig.contains(&format!("trusted comment: {}", trusted_comment(31))));
    let (m, fresh) = accept(&b, &sig, &trust(&k, 1), 30, NOW).unwrap();
    assert_eq!((m.serial, fresh), (31, Freshness::Fresh));
    for e in &m.components {
        check_entry(e, &trust(&k, 1)).unwrap();
    }
    assert!(lint::lint(&m, &trust(&k, 1)).is_empty(), "{:?}", lint::lint(&m, &trust(&k, 1)));
}

#[test]
fn d1_перевёрнутый_байт_отвергается() {
    let k = keys();
    let mut b = bytes(&manifest(31));
    let sig = sign_manifest(&b, &k.sk).unwrap();
    b[10] ^= 1;
    let e = accept(&b, &sig, &trust(&k, 1), 0, NOW).unwrap_err();
    assert_eq!(class(&e), "bad_signature", "{e}");
}

#[test]
fn d2_повтор_старого_манифеста_отвергается() {
    let k = keys();
    let b = bytes(&manifest(20));
    let sig = sign_manifest(&b, &k.sk).unwrap();
    let e = accept(&b, &sig, &trust(&k, 1), 29, NOW).unwrap_err();
    assert_eq!(e.to_string(), "replayed or old manifest: serial 20 < 29");
    // и первый запуск с манифестом старше того, с чем вышло приложение
    let e = accept(&b, &sig, &trust(&k, 25), 0, NOW).unwrap_err();
    assert_eq!(class(&e), "replay");
}

#[test]
fn d3_подпись_с_чужим_serial_отвергается() {
    let k = keys();
    let b = bytes(&manifest(31));
    let sig = sign_with_comment(&b, &k, "fairsave-tools serial=99");
    let e = accept(&b, &sig, &trust(&k, 1), 0, NOW).unwrap_err();
    assert!(e.to_string().contains("doesn't match serial 31"), "{e}");
    // «serial=310» не равен «serial=31»: сравнение по целому токену
    let sig = sign_with_comment(&b, &k, "fairsave-tools serial=310");
    assert_eq!(class(&accept(&b, &sig, &trust(&k, 1), 0, NOW).unwrap_err()), "serial_mismatch");
}

#[test]
fn подпись_чужим_ключом_отвергается() {
    let (k, other) = (keys(), keys());
    let b = bytes(&manifest(31));
    let sig = sign_manifest(&b, &other.sk).unwrap();
    let e = accept(&b, &sig, &trust(&k, 1), 0, NOW).unwrap_err();
    assert_eq!(e.to_string(), "bad signature: no pinned key verifies the manifest");
    // второй прибитый ключ (резервный) принимается наравне с первым
    let both = Trust::new(&[k.b64.as_str(), other.b64.as_str()], 1, &["https://github.com/fairsave/fairsave-tools/releases/download/"]).unwrap();
    assert!(accept(&b, &sig, &both, 0, NOW).is_ok());
}

#[test]
fn d9_слишком_большой_манифест_отвергается_до_подписи() {
    let k = keys();
    let mut m = manifest(31);
    let e = m.components[0].clone();
    while bytes(&m).len() <= MAX_MANIFEST {
        m.components.push(e.clone());
    }
    let b = bytes(&m);
    let sig = sign_manifest(&b, &k.sk).unwrap();
    assert_eq!(class(&accept(&b, &sig, &trust(&k, 1), 0, NOW).unwrap_err()), "too_large");
}

#[test]
fn чужой_формат_и_мусор_под_честной_подписью_отвергаются() {
    let k = keys();
    let mut m = manifest(31);
    m.format = "fairsave-tools/2".into();
    let b = bytes(&m);
    let sig = sign_with_comment(&b, &k, "fairsave-tools serial=31");
    assert_eq!(class(&accept(&b, &sig, &trust(&k, 1), 0, NOW).unwrap_err()), "format");
    let junk = b"not json at all";
    let sig = sign_with_comment(junk, &k, "fairsave-tools serial=1");
    assert_eq!(class(&accept(junk, &sig, &trust(&k, 1), 0, NOW).unwrap_err()), "json");
    assert_eq!(class(&accept(&b, "garbage", &trust(&k, 1), 0, NOW).unwrap_err()), "bad_signature");
}

#[test]
fn d4_d8_подписанная_но_злая_запись_отвергается_до_загрузки() {
    let k = keys();
    let t = trust(&k, 1);
    let mut m = manifest(31);
    m.components[0].archive.urls.insert(0, "https://evil.example.com/ffmpeg.zip".into());
    m.components[1].files.insert("ffprobe".into(), "../../../bin/sh".into());
    m.components[2].version = "../../2.9.7".into();
    let b = bytes(&m);
    let sig = sign_manifest(&b, &k.sk).unwrap();
    let (m, _) = accept(&b, &sig, &t, 0, NOW).unwrap();
    assert_eq!(check_entry(&m.components[0], &t).unwrap_err(), "url not on the allow-list: https://evil.example.com/ffmpeg.zip");
    assert!(check_entry(&m.components[1], &t).unwrap_err().contains("file map escapes the install dir"));
    assert!(check_entry(&m.components[2], &t).unwrap_err().contains("unsafe version"));
    // издатель ловит то же самое до публикации — lint самого приложения (и заодно
    // правило выпуска: file_sha256 не покрывает подменённый путь)
    let problems = lint::lint(&m, &t);
    for (i, what) in [(0, "url not on the allow-list"), (1, "file map escapes the install dir"), (1, "file_sha256 does not cover"), (2, "unsafe version")] {
        let e = &m.components[i];
        let id = format!("{} {} {}", e.name, e.version, e.platform);
        assert!(problems.iter().any(|p| p.starts_with(&id) && p.contains(what)), "{id}: {problems:?}");
    }
}

#[test]
fn d10_запись_для_другой_ос_приложения_или_платформы_пропускается() {
    let m = manifest(31);
    assert!(select(&m, "deno", "macos-aarch64", "0.1.0", "11.7.10").is_none(), "deno 2.9.7: minos 12.0");
    assert_eq!(select(&m, "deno", "macos-aarch64", "0.1.0", "12.0").unwrap().version, "2.9.7");
    assert!(select(&m, "ffmpeg", "windows-aarch64", "0.1.0", "10.0").is_none());
    assert!(select(&m, "ffmpeg", "macos-aarch64", "0.0.9", "15.0").is_none(), "приложение старше min_app");
    assert_eq!(select(&m, "ffmpeg", "windows-x86_64", "0.1.0", "0").unwrap().version, "9.0.2-btbn20261019", "без min_os ОС не важна");
}

#[test]
fn сроки_просроченный_манифест_помечается_но_принимается() {
    // Правило применяет установщик приложения (managed.rs::sync_one): Stale может
    // засеять первую установку и никогда не меняет существующую. Проверке здесь
    // важно одно — просроченный, но честно подписанный манифест НЕ отвергается.
    let k = keys();
    let b = bytes(&manifest(31));
    let sig = sign_manifest(&b, &k.sk).unwrap();
    let (m, fresh) = accept(&b, &sig, &trust(&k, 1), 0, 1_802_768_001).unwrap();
    assert_eq!(fresh, Freshness::Stale);
    assert_eq!(m.serial, 31);
    let (_, fresh) = accept(&b, &sig, &trust(&k, 1), 0, 1_802_768_000).unwrap();
    assert_eq!(fresh, Freshness::Fresh, "граница: expires == now ещё действует");
}

#[test]
fn подписанная_gpl_сборка_не_проходит_проверку_издателя() {
    let k = keys();
    let mut m = manifest(31);
    m.components[0].license = Some("GPL-3.0-or-later".into());
    let problems = lint::lint(&m, &trust(&k, 1));
    assert_eq!(problems.len(), 1);
    assert!(problems[0].contains("ffmpeg must be LGPL"), "{problems:?}");
}

// ---- бинарники издателя целиком: fs-keygen -> fs-sign -> fs-verify ----

fn tmpdir(name: &str) -> std::path::PathBuf {
    let d = std::path::Path::new(env!("CARGO_TARGET_TMPDIR")).join(format!("{name}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(&d).unwrap();
    d
}

fn run(cmd: &mut Command) -> (i32, String) {
    let out = cmd.env_remove("CI").env_remove("GITHUB_ACTIONS").output().unwrap();
    let text = format!("{}{}", String::from_utf8_lossy(&out.stdout), String::from_utf8_lossy(&out.stderr));
    (out.status.code().unwrap_or(-1), text)
}

#[test]
fn ключ_подпись_и_проверка_издателя_сходятся() {
    let d = tmpdir("e2e");
    let pw = "test-only-password";
    let (rc, out) = run(Command::new(env!("CARGO_BIN_EXE_fs-keygen")).arg(&d).arg("ci").env("FS_MINISIGN_PASSWORD", pw));
    assert_eq!(rc, 0, "{out}");
    let pin = out.lines().find_map(|l| l.strip_prefix("PIN THIS (public, base64): ")).unwrap().to_string();
    // второй запуск не перезаписывает ключ
    let (rc, out2) = run(Command::new(env!("CARGO_BIN_EXE_fs-keygen")).arg(&d).arg("ci").env("FS_MINISIGN_PASSWORD", pw));
    assert_ne!(rc, 0, "{out2}");
    // в CI ключ не рождается
    let out3 = Command::new(env!("CARGO_BIN_EXE_fs-keygen")).arg(&d).arg("x").env("GITHUB_ACTIONS", "true").output().unwrap();
    assert!(!out3.status.success());
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = std::fs::metadata(d.join("ci.minisign.key")).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode, 0o600);
    }

    let trust_json = format!(
        r#"{{"pinned_keys": ["{pin}"], "allowed_prefixes": ["https://github.com/fairsave/fairsave-tools/releases/download/",
            "https://github.com/denoland/deno/releases/download/", "https://github.com/BtbN/FFmpeg-Builds/releases/download/"],
            "min_serial": 1}}"#
    );
    std::fs::write(d.join("trust.json"), trust_json).unwrap();
    let mut m = manifest(31);
    m.issued = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
    m.expires = m.issued + 120 * 86400;
    let mf = d.join("tools-manifest.json");
    std::fs::write(&mf, bytes(&m)).unwrap();
    let (rc, out) = run(Command::new(env!("CARGO_BIN_EXE_fs-sign")).arg(d.join("ci.minisign.key")).arg(&mf).env("FS_MINISIGN_PASSWORD", pw));
    assert_eq!(rc, 0, "{out}");
    assert!(out.contains("trusted comment \"fairsave-tools serial=31\""), "{out}");
    let (rc, out) = run(Command::new(env!("CARGO_BIN_EXE_fs-sign")).arg(d.join("ci.minisign.key")).arg(&mf).env("FS_MINISIGN_PASSWORD", "wrong"));
    assert_ne!(rc, 0, "неверный пароль: {out}");

    let verify = |extra: &[&str]| {
        let mut c = Command::new(env!("CARGO_BIN_EXE_fs-verify"));
        c.arg("--trust").arg(d.join("trust.json")).arg("--manifest").arg(&mf).arg("--max-macos-min-os").arg("12.0").args(extra);
        run(&mut c)
    };
    let (rc, out) = verify(&["--published-serial", "30"]);
    assert_eq!(rc, 0, "{out}");
    assert!(out.contains("OK serial 31 (published 30), 3 entries"), "{out}");
    let (rc, out) = verify(&["--published-serial", "31"]);
    assert_eq!(rc, 1, "serial не вырос: {out}");
    assert!(out.contains("REFUSE: replayed or old manifest: serial 31 < 32"), "{out}");

    // Первый выпуск: job plan кладёт в current.json ровно `{}` и перевод строки
    // (`echo '{}' > current.json`). Раньше fs-verify падал на нём с кодом 2 —
    // и в make-manifest (--unsigned), и в verify: tools-1 не публиковался (ревью r1).
    let cur = d.join("current.json");
    std::fs::write(&cur, "{}\n").unwrap();
    let cur_arg = cur.to_string_lossy().into_owned();
    for extra in [&["--published-manifest", cur_arg.as_str()][..], &["--unsigned", "--published-manifest", cur_arg.as_str()][..]] {
        let (rc, out) = verify(extra);
        assert_eq!(rc, 0, "{extra:?}: {out}");
        assert!(out.contains("serial 31 (published 0)"), "{out}");
    }
    // Не `{}`, но и не манифест — ошибка вызова, а не «ничего не опубликовано»
    std::fs::write(&cur, "{\"serial\": 40}\n").unwrap();
    let (rc, out) = verify(&["--published-manifest", cur_arg.as_str()]);
    assert_eq!(rc, 2, "{out}");

    // настоящий ci/trust.json (ключи владельца): подпись тестовым ключом не проходит
    let mut c = Command::new(env!("CARGO_BIN_EXE_fs-verify"));
    c.arg("--trust").arg(concat!(env!("CARGO_MANIFEST_DIR"), "/../ci/trust.json")).arg("--manifest").arg(&mf);
    let (rc, out) = run(&mut c);
    assert_eq!(rc, 1, "{out}");
    assert!(out.contains("REFUSE: bad signature: no pinned key verifies the manifest"), "{out}");

    // до подписи (job make-manifest): содержимое проверяется, подпись — нет
    let (rc, out) = verify(&["--unsigned", "--published-serial", "30"]);
    assert_eq!(rc, 0, "{out}");
    assert!(out.contains("OK (unsigned content) serial 31"), "{out}");
    let (rc, out) = verify(&["--unsigned", "--published-serial", "31"]);
    assert_eq!(rc, 1, "{out}");
    // уже опубликованный и просроченный: переносимые записи проверяются, срок — нет
    let late = (m.expires + 1).to_string();
    let (rc, out) = verify(&["--now", &late]);
    assert_eq!(rc, 1, "{out}");
    assert!(out.contains("REFUSE: manifest is already expired"), "{out}");
    let (rc, out) = verify(&["--now", &late, "--allow-expired", "--no-release-lint"]);
    assert_eq!(rc, 0, "{out}");
    assert!(out.contains("EXPIRED (allowed)"), "{out}");

    // правка после подписи
    let mut tampered = std::fs::read(&mf).unwrap();
    let i = tampered.iter().position(|&b| b == b'9').unwrap();
    tampered[i] = b'8';
    std::fs::write(&mf, &tampered).unwrap();
    let (rc, out) = verify(&["--published-serial", "30"]);
    assert_eq!(rc, 1, "{out}");
    assert!(out.contains("REFUSE: bad signature"), "{out}");
    std::fs::remove_dir_all(&d).unwrap();
}

#[test]
fn настоящий_опубликованный_манифест_62_проходит_правила_приложения_но_не_выпуска() {
    // Байты и подпись — ровно то, что прототип исследования выложил на dev-сервер (serial 62,
    // DEV-ключ). Перед переносом записей CI проверяет опубликованный манифест правилами
    // ПРИЛОЖЕНИЯ (--no-release-lint): у прототипа ещё нет macos_team_id и file_sha256,
    // а новый выпуск без них fs-verify не пропустит.
    let fx = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/fixtures/tools-manifest-62.json");
    let trust = concat!(env!("CARGO_MANIFEST_DIR"), "/../local/dev-trust.json");
    let now = "1792600000";
    let mut c = Command::new(env!("CARGO_BIN_EXE_fs-verify"));
    c.args(["--trust", trust, "--manifest", fx, "--now", now, "--no-release-lint"]);
    let (rc, out) = run(&mut c);
    assert_eq!(rc, 0, "{out}");
    assert!(out.contains("OK serial 62 (published 0), 2 entries, 1228 bytes"), "{out}");
    let mut c = Command::new(env!("CARGO_BIN_EXE_fs-verify"));
    c.args(["--trust", trust, "--manifest", fx, "--now", now]);
    let (rc, out) = run(&mut c);
    assert_eq!(rc, 1, "{out}");
    assert!(out.contains("REFUSE: deno 2.9.7 macos-aarch64: macOS deno must pin Developer ID team 2H4KBF436B"), "{out}");
    assert!(out.contains("REFUSE: ffmpeg 9.0.2-fs11 macos-aarch64: no file_sha256"), "{out}");
    // и повтор: опубликован 62 — новый обязан быть 63+
    let mut c = Command::new(env!("CARGO_BIN_EXE_fs-verify"));
    c.args(["--trust", trust, "--manifest", fx, "--now", now, "--no-release-lint", "--published-serial", "62"]);
    let (rc, out) = run(&mut c);
    assert_eq!(rc, 1, "{out}");
    assert!(out.contains("REFUSE: replayed or old manifest: serial 62 < 63"), "{out}");
}
