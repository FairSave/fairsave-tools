//! Подписанный манифест управляемых компонентов (ffmpeg + ffprobe, deno).
//!
//! Цепочка доверия — та же форма, что у yt-dlp (supply/ytdlp.rs), но корень свой:
//!   ключи minisign, вкомпилированные в приложение (ключ CI и офлайн-запасной)
//!     -> подпись над СЫРЫМИ байтами tools-manifest.json (проверяется ДО разбора)
//!       -> serial в подписанном комментарии (подпись не переставить на другой файл)
//!         -> пол serial (старый подписанный манифест не подсунуть повторно)
//!           -> точные размер и sha256 архива, URL только из белого списка
//!             -> проба бинарника с лицензионным шлюзом (supply/smoke.rs)
//!
//! Модуль самодостаточен (serde, serde_json, minisign-verify, thiserror) намеренно:
//! издатель (fairsave-tools, fs-verify) проверяет манифест копией этого файла, и
//! расхождение дало бы манифест, который CI пропустил, а приложения отвергли.
//!
//! Неизвестные поля serde пропускает: новый издатель не ломает старые приложения.

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

pub const FORMAT: &str = "fairsave-tools/1";

/// Манифест — килобайты; больше — отказ ДО разбора.
pub const MAX_MANIFEST: usize = 256 * 1024;

#[derive(Debug, thiserror::Error)]
pub enum ManifestError {
    #[error("manifest too large: {0} bytes")]
    TooLarge(usize),
    #[error("bad signature: {0}")]
    BadSignature(String),
    #[error("manifest json: {0}")]
    Json(#[from] serde_json::Error),
    #[error("unknown manifest format {0:?}")]
    Format(String),
    #[error("trusted comment {comment:?} doesn't match serial {serial}")]
    SerialMismatch { comment: String, serial: u64 },
    #[error("replayed or old manifest: serial {got} < {floor}")]
    Replay { got: u64, floor: u64 },
    #[error("pinned key doesn't decode: {0}")]
    Key(String),
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Manifest {
    pub format: String,
    /// Строго растёт с каждой публикацией. Ниже последнего принятого — не принимается.
    pub serial: u64,
    /// Unix-секунды.
    pub issued: u64,
    /// Unix-секунды. Просроченный манифест может посеять ПЕРВУЮ установку,
    /// но никогда не меняет существующую (иначе замороженный злоумышленником
    /// старый манифест откатывал бы всех на уязвимую версию).
    pub expires: u64,
    pub components: Vec<Entry>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Entry {
    /// "ffmpeg" | "deno"
    pub name: String,
    /// Какая версия должна стоять (желаемое состояние, а не «новее чем»):
    /// так издатель может откатить всех на прежнюю сборку.
    pub version: String,
    /// Что печатает сам бинарник («ffmpeg version 9.0.2…»): связывает подписанные
    /// метаданные с байтами.
    pub reports: String,
    /// "macos-aarch64" | "macos-x86_64" | "windows-x86_64" | "windows-aarch64"
    pub platform: String,
    /// Старое приложение пропускает запись и берёт следующую для того же имени.
    pub min_app: String,
    /// Самая старая ОС, на которой бинарник стартует (macOS: minos из LC_BUILD_VERSION;
    /// сборка без MACOSX_DEPLOYMENT_TARGET несёт версию ОС машины CI).
    #[serde(default)]
    pub min_os: Option<String>,
    pub archive: Archive,
    /// Байт после распаковки. Распаковка обрывается на 10 % сверху: zip-бомба
    /// не выест диск.
    pub unpacked_size: u64,
    /// Логическое имя -> путь внутри архива ("ffprobe" -> "bin/ffprobe").
    pub files: BTreeMap<String, String>,
    /// Путь внутри архива -> sha256 файла. Необязательно: архив закреплён и своим sha256.
    #[serde(default)]
    pub file_sha256: BTreeMap<String, String>,
    #[serde(default)]
    pub license: Option<String>,
    /// Где исходники (LGPL 2.1 §4: из того же места, что и бинарник).
    #[serde(default)]
    pub source: Option<String>,
    /// Только macOS: Developer ID, которым обязан быть подписан бинарник.
    #[serde(default)]
    pub macos_team_id: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Archive {
    /// По порядку; каждый обязан быть в белом списке.
    pub urls: Vec<String>,
    pub size: u64,
    pub sha256: String,
}

/// Чему верить: вкомпилированные ключи, пол serial и белый список URL.
#[derive(Debug, Clone)]
pub struct Trust {
    keys: Vec<minisign_verify::PublicKey>,
    /// Манифесты старше того, с которым вышло приложение, не принимаются даже
    /// при первом запуске.
    pub min_serial: u64,
    /// Префиксы URL (схема, хост и путь, на «/»). Украденного ключа подписи мало —
    /// нужен ещё доступ на запись к одному из этих мест.
    pub allowed_prefixes: Vec<String>,
}

impl Trust {
    /// `keys` — публичные ключи minisign в base64 («RWQ…», строка из .pub без комментария).
    pub fn new(keys: &[&str], min_serial: u64, allowed_prefixes: &[&str]) -> Result<Self, ManifestError> {
        let keys = keys
            .iter()
            .map(|k| minisign_verify::PublicKey::from_base64(k.trim()).map_err(|e| ManifestError::Key(e.to_string())))
            .collect::<Result<Vec<_>, _>>()?;
        Ok(Self { keys, min_serial, allowed_prefixes: allowed_prefixes.iter().map(|s| s.to_string()).collect() })
    }

    /// Строгая проверка без разбора URL: префикс из белого списка, после него — только
    /// безопасные символы, без «..», «%», «?», «@», «:» и пустых сегментов. Иначе
    /// `…/download/../../../чужой/репозиторий/…` после нормализации ушёл бы в чужой репозиторий.
    pub fn url_allowed(&self, url: &str) -> bool {
        self.allowed_prefixes.iter().any(|p| {
            p.ends_with('/')
                && url
                    .strip_prefix(p.as_str())
                    .map(|rest| !rest.is_empty() && rest.split('/').all(safe_url_segment))
                    .unwrap_or(false)
        })
    }
}

fn safe_url_segment(s: &str) -> bool {
    !s.is_empty()
        && s != "."
        && s != ".."
        && s.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-' | '+' | '~'))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Freshness {
    Fresh,
    /// Срок вышел: может посеять первую установку, существующую не меняет.
    Stale,
}

/// Подпись minisign над байтами любым из ключей. Возвращает подписанный комментарий.
pub fn verify_signature(bytes: &[u8], sig_text: &str, trust: &Trust) -> Result<String, ManifestError> {
    let sig = minisign_verify::Signature::decode(sig_text).map_err(|e| ManifestError::BadSignature(e.to_string()))?;
    for k in &trust.keys {
        // allow_legacy = false: только «ED» (prehashed), как подписывает minisign 0.7
        if k.verify(bytes, &sig, false).is_ok() {
            return Ok(sig.trusted_comment().to_owned());
        }
    }
    Err(ManifestError::BadSignature("no pinned key verifies the manifest".into()))
}

/// Сначала размер и подпись, затем разбор, формат и serial: байтам до подписи не верится ничего.
pub fn accept(
    bytes: &[u8],
    sig_text: &str,
    trust: &Trust,
    last_serial: u64,
    now: u64,
) -> Result<(Manifest, Freshness), ManifestError> {
    if bytes.len() > MAX_MANIFEST {
        return Err(ManifestError::TooLarge(bytes.len()));
    }
    let comment = verify_signature(bytes, sig_text, trust)?;
    let m: Manifest = serde_json::from_slice(bytes)?;
    if m.format != FORMAT {
        return Err(ManifestError::Format(m.format));
    }
    let want = format!("serial={}", m.serial);
    if !comment.split_whitespace().any(|w| w == want) {
        return Err(ManifestError::SerialMismatch { comment, serial: m.serial });
    }
    let floor = last_serial.max(trust.min_serial);
    if m.serial < floor {
        return Err(ManifestError::Replay { got: m.serial, floor });
    }
    let fresh = if now > m.expires { Freshness::Stale } else { Freshness::Fresh };
    Ok((m, fresh))
}

/// Платформа в именах манифеста: "macos-aarch64", "windows-x86_64".
pub fn current_platform() -> String {
    format!("{}-{}", std::env::consts::OS, std::env::consts::ARCH)
}

/// Числа через точку, недостающие части — нули: "0.2" <= "0.2.0" <= "0.10".
pub fn version_le(a: &str, b: &str) -> bool {
    let parse = |v: &str| -> Vec<u64> {
        v.split(['.', '-', '+'])
            .map(|p| p.chars().take_while(char::is_ascii_digit).collect::<String>().parse().unwrap_or(0))
            .collect()
    };
    let (mut x, mut y) = (parse(a), parse(b));
    let n = x.len().max(y.len());
    x.resize(n, 0);
    y.resize(n, 0);
    x <= y
}

/// Первая запись (порядок издателя = предпочтение) для этого имени и платформы,
/// которую тянет это приложение И эта ОС. ОС «0» (не узнали) — запись с min_os
/// пропускается: лучше не ставить, чем ставить то, что не запустится.
pub fn select<'a>(m: &'a Manifest, name: &str, platform: &str, app: &str, os: &str) -> Option<&'a Entry> {
    m.components.iter().find(|e| {
        e.name == name
            && e.platform == platform
            && version_le(&e.min_app, app)
            && e.min_os.as_deref().is_none_or(|min| os != "0" && version_le(min, os))
    })
}

/// Версия становится именем каталога: только безопасные символы, без «.» и «..».
pub fn safe_version(v: &str) -> bool {
    !v.is_empty()
        && v.len() <= 64
        && !v.starts_with('.')
        && v.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-' | '+'))
}

/// Путь внутри каталога версии: только обычные сегменты, без «..», корня и
/// префикса диска («C:», «\\?\»). `../../../bin/sh` в карте файлов отвергнут.
pub fn safe_relative(p: &str) -> bool {
    !p.is_empty()
        && !p.starts_with('/')
        && !p.contains('\\')
        && !p.contains(':')
        && p.split('/').all(|s| !s.is_empty() && s != "." && s != "..")
}

fn is_sha256_hex(s: &str) -> bool {
    s.len() == 64 && s.chars().all(|c| c.is_ascii_digit() || ('a'..='f').contains(&c))
}

/// Всё, что приложение проверяет в записи до того, как что-либо качать.
pub fn check_entry(e: &Entry, trust: &Trust) -> Result<(), String> {
    if !safe_version(&e.version) {
        return Err(format!("unsafe version {:?}", e.version));
    }
    if e.archive.urls.is_empty() {
        return Err("no archive url".into());
    }
    if let Some(u) = e.archive.urls.iter().find(|u| !trust.url_allowed(u)) {
        return Err(format!("url not on the allow-list: {u}"));
    }
    if !is_sha256_hex(&e.archive.sha256) {
        return Err("sha256 must be 64 lowercase hex chars".into());
    }
    if e.archive.size == 0 || e.unpacked_size == 0 {
        return Err("zero size".into());
    }
    if e.files.is_empty() {
        return Err("empty file map".into());
    }
    if let Some(p) = e.files.values().find(|p| !safe_relative(p)) {
        return Err(format!("file map escapes the install dir: {p:?}"));
    }
    for (p, h) in &e.file_sha256 {
        if !safe_relative(p) || !is_sha256_hex(h) {
            return Err(format!("bad file_sha256 entry {p:?}"));
        }
    }
    Ok(())
}

/// Ошибки публикации, которые приложение отвергло бы, — для CI издателя до загрузки
/// в релиз. Пусто — можно публиковать.
pub fn lint(m: &Manifest, trust: &Trust) -> Vec<String> {
    let mut p = Vec::new();
    let mut seen = std::collections::BTreeSet::new();
    if m.format != FORMAT {
        p.push(format!("format must be {FORMAT:?}"));
    }
    for e in &m.components {
        let id = format!("{} {} {}", e.name, e.version, e.platform);
        if !seen.insert((e.name.clone(), e.platform.clone(), e.min_app.clone(), e.min_os.clone())) {
            p.push(format!("{id}: duplicate (name, platform, min_app, min_os) - the later entry is unreachable"));
        }
        if let Err(why) = check_entry(e, trust) {
            p.push(format!("{id}: {why}"));
        }
        if e.platform.starts_with("macos") && e.min_os.is_none() {
            p.push(format!(
                "{id}: macOS entry without min_os (a build without MACOSX_DEPLOYMENT_TARGET carries the CI host's OS)"
            ));
        }
        if e.name == "ffmpeg" {
            if !(e.files.contains_key("ffmpeg") && e.files.contains_key("ffprobe")) {
                p.push(format!(
                    "{id}: ffmpeg entry must ship ffmpeg AND ffprobe (yt-dlp takes ffprobe from ffmpeg's dir)"
                ));
            }
            if e.license.as_deref() != Some("LGPL-2.1-or-later") && e.license.as_deref() != Some("LGPL-3.0-or-later") {
                p.push(format!("{id}: ffmpeg must be LGPL, got {:?}", e.license));
            }
            if e.source.is_none() {
                p.push(format!("{id}: LGPL 2.1 s.4 - the source must be offered from the same place: set `source`"));
            }
        }
        if e.name == "deno" && !e.files.contains_key("deno") {
            p.push(format!("{id}: deno entry must map the file \"deno\""));
        }
    }
    if m.expires <= m.issued {
        p.push("expires must be after issued".into());
    }
    p
}

#[cfg(test)]
pub(crate) mod testkit {
    //! Подписи, сделанные прямо в тесте: настоящий minisign 0.7 (как fs-sign
    //! издателя), ключи — одноразовые.
    use super::*;

    pub struct Signer {
        pk: minisign::PublicKey,
        sk: minisign::SecretKey,
    }

    impl Signer {
        pub fn new() -> Self {
            let kp = minisign::KeyPair::generate_unencrypted_keypair().expect("keypair");
            Self { pk: kp.pk, sk: kp.sk }
        }
        pub fn public_b64(&self) -> String {
            self.pk.to_base64()
        }
        pub fn sign(&self, bytes: &[u8], trusted_comment: &str) -> String {
            minisign::sign(
                Some(&self.pk),
                &self.sk,
                std::io::Cursor::new(bytes),
                Some(trusted_comment),
                Some("FairSave tools manifest signature"),
            )
            .expect("sign")
            .into_string()
        }
        pub fn trust(&self, min_serial: u64, allowed: &[&str]) -> Trust {
            Trust::new(&[&self.public_b64()], min_serial, allowed).unwrap()
        }
    }

    /// Подписать манифест так, как это делает CI: комментарий «fairsave-tools serial=N».
    pub fn signed(s: &Signer, m: &Manifest) -> (Vec<u8>, String) {
        let bytes = serde_json::to_vec_pretty(m).unwrap();
        let sig = s.sign(&bytes, &format!("fairsave-tools serial={}", m.serial));
        (bytes, sig)
    }

    pub fn entry(name: &str, version: &str, url: &str) -> Entry {
        let files: BTreeMap<String, String> = match name {
            "ffmpeg" => [("ffmpeg", "bin/ffmpeg"), ("ffprobe", "bin/ffprobe")]
                .into_iter()
                .map(|(a, b)| (a.to_owned(), b.to_owned()))
                .collect(),
            other => [(other.to_owned(), other.to_owned())].into_iter().collect(),
        };
        Entry {
            name: name.into(),
            version: version.into(),
            reports: version.split('-').next().unwrap_or(version).into(),
            platform: "macos-aarch64".into(),
            min_app: "0.1.0".into(),
            min_os: Some("11.0".into()),
            archive: Archive { urls: vec![url.into()], size: 10, sha256: "a".repeat(64) },
            unpacked_size: 10,
            files,
            file_sha256: BTreeMap::new(),
            license: Some(if name == "ffmpeg" { "LGPL-2.1-or-later" } else { "MIT" }.into()),
            source: (name == "ffmpeg").then(|| "http://127.0.0.1:8765/ffmpeg-9.0.2.tar.xz".to_owned()),
            macos_team_id: None,
        }
    }

    pub fn manifest(serial: u64, components: Vec<Entry>) -> Manifest {
        Manifest { format: FORMAT.into(), serial, issued: 1_792_509_557, expires: 1_802_877_557, components }
    }
}

#[cfg(test)]
mod tests {
    use super::testkit::*;
    use super::*;

    const DEV: &str = "http://127.0.0.1:8765/";
    const DENO_UPSTREAM: &str = "https://github.com/denoland/deno/releases/download/";
    /// Время «сейчас» внутри срока настоящего манифеста прототипа (serial 62).
    const NOW: u64 = 1_792_600_000;

    #[test]
    fn настоящий_манифест_прототипа_принимается_ключом_dev() {
        // Настоящие байты и подпись CI-прогона прототипа (serial 62, ключ dev)
        let bytes = include_bytes!("../tests/fixtures/tools-manifest-62.json");
        let sig = include_str!("../tests/fixtures/tools-manifest-62.json.minisig");
        let trust = Trust::new(&["RWQwHo4Zr4yDDsNmyDV5eZaBEiLyUcugcD3E7OjdD4ou30tvvab+CvnR"], 1, &[DEV, DENO_UPSTREAM])
            .unwrap();
        let (m, fresh) = accept(bytes, sig, &trust, 0, NOW).unwrap();
        assert_eq!(m.serial, 62);
        assert_eq!(fresh, Freshness::Fresh);
        let deno = select(&m, "deno", "macos-aarch64", "0.1.0", "27.0").unwrap();
        assert_eq!(deno.version, "2.9.7");
        assert_eq!(deno.archive.size, 38_469_316);
        assert!(check_entry(deno, &trust).is_ok());
        let ff = select(&m, "ffmpeg", "macos-aarch64", "0.1.0", "27.0").unwrap();
        assert_eq!(ff.files["ffprobe"], "bin/ffprobe");
        assert!(lint(&m, &trust).is_empty(), "{:?}", lint(&m, &trust));
        let mut bad = bytes.to_vec();
        bad[10] ^= 1;
        assert!(matches!(accept(&bad, sig, &trust, 0, NOW), Err(ManifestError::BadSignature(_))));
    }

    #[test]
    fn подпись_чужим_ключом_отвергается() {
        let ours = Signer::new();
        let theirs = Signer::new();
        let m = manifest(5, vec![entry("ffmpeg", "9.0.2-fs1", "http://127.0.0.1:8765/x.zip")]);
        let (bytes, sig) = signed(&theirs, &m);
        let err = accept(&bytes, &sig, &ours.trust(1, &[DEV]), 0, NOW).unwrap_err();
        assert!(matches!(err, ManifestError::BadSignature(_)), "{err}");
        // Второй вкомпилированный ключ (офлайн-запасной) — тоже корень доверия
        let both = Trust::new(&[&ours.public_b64(), &theirs.public_b64()], 1, &[DEV]).unwrap();
        assert!(accept(&bytes, &sig, &both, 0, NOW).is_ok());
    }

    #[test]
    fn повтор_старого_манифеста_отвергается() {
        let s = Signer::new();
        let (old, old_sig) = signed(&s, &manifest(20, vec![]));
        let t = s.trust(1, &[DEV]);
        let err = accept(&old, &old_sig, &t, 29, NOW).unwrap_err();
        assert!(matches!(err, ManifestError::Replay { got: 20, floor: 29 }), "{err}");
        // Пол из сборки приложения действует и при первом запуске
        let err = accept(&old, &old_sig, &s.trust(25, &[DEV]), 0, NOW).unwrap_err();
        assert!(matches!(err, ManifestError::Replay { got: 20, floor: 25 }), "{err}");
        // Тот же serial — тот же манифест, перечитанный заново: принимается
        assert!(accept(&old, &old_sig, &t, 20, NOW).is_ok());
    }

    #[test]
    fn подпись_не_переставить_на_другой_манифест() {
        let s = Signer::new();
        let bytes = serde_json::to_vec(&manifest(31, vec![])).unwrap();
        let sig = s.sign(&bytes, "fairsave-tools serial=99");
        let err = accept(&bytes, &sig, &s.trust(1, &[DEV]), 0, NOW).unwrap_err();
        assert!(matches!(err, ManifestError::SerialMismatch { serial: 31, .. }), "{err}");
        // serial=3 не совпадает с serial=31 как подстрока
        let sig = s.sign(&bytes, "fairsave-tools serial=3");
        assert!(accept(&bytes, &sig, &s.trust(1, &[DEV]), 0, NOW).is_err());
    }

    #[test]
    fn раздутый_манифест_отвергается_до_разбора() {
        let s = Signer::new();
        let big = vec![b' '; 300_000];
        let sig = s.sign(&big, "fairsave-tools serial=1");
        assert!(matches!(accept(&big, &sig, &s.trust(1, &[DEV]), 0, NOW), Err(ManifestError::TooLarge(300_000))));
    }

    #[test]
    fn чужой_формат_отвергается() {
        let s = Signer::new();
        let mut m = manifest(3, vec![]);
        m.format = "fairsave-tools/2".into();
        let (bytes, sig) = signed(&s, &m);
        assert!(matches!(accept(&bytes, &sig, &s.trust(1, &[DEV]), 0, NOW), Err(ManifestError::Format(_))));
        // Честная подпись не делает мусор манифестом
        let junk = b"{\"format\": \"fairsave-tools/1\", \"serial\": ";
        let sig = s.sign(junk, "fairsave-tools serial=1");
        assert!(matches!(accept(junk, &sig, &s.trust(1, &[DEV]), 0, NOW), Err(ManifestError::Json(_))));
    }

    #[test]
    fn просроченный_манифест_помечается() {
        let s = Signer::new();
        let mut m = manifest(3, vec![]);
        m.expires = NOW - 1;
        let (bytes, sig) = signed(&s, &m);
        assert_eq!(accept(&bytes, &sig, &s.trust(1, &[DEV]), 0, NOW).unwrap().1, Freshness::Stale);
        assert_eq!(
            accept(&bytes, &sig, &s.trust(1, &[DEV]), 0, NOW - 1).unwrap().1,
            Freshness::Fresh,
            "expires == now"
        );
    }

    #[test]
    fn url_только_из_белого_списка() {
        let t = Signer::new()
            .trust(1, &[DEV, DENO_UPSTREAM, "https://github.com/fairsave/fairsave-tools/releases/download/"]);
        assert!(t.url_allowed("http://127.0.0.1:8765/ffmpeg-9.0.2-fs11-static-macos-aarch64.zip"));
        assert!(
            t.url_allowed("https://github.com/denoland/deno/releases/download/v2.9.7/deno-aarch64-apple-darwin.zip")
        );
        assert!(!t.url_allowed("https://evil.example.com/ffmpeg.zip"));
        // Префикс как строка совпал бы, а после нормализации запрос ушёл бы в чужой репозиторий
        assert!(!t.url_allowed(
            "https://github.com/fairsave/fairsave-tools/releases/download/../../../evil/repo/releases/download/x.zip"
        ));
        assert!(!t.url_allowed("https://github.com/fairsave/fairsave-tools/releases/download/%2e%2e/x.zip"));
        assert!(!t.url_allowed("https://github.com/fairsave/fairsave-tools/releases/download/tools-1//x.zip"));
        assert!(!t.url_allowed("http://127.0.0.1:8765/x.zip?redirect=https://evil.example.com"));
        assert!(!t.url_allowed("http://127.0.0.1:8765@evil.example.com/x.zip"));
        assert!(!t.url_allowed("http://127.0.0.1:8765/"), "только префикс — это не файл");
        // Префикс без «/» на конце не годится: «…:8765» пропустил бы «…:87650»
        let loose = Signer::new().trust(1, &["http://127.0.0.1:8765"]);
        assert!(!loose.url_allowed("http://127.0.0.1:87650/x.zip"));
    }

    #[test]
    fn старое_приложение_получает_запись_которую_тянет() {
        let mut new = entry("ffmpeg", "9.0.2-fs1", DEV);
        new.min_app = "0.5.0".into();
        let old = entry("ffmpeg", "8.1.3-fs2", DEV);
        let m = manifest(3, vec![new, old]);
        assert_eq!(select(&m, "ffmpeg", "macos-aarch64", "0.6.0", "15.0").unwrap().version, "9.0.2-fs1");
        assert_eq!(select(&m, "ffmpeg", "macos-aarch64", "0.4.9", "15.0").unwrap().version, "8.1.3-fs2");
        assert!(select(&m, "ffmpeg", "windows-x86_64", "0.6.0", "15.0").is_none(), "чужая платформа");
    }

    #[test]
    fn старая_ос_получает_запись_которая_запустится() {
        // deno 2.9.7 собран с minos 12.0: macOS 11 его не получает
        let mut new = entry("deno", "2.9.7", DENO_UPSTREAM);
        new.min_os = Some("12.0".into());
        let mut old = entry("deno", "2.4.0", DENO_UPSTREAM);
        old.min_os = Some("11.0".into());
        let m = manifest(1, vec![new, old]);
        assert_eq!(select(&m, "deno", "macos-aarch64", "0.1.0", "27.0").unwrap().version, "2.9.7");
        assert_eq!(select(&m, "deno", "macos-aarch64", "0.1.0", "11.7.10").unwrap().version, "2.4.0");
        assert!(select(&m, "deno", "macos-aarch64", "0.1.0", "10.15.7").is_none());
        assert!(select(&m, "deno", "macos-aarch64", "0.1.0", "0").is_none(), "ОС неизвестна — не рискуем");
        let mut windows = entry("ffmpeg", "9.1-btbn20261130", DEV);
        (windows.platform, windows.min_os) = ("windows-x86_64".into(), None);
        assert!(select(&manifest(1, vec![windows]), "ffmpeg", "windows-x86_64", "0.1.0", "0").is_some(), "без min_os");
    }

    #[test]
    fn версии_сравниваются_числами() {
        assert!(version_le("0.2.0", "0.10.0"));
        assert!(version_le("0.2", "0.2.0"));
        assert!(!version_le("1.0.0", "0.9.9"));
        assert!(version_le("11.0", "11.7.10"));
        assert!(!version_le("12.0", "11.7.10"));
    }

    #[test]
    fn обход_каталога_в_карте_файлов_отвергается() {
        let t = Signer::new().trust(1, &[DEV]);
        let mut e = entry("ffmpeg", "9.0.2-fs1", "http://127.0.0.1:8765/x.zip");
        assert!(check_entry(&e, &t).is_ok());
        for evil in
            ["../../../bin/sh", "/bin/sh", "bin/../../x", "C:\\Windows\\x.exe", "bin\\..\\x", "./ffmpeg", "bin//ffmpeg"]
        {
            e.files.insert("ffmpeg".into(), evil.into());
            assert!(check_entry(&e, &t).is_err(), "{evil}");
        }
        // Версия — имя каталога: «..» и «/» в ней недопустимы
        let long = "9".repeat(65);
        for evil in ["..", "../x", "9.0/2", ".hidden", "", &long] {
            let mut e = entry("ffmpeg", "9.0.2-fs1", "http://127.0.0.1:8765/x.zip");
            e.version = evil.into();
            assert!(check_entry(&e, &t).is_err(), "{evil:?}");
        }
        let mut upper = entry("ffmpeg", "9.0.2-fs1", "http://127.0.0.1:8765/x.zip");
        upper.archive.sha256 = "A".repeat(64);
        assert!(check_entry(&upper, &t).is_err(), "сумма сравнивается строкой: только строчные");
    }

    #[test]
    fn ошибки_издателя_ловятся_до_публикации() {
        let t = Signer::new().trust(1, &[DEV]);
        let m = |c: Vec<Entry>| manifest(2, c);
        assert!(lint(&m(vec![entry("ffmpeg", "9.0.2-fs1", "http://127.0.0.1:8765/x.zip")]), &t).is_empty());
        let mut no_os = entry("ffmpeg", "9.0.2-fs1", "http://127.0.0.1:8765/x.zip");
        no_os.min_os = None;
        assert_eq!(lint(&m(vec![no_os]), &t).len(), 1, "min_os забыт");
        let mut gpl = entry("ffmpeg", "9.0.2-fs1", "http://127.0.0.1:8765/x.zip");
        gpl.license = Some("GPL-2.0-or-later".into());
        assert_eq!(lint(&m(vec![gpl]), &t).len(), 1, "GPL ffmpeg");
        let evil = entry("ffmpeg", "9.0.2-fs1", "https://evil.example.com/x.zip");
        assert_eq!(lint(&m(vec![evil]), &t).len(), 1, "url вне списка");
        let mut no_probe = entry("ffmpeg", "9.0.2-fs1", "http://127.0.0.1:8765/x.zip");
        no_probe.files.remove("ffprobe");
        assert_eq!(lint(&m(vec![no_probe]), &t).len(), 1, "без ffprobe");
    }
}
