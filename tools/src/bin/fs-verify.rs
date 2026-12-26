//! Проверка манифеста перед публикацией — кодом приложения (manifest.rs) и ключами, прибитыми в
//! нём (ci/trust.json), плюс правила выпуска (lint.rs).
//!
//!   fs-verify --trust ci/trust.json --manifest tools-manifest.json
//!             [--unsigned]                      подписи ещё нет: только содержимое
//!             [--published FILE]                опубликованный сейчас: serial обязан вырасти,
//!                                               компоненты — не пропасть и не подмениться
//!             [--release-prefix URL --assets-dir DIR]   файлы этого релиза на месте
//!             [--oldest-macos 12.3] [--now UNIX]
//!   fs-verify --trust ci/trust.json --manifest current.json --already-published
//!             подпись и правила приложения без сроков и правил выпуска: записи переносятся
//!
//! Код 0 — можно публиковать, 1 — отказ (строки REFUSE), 2 — ошибка вызова.

use fairsave_tools::lint::{self, Release};
use fairsave_tools::manifest::{self, Freshness, Manifest, Trust};
use fairsave_tools::{changes, sha256_bytes, trustfile};
use std::path::PathBuf;

#[derive(Default)]
struct Args {
    trust: PathBuf,
    manifest: PathBuf,
    unsigned: bool,
    already_published: bool,
    published: Option<PathBuf>,
    release_prefix: Option<String>,
    assets_dir: Option<PathBuf>,
    oldest_macos: Option<String>,
    now: u64,
}

fn parse() -> Result<Args, String> {
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_err(|e| e.to_string())?.as_secs();
    let mut a = Args { now, ..Args::default() };
    let mut it = std::env::args().skip(1);
    while let Some(k) = it.next() {
        let mut value = || it.next().ok_or(format!("{k}: a value is expected"));
        match k.as_str() {
            "--trust" => a.trust = value()?.into(),
            "--manifest" => a.manifest = value()?.into(),
            "--unsigned" => a.unsigned = true,
            "--already-published" => a.already_published = true,
            "--published" => a.published = Some(value()?.into()),
            "--release-prefix" => a.release_prefix = Some(value()?),
            "--assets-dir" => a.assets_dir = Some(value()?.into()),
            "--oldest-macos" => a.oldest_macos = Some(value()?),
            "--now" => a.now = value()?.parse().map_err(|_| "--now: unix seconds")?,
            _ => return Err(format!("unknown argument {k}")),
        }
    }
    if a.trust.as_os_str().is_empty() || a.manifest.as_os_str().is_empty() {
        return Err("--trust and --manifest are required".into());
    }
    if a.release_prefix.is_some() != a.assets_dir.is_some() {
        return Err("--release-prefix and --assets-dir go together".into());
    }
    Ok(a)
}

fn main() {
    let read = |a: &Args| -> Result<_, String> {
        let bytes = std::fs::read(&a.manifest).map_err(|e| format!("{}: {e}", a.manifest.display()))?;
        let sig = match a.unsigned {
            true => None,
            false => {
                let path = PathBuf::from(format!("{}.minisig", a.manifest.display()));
                Some(std::fs::read_to_string(&path).map_err(|e| format!("{}: {e}", path.display()))?)
            }
        };
        let published = match &a.published {
            None => None,
            Some(p) => {
                let text = std::fs::read(p).map_err(|e| format!("{}: {e}", p.display()))?;
                let m: Manifest = serde_json::from_slice(&text).map_err(|e| format!("{}: {e}", p.display()))?;
                Some(m)
            }
        };
        Ok((trustfile::load(&a.trust)?.0, bytes, sig, published))
    };
    let (a, (trust, bytes, sig, published)) = parse().and_then(|a| read(&a).map(|r| (a, r))).unwrap_or_else(|why| {
        eprintln!("fs-verify: {why}");
        std::process::exit(2);
    });
    match verify(&a, &trust, &bytes, sig.as_deref(), published.as_ref()) {
        Ok(report) => print!("{report}"),
        Err(problems) => {
            for p in problems {
                println!("REFUSE: {p}");
            }
            std::process::exit(1);
        }
    }
}

fn verify(
    a: &Args,
    trust: &Trust,
    bytes: &[u8],
    sig: Option<&str>,
    published: Option<&Manifest>,
) -> Result<String, Vec<String>> {
    // Опубликованный + 1: serial, который не вырос, отвергнет каждое приложение
    let floor = published.map_or(0, |m| m.serial + 1);
    let (m, fresh) = match sig {
        Some(sig) => manifest::accept(bytes, sig, trust, floor, a.now).map_err(|e| vec![e.to_string()])?,
        None => unsigned(bytes, trust, floor, a.now).map_err(|e| vec![e])?,
    };
    let mut problems = Vec::new();
    if a.already_published {
        problems.extend(manifest::lint(&m, trust));
    } else {
        problems.extend(lint::lint(&m, trust));
        if fresh != Freshness::Fresh {
            problems.push("the manifest is already expired".into());
        }
    }
    if let Some(was) = published {
        problems.extend(changes::lost(was, &m));
        problems.extend(changes::replaced(was, &m));
    }
    if let Some(oldest) = &a.oldest_macos {
        problems.extend(lint::too_new_for(&m, oldest));
    }
    if let (Some(prefix), Some(dir)) = (&a.release_prefix, &a.assets_dir) {
        problems.extend(lint::release_complete(&m, &Release { prefix: prefix.clone(), dir: dir.clone() }));
    }
    if !problems.is_empty() {
        return Err(problems);
    }
    let was = published.map_or("nothing to compare with".to_owned(), |p| format!("published {}", p.serial));
    let days = m.expires.saturating_sub(a.now) / 86400;
    let unsigned = if sig.is_some() { "" } else { " (not signed yet)" };
    Ok(format!(
        "OK{unsigned} serial {} ({was}), {} entries, valid {days} more days\nsha256 {}\n{}",
        m.serial,
        m.components.len(),
        sha256_bytes(bytes),
        if a.already_published { String::new() } else { changes::describe(published, &m) }
    ))
}

/// Всё, что проверил бы manifest::accept, кроме подписи: ошибка находится до запроса одобрения.
fn unsigned(bytes: &[u8], trust: &Trust, floor: u64, now: u64) -> Result<(Manifest, Freshness), String> {
    if bytes.len() > manifest::MAX_MANIFEST {
        return Err(format!("manifest too large: {} bytes", bytes.len()));
    }
    let m: Manifest = serde_json::from_slice(bytes).map_err(|e| format!("manifest json: {e}"))?;
    let floor = floor.max(trust.min_serial);
    if m.serial < floor {
        return Err(format!("replayed or old manifest: serial {} < {floor}", m.serial));
    }
    let fresh = if now > m.expires { Freshness::Stale } else { Freshness::Fresh };
    Ok((m, fresh))
}
