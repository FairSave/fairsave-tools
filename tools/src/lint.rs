//! Проверки издателя: всё, что можно сделать не так при сборке манифеста, ловится
//! ДО загрузки. Сначала — `manifest::lint` самого приложения (тот же код, которым
//! приложение решает, ставить ли запись), затем правила выпуска, которых у
//! приложения нет, потому что они про релиз, а не про одну запись.
//! Пустой список = можно публиковать.
//!
//! Источники правил (всё вживую в исследовании):
//!   * сборка без MACOSX_DEPLOYMENT_TARGET несёт minos хоста — 27.0 на этой машине;
//!   * LGPL 2.1 §4: исходники «из того же места», что и бинарник — значит, в том же
//!     релизе лежат архив FFmpeg + .asc, исходники библиотек, скрипты сборки,
//!     строка configure и changes.diff;
//!   * serial, который не растёт, отвергнет каждое приложение (replay) — это
//!     проверяет fs-verify через manifest::accept.

use crate::manifest::{self, version_le, Manifest, Trust};
use std::path::{Path, PathBuf};

/// Developer ID команды Deno Land Inc. (codesign, вживую; приложение прибивает её же
/// в managed.rs::DENO_TEAM_ID): у macOS-записей deno обязана стоять именно она.
pub const DENO_TEAM_ID: &str = "2H4KBF436B";

#[derive(Debug, Default, Clone)]
pub struct Policy {
    /// Верхняя граница min_os у macOS-записей (приложение требует 12.0 из-за deno).
    pub max_macos_min_os: Option<String>,
    /// Префикс URL ассетов ЭТОГО релиза (…/releases/download/tools-<serial>/).
    pub release_prefix: Option<String>,
    /// Каталог с ассетами релиза, собранными к загрузке.
    pub assets_dir: Option<PathBuf>,
}

/// Ошибки содержимого: правила приложения (manifest::lint) + правила выпуска.
pub fn lint(m: &Manifest, trust: &Trust) -> Vec<String> {
    let mut p = manifest::lint(m, trust);
    for e in &m.components {
        let id = format!("{} {} {}", e.name, e.version, e.platform);
        if !crate::PLATFORMS.contains(&e.platform.as_str()) {
            p.push(format!("{id}: unknown platform (the app names them {:?})", crate::PLATFORMS));
        }
        // Приложение сравнивает ПЕРВОЕ слово после «ffmpeg version »: reports с
        // пробелом не совпадёт никогда, и запись упадёт на smoke-тесте у всех.
        if e.reports.is_empty() || e.reports.chars().any(char::is_whitespace) {
            p.push(format!("{id}: reports {:?} must be one word (the app compares the first token of `-version`)", e.reports));
        }
        match e.name.as_str() {
            "ffmpeg" => {
                if e.file_sha256.is_empty() {
                    p.push(format!("{id}: no file_sha256 (D7: every unpacked binary is verified)"));
                }
            }
            "deno" => {
                if e.license.as_deref() != Some("MIT") {
                    p.push(format!("{id}: deno license must be MIT, got {:?}", e.license));
                }
                if e.platform.starts_with("macos") && e.macos_team_id.as_deref() != Some(DENO_TEAM_ID) {
                    p.push(format!("{id}: macOS deno must pin Developer ID team {DENO_TEAM_ID}"));
                }
            }
            other => p.push(format!("{id}: unknown component {other:?} (the app manages ffmpeg and deno)")),
        }
        if let Some(f) = e.files.values().find(|f| !e.file_sha256.is_empty() && !e.file_sha256.contains_key(*f)) {
            p.push(format!("{id}: file_sha256 does not cover {f} from the file map"));
        }
    }
    p
}

/// Политика выпуска: потолок min_os и полнота релиза (архивы и LGPL-пакет на месте).
pub fn lint_policy(m: &Manifest, policy: &Policy) -> Vec<String> {
    let mut p = Vec::new();
    if let Some(floor) = &policy.max_macos_min_os {
        for e in m.components.iter().filter(|e| e.platform.starts_with("macos")) {
            if let Some(v) = &e.min_os {
                if !version_le(v, floor) {
                    p.push(format!(
                        "{} {} {}: min_os {v} is above the policy {floor} - MACOSX_DEPLOYMENT_TARGET forgotten?",
                        e.name, e.version, e.platform
                    ));
                }
            }
        }
    }
    let (Some(prefix), Some(dir)) = (&policy.release_prefix, &policy.assets_dir) else {
        return p;
    };
    for e in &m.components {
        let id = format!("{} {} {}", e.name, e.version, e.platform);
        for u in e.archive.urls.iter().filter(|u| u.starts_with(prefix.as_str())) {
            let f = dir.join(&u[prefix.len()..]);
            match std::fs::metadata(&f) {
                Err(_) => p.push(format!("{id}: {u} points into this release, but {} is not among the assets", f.display())),
                Ok(md) if md.len() != e.archive.size => {
                    p.push(format!("{id}: asset {} is {} bytes, the manifest says {}", f.display(), md.len(), e.archive.size))
                }
                Ok(_) => match crate::sha256_file(&f) {
                    Ok(h) if h == e.archive.sha256 => {}
                    Ok(h) => p.push(format!("{id}: asset {} sha256 {h}, the manifest says {}", f.display(), e.archive.sha256)),
                    Err(err) => p.push(format!("{id}: can't read {}: {err}", f.display())),
                },
            }
            // Новая сборка ffmpeg в этом релизе: рядом обязан лежать весь LGPL-пакет.
            if e.name == "ffmpeg" {
                p.extend(lgpl_package_problems(&id, e.source.as_deref(), prefix, dir, &f));
            }
        }
    }
    p
}

/// LGPL 2.1 §4 + чек-лист ffmpeg.org/legal.html: исходник FFmpeg и его подпись,
/// исходники библиотек из BUILDINFO.json архива (с теми же sha256), скрипты
/// сборки, строка configure и changes.diff — в том же релизе, что и бинарник.
fn lgpl_package_problems(id: &str, source: Option<&str>, prefix: &str, dir: &Path, zip_path: &Path) -> Vec<String> {
    let mut p = Vec::new();
    let Some(src) = source else { return p };
    let Some(src_file) = src.strip_prefix(prefix) else {
        p.push(format!("{id}: source {src} is not in this release (LGPL: the source must come from the same place)"));
        return p;
    };
    for f in [src_file.to_string(), format!("{src_file}.asc"), "changes.diff".to_string(), "SOURCES.md".to_string()] {
        if !dir.join(&f).is_file() {
            p.push(format!("{id}: LGPL package incomplete: {f} missing"));
        }
    }
    let scripts = std::fs::read_dir(dir)
        .map(|rd| rd.flatten().any(|d| d.file_name().to_string_lossy().starts_with("fairsave-tools-build-scripts-")))
        .unwrap_or(false);
    if !scripts {
        p.push(format!(
            "{id}: LGPL package incomplete: fairsave-tools-build-scripts-*.tar.gz missing (LGPL 2.1 s.0: the scripts used to control compilation)"
        ));
    }
    match read_buildinfo(zip_path) {
        Err(err) => p.push(format!("{id}: can't read BUILDINFO.json from {}: {err}", zip_path.display())),
        Ok(bi) => {
            if bi.get("configure").and_then(|c| c.as_str()).is_none_or(str::is_empty) {
                p.push(format!("{id}: BUILDINFO.json has no configure line"));
            }
            let version = bi.get("version").and_then(|v| v.as_str()).unwrap_or("");
            let platform = bi.get("platform").and_then(|v| v.as_str()).unwrap_or("");
            for f in [format!("configure-{version}-{platform}.txt"), format!("BUILDINFO-{version}-{platform}.json")] {
                if !dir.join(&f).is_file() {
                    p.push(format!("{id}: LGPL package incomplete: {f} missing"));
                }
            }
            let tarball = bi.pointer("/source/file").and_then(|v| v.as_str()).unwrap_or("");
            let want = bi.pointer("/source/sha256").and_then(|v| v.as_str()).unwrap_or("");
            if tarball != src_file {
                p.push(format!("{id}: BUILDINFO says the source is {tarball:?}, the manifest says {src_file:?}"));
            } else if let Ok(h) = crate::sha256_file(&dir.join(tarball)) {
                if h != want {
                    p.push(format!("{id}: {tarball}: sha256 {h}, BUILDINFO says {want} (the source must correspond exactly)"));
                }
            }
            for t in bi.get("third_party").and_then(|t| t.as_array()).into_iter().flatten() {
                let f = t.get("source_file").and_then(|v| v.as_str()).unwrap_or("");
                let want = t.get("sha256").and_then(|v| v.as_str()).unwrap_or("");
                match crate::sha256_file(&dir.join(f)) {
                    Ok(h) if h == want => {}
                    Ok(h) => p.push(format!("{id}: library source {f}: sha256 {h}, BUILDINFO says {want}")),
                    Err(_) => p.push(format!("{id}: LGPL package incomplete: library source {f} missing")),
                }
            }
        }
    }
    p
}

fn read_buildinfo(zip_path: &Path) -> Result<serde_json::Value, String> {
    let f = std::fs::File::open(zip_path).map_err(|e| e.to_string())?;
    let mut z = zip::ZipArchive::new(f).map_err(|e| e.to_string())?;
    let entry = z.by_name("BUILDINFO.json").map_err(|e| e.to_string())?;
    serde_json::from_reader(entry).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::manifest::{Archive, Entry, FORMAT};

    fn trust() -> Trust {
        Trust::new(
            &["RWQwHo4Zr4yDDsNmyDV5eZaBEiLyUcugcD3E7OjdD4ou30tvvab+CvnR"],
            1,
            &["http://127.0.0.1:8765/", "https://github.com/BtbN/FFmpeg-Builds/releases/download/"],
        )
        .unwrap()
    }

    fn ff(platform: &str, min_os: Option<&str>, license: &str) -> Entry {
        Entry {
            name: "ffmpeg".into(),
            version: "9.0.2-fs1".into(),
            reports: "9.0.2-fs1".into(),
            platform: platform.into(),
            min_app: "0.1.0".into(),
            min_os: min_os.map(str::to_owned),
            archive: Archive { urls: vec!["http://127.0.0.1:8765/x.zip".into()], size: 1, sha256: "a".repeat(64) },
            unpacked_size: 1,
            files: [("ffmpeg".to_string(), "bin/ffmpeg".to_string()), ("ffprobe".to_string(), "bin/ffprobe".to_string())].into(),
            file_sha256: [("bin/ffmpeg".to_string(), "b".repeat(64)), ("bin/ffprobe".to_string(), "c".repeat(64))].into(),
            license: Some(license.into()),
            source: Some("http://127.0.0.1:8765/ffmpeg-9.0.2.tar.xz".into()),
            macos_team_id: None,
        }
    }

    fn m(c: Vec<Entry>) -> Manifest {
        Manifest { format: FORMAT.into(), serial: 2, issued: 1, expires: 2, components: c }
    }

    #[test]
    fn ошибки_издателя_ловятся_до_загрузки() {
        let t = trust();
        assert!(lint(&m(vec![ff("macos-aarch64", Some("11.0"), "LGPL-2.1-or-later")]), &t).is_empty());
        assert!(lint(&m(vec![ff("windows-x86_64", None, "LGPL-3.0-or-later")]), &t).is_empty(), "BtbN: LGPL 3+");
        // правила самого приложения (manifest::lint) — по одному сообщению на ошибку
        assert_eq!(lint(&m(vec![ff("macos-aarch64", None, "LGPL-2.1-or-later")]), &t).len(), 1, "нет min_os");
        assert_eq!(lint(&m(vec![ff("windows-x86_64", None, "GPL-2.0-or-later")]), &t).len(), 1, "GPL ffmpeg");
        let mut evil = ff("windows-x86_64", None, "LGPL-2.1-or-later");
        evil.archive.urls = vec!["https://evil.example.com/x.zip".into()];
        assert_eq!(lint(&m(vec![evil]), &t).len(), 1, "url вне списка");
        let mut nosrc = ff("windows-x86_64", None, "LGPL-2.1-or-later");
        nosrc.source = None;
        assert_eq!(lint(&m(vec![nosrc]), &t).len(), 1, "нет source");
        let twice = vec![ff("macos-aarch64", Some("11.0"), "LGPL-2.1-or-later"), ff("macos-aarch64", Some("11.0"), "LGPL-2.1-or-later")];
        assert_eq!(lint(&m(twice), &t).len(), 1, "дубликат");
        // правила выпуска
        let mut noprobe = ff("windows-x86_64", None, "LGPL-2.1-or-later");
        noprobe.files.remove("ffprobe");
        let problems = lint(&m(vec![noprobe]), &t);
        assert_eq!(problems.len(), 1, "без ffprobe: {problems:?}");
        let mut nosums = ff("windows-x86_64", None, "LGPL-2.1-or-later");
        nosums.file_sha256.clear();
        assert_eq!(lint(&m(vec![nosums]), &t).len(), 1, "без file_sha256");
        let mut gap = ff("windows-x86_64", None, "LGPL-2.1-or-later");
        gap.file_sha256.remove("bin/ffprobe");
        assert_eq!(lint(&m(vec![gap]), &t).len(), 1, "file_sha256 не покрывает ffprobe");
        let mut spaced = ff("windows-x86_64", None, "LGPL-2.1-or-later");
        spaced.reports = "9.0.2 fs1".into();
        assert_eq!(lint(&m(vec![spaced]), &t).len(), 1, "reports из двух слов");
        let mut alien = ff("linux-x86_64", None, "LGPL-2.1-or-later");
        alien.platform = "linux-x86_64".into();
        assert_eq!(lint(&m(vec![alien]), &t).len(), 1, "чужая платформа");
        let mut deno = ff("macos-aarch64", Some("12.0"), "MIT");
        deno.name = "deno".into();
        deno.files = [("deno".to_string(), "deno".to_string())].into();
        deno.file_sha256 = [("deno".to_string(), "d".repeat(64))].into();
        assert_eq!(lint(&m(vec![deno.clone()]), &t).len(), 1, "deno без прибитой команды Developer ID");
        deno.macos_team_id = Some(DENO_TEAM_ID.into());
        assert!(lint(&m(vec![deno]), &t).is_empty());
    }

    #[test]
    fn политика_ловит_забытый_deployment_target() {
        let mut e = ff("macos-aarch64", Some("27.0"), "LGPL-2.1-or-later");
        let pol = Policy { max_macos_min_os: Some("12.0".into()), ..Policy::default() };
        assert_eq!(lint_policy(&m(vec![e.clone()]), &pol).len(), 1);
        e.min_os = Some("11.0".into());
        assert!(lint_policy(&m(vec![e]), &pol).is_empty());
    }
}
