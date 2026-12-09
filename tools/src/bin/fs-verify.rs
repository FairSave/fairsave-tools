//! Самопроверка издателя перед публикацией — кодом приложения (manifest.rs,
//! байт-в-байт копия) и ключами, прибитыми в приложении (ci/trust.json = tools_config.rs):
//!
//!   fs-verify --trust ci/trust.json --manifest release/tools-manifest.json
//!             [--sig FILE]                         по умолчанию <manifest>.minisig
//!             [--unsigned]                         подписи ещё нет: только содержимое (до одобрения)
//!             [--published-manifest FILE | --published-serial N]
//!             [--max-macos-min-os 12.0]
//!             [--release-prefix URL --assets-dir DIR]
//!             [--allow-expired] [--no-release-lint] [--now UNIX]
//!
//! Код 0 — только если: подпись сходится с прибитым ключом, trusted comment
//! повторяет serial, serial СТРОГО больше опубликованного (иначе каждое приложение
//! отвергнет его как replay), манифест не просрочен, `manifest::lint` приложения
//! пуст, политика выпуска соблюдена (min_os, LGPL-пакет, архивы этого релиза на месте
//! с теми же размером и sha256). Код 1 — отказ (строки REFUSE), 2 — ошибка вызова.
//!
//! Проверка уже опубликованного манифеста (его записи переносятся в новый):
//!   fs-verify --trust ci/trust.json --manifest current.json --allow-expired --no-release-lint
use fairsave_tools::lint::{lint, lint_policy, Policy};
use fairsave_tools::manifest::{self, accept, select, Freshness, Manifest};
use fairsave_tools::{trustfile, PLATFORMS};
use std::path::PathBuf;

fn die(msg: &str) -> ! {
    eprintln!("fs-verify: {msg}");
    std::process::exit(2);
}

fn refuse(msg: &str) -> ! {
    println!("REFUSE: {msg}");
    std::process::exit(1);
}

fn now() -> u64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

struct Args {
    trust: PathBuf,
    manifest: PathBuf,
    sig: Option<PathBuf>,
    unsigned: bool,
    published_serial: Option<u64>,
    published_manifest: Option<PathBuf>,
    policy: Policy,
    allow_expired: bool,
    release_lint: bool,
    now: u64,
}

fn parse() -> Args {
    let raw: Vec<String> = std::env::args().skip(1).collect();
    let mut a = Args {
        trust: PathBuf::new(),
        manifest: PathBuf::new(),
        sig: None,
        unsigned: false,
        published_serial: None,
        published_manifest: None,
        policy: Policy::default(),
        allow_expired: false,
        release_lint: true,
        now: now(),
    };
    let mut it = raw.iter();
    while let Some(k) = it.next() {
        let mut v = || it.next().cloned().unwrap_or_else(|| die(&format!("{k}: value expected")));
        match k.as_str() {
            "--trust" => a.trust = v().into(),
            "--manifest" => a.manifest = v().into(),
            "--sig" => a.sig = Some(v().into()),
            "--unsigned" => a.unsigned = true,
            "--published-serial" => a.published_serial = Some(v().parse().unwrap_or_else(|_| die("--published-serial: number"))),
            "--published-manifest" => a.published_manifest = Some(v().into()),
            "--max-macos-min-os" => a.policy.max_macos_min_os = Some(v()),
            "--release-prefix" => a.policy.release_prefix = Some(v()),
            "--assets-dir" => a.policy.assets_dir = Some(v().into()),
            "--allow-expired" => a.allow_expired = true,
            "--no-release-lint" => a.release_lint = false,
            "--now" => a.now = v().parse().unwrap_or_else(|_| die("--now: unix seconds")),
            other => die(&format!("unknown argument {other} (see the header of fs-verify.rs)")),
        }
    }
    if a.trust.as_os_str().is_empty() || a.manifest.as_os_str().is_empty() {
        die("--trust and --manifest are required");
    }
    if a.policy.release_prefix.is_some() != a.policy.assets_dir.is_some() {
        die("--release-prefix and --assets-dir go together");
    }
    if a.unsigned && a.sig.is_some() {
        die("--unsigned and --sig exclude each other");
    }
    a
}

/// Опубликованный сейчас манифест (то, что держат пользователи). Пустой или
/// отсутствующий файл = ещё ничего не публиковалось. `{}` — тоже: ровно его job
/// `plan` кладёт в current.json на первом выпуске (`echo '{}' > current.json`).
/// Раньше `{}` разбирался как Manifest, fs-verify падал с кодом 2 («missing field
/// `format`»), и первый выпуск не публиковался никогда (ревью r1). Любой другой
/// JSON обязан быть манифестом — «почти пустое» за первый выпуск не сойдёт.
fn published(a: &Args) -> (u64, Option<Manifest>) {
    if let Some(s) = a.published_serial {
        return (s, None);
    }
    let Some(p) = &a.published_manifest else { return (0, None) };
    match std::fs::read(p) {
        Ok(b) if !b.iter().all(u8::is_ascii_whitespace) => {
            let v: serde_json::Value = serde_json::from_slice(&b).unwrap_or_else(|e| die(&format!("{}: {e}", p.display())));
            if v.as_object().is_some_and(|o| o.is_empty()) {
                return (0, None);
            }
            let m: Manifest = serde_json::from_value(v).unwrap_or_else(|e| die(&format!("{}: {e}", p.display())));
            (m.serial, Some(m))
        }
        _ => (0, None),
    }
}

fn main() {
    let a = parse();
    let (trust, _tf) = trustfile::load(&a.trust).unwrap_or_else(|e| refuse(&e));
    let bytes = std::fs::read(&a.manifest).unwrap_or_else(|e| die(&format!("{}: {e}", a.manifest.display())));
    let (pub_serial, pub_manifest) = published(&a);
    let known = a.published_serial.is_some() || pub_manifest.is_some();
    // Порог = опубликованный + 1: публикация, не поднявшая serial, отвергнута каждым приложением.
    let floor = if known { pub_serial + 1 } else { 0 };
    let (m, fresh) = if a.unsigned {
        // До подписи (job make-manifest): та же проверка размера/формата/serial, что
        // в accept(), кроме самой подписи — ошибка находится ДО запроса одобрения владельца.
        if bytes.len() > manifest::MAX_MANIFEST {
            refuse(&format!("manifest too large: {} bytes (the app refuses above {})", bytes.len(), manifest::MAX_MANIFEST));
        }
        let m: Manifest = serde_json::from_slice(&bytes).unwrap_or_else(|e| refuse(&format!("manifest json: {e}")));
        if m.format != manifest::FORMAT {
            refuse(&format!("unknown manifest format {:?}", m.format));
        }
        let floor = floor.max(trust.min_serial);
        if m.serial < floor {
            refuse(&format!("replayed or old manifest: serial {} < {floor}", m.serial));
        }
        let fresh = if a.now > m.expires { Freshness::Stale } else { Freshness::Fresh };
        (m, fresh)
    } else {
        let sig_path = a.sig.clone().unwrap_or_else(|| PathBuf::from(format!("{}.minisig", a.manifest.display())));
        let sig = std::fs::read_to_string(&sig_path).unwrap_or_else(|e| die(&format!("{}: {e}", sig_path.display())));
        accept(&bytes, &sig, &trust, floor, a.now).unwrap_or_else(|e| refuse(&e.to_string()))
    };
    let mut problems = if a.release_lint { lint(&m, &trust) } else { manifest::lint(&m, &trust) };
    if a.release_lint {
        problems.extend(lint_policy(&m, &a.policy));
    }
    if fresh != Freshness::Fresh && !a.allow_expired {
        problems.push("manifest is already expired".into());
    }
    for p in &problems {
        println!("REFUSE: {p}");
    }
    if !problems.is_empty() {
        std::process::exit(1);
    }
    // Что получит каждая платформа (самое новое приложение, современная ОС) —
    // и предупреждение, если платформа потеряла компонент по сравнению с опубликованным.
    let app = "999.0.0";
    let os = "99.0";
    for name in ["ffmpeg", "deno"] {
        for plat in PLATFORMS {
            let now_e = select(&m, name, plat, app, os);
            let was = pub_manifest.as_ref().and_then(|pm| select(pm, name, plat, app, os));
            if now_e.is_none() && was.is_some() {
                println!("WARNING: {plat} loses {name} (was {} in serial {pub_serial})", was.map(|e| e.version.as_str()).unwrap_or(""));
            }
        }
    }
    let days = m.expires.saturating_sub(a.now) / 86400;
    println!(
        "OK{} serial {} (published {pub_serial}), {} entries, {} bytes, {}",
        if a.unsigned { " (unsigned content)" } else { "" },
        m.serial,
        m.components.len(),
        bytes.len(),
        if fresh == Freshness::Fresh { format!("valid {days} more days") } else { "EXPIRED (allowed)".to_string() }
    );
    for e in &m.components {
        println!(
            "  {:<7} {:<30} {:<16} min_app {:<6} min_os {:<5} {:>10} B  {}",
            e.name,
            e.version,
            e.platform,
            e.min_app,
            e.min_os.as_deref().unwrap_or("-"),
            e.archive.size,
            e.archive.urls.first().map(String::as_str).unwrap_or("")
        );
    }
}
