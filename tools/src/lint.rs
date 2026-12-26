//! Правила выпуска поверх `manifest::lint` приложения: что про релиз, а не про одну запись.
//! Пустой список — можно публиковать.

use crate::manifest::{self, select, version_le, Entry, Manifest, Trust};
use serde_json::Value;
use std::path::{Path, PathBuf};

/// Developer ID команды Deno Land Inc.: ту же приложение прибивает в supply/managed.rs.
pub const DENO_TEAM_ID: &str = "2H4KBF436B";
const DENO_RELEASES: &str = "https://github.com/denoland/deno/releases/download/";

/// Каталог с файлами релиза и адрес, под которым они окажутся (…/releases/download/tools-<serial>/).
#[derive(Debug, Clone)]
pub struct Release {
    pub prefix: String,
    pub dir: PathBuf,
}

pub fn id(e: &Entry) -> String {
    format!("{} {} {}", e.name, e.version, e.platform)
}

/// Чьи релизы вправе отдавать компонент. Белый список приложения один на все компоненты: запись
/// ffmpeg с адресом deno он пропустит.
fn homes(e: &Entry) -> &'static [&'static str] {
    match (e.name.as_str(), e.platform.starts_with("windows")) {
        ("ffmpeg", false) => &["FairSave/fairsave-tools"],
        ("ffmpeg", true) => &["FFmpeg-Builds/FFmpeg-Builds", "BtbN/FFmpeg-Builds"],
        ("deno", _) => &["denoland/deno"],
        _ => &[],
    }
}

fn at_home(e: &Entry, url: &str) -> bool {
    // Адрес локального издателя пропускает только dev-trust.json
    url.starts_with("http://127.0.0.1:")
        || homes(e).iter().any(|repo| url.starts_with(&format!("https://github.com/{repo}/releases/download/")))
}

/// «12.3», «0.1.0».
fn is_number(v: &str) -> bool {
    v.split('.').all(|part| !part.is_empty() && part.chars().all(|c| c.is_ascii_digit()))
}

pub fn lint(m: &Manifest, trust: &Trust) -> Vec<String> {
    let mut p = manifest::lint(m, trust);
    for e in &m.components {
        let id = id(e);
        if !crate::PLATFORMS.contains(&e.platform.as_str()) {
            p.push(format!("{id}: unknown platform"));
        }
        // Приложение сравнивает первое слово после «ffmpeg version »
        if e.reports.is_empty() || e.reports.contains(char::is_whitespace) {
            p.push(format!("{id}: reports {:?} must be one word", e.reports));
        }
        // Это владелец читает перед одобрением: перевод строки внутри дорисовал бы ему чужую
        if !is_number(&e.min_app) || !e.min_os.as_deref().is_none_or(is_number) {
            p.push(format!("{id}: min_app {:?} and min_os {:?} must be numbers", e.min_app, e.min_os));
        }
        if let Some(s) = e.source.as_deref().filter(|s| !s.chars().all(|c| c.is_ascii_graphic())) {
            p.push(format!("{id}: source {s:?} must be one address"));
        }
        for u in e.archive.urls.iter().filter(|u| trust.url_allowed(u) && !at_home(e, u)) {
            p.push(format!("{id}: {u} is not where {} comes from", e.name));
        }
        if let Some(f) = e.files.values().find(|f| !e.file_sha256.contains_key(*f)) {
            p.push(format!("{id}: file_sha256 does not cover {f}"));
        }
        match e.name.as_str() {
            "ffmpeg" => {}
            "deno" => {
                let folder = format!("v{}/", e.version);
                let other = |u: &&String| u.strip_prefix(DENO_RELEASES).is_some_and(|rest| !rest.starts_with(&folder));
                if let Some(u) = e.archive.urls.iter().find(other) {
                    p.push(format!("{id}: {u} is another version"));
                }
                if e.reports != e.version {
                    p.push(format!("{id}: deno reports its own version, not {}", e.reports));
                }
                if e.license.as_deref() != Some("MIT") {
                    p.push(format!("{id}: deno license must be MIT, got {:?}", e.license));
                }
                if e.platform.starts_with("macos") && e.macos_team_id.as_deref() != Some(DENO_TEAM_ID) {
                    p.push(format!("{id}: macOS deno must pin Developer ID team {DENO_TEAM_ID}"));
                }
            }
            _ => p.push(format!("{id}: unknown component")),
        }
    }
    p
}

/// На самой старой macOS приложения обязано найтись что запустить: чужому deno новее хватит запасной
/// записи, а нашей ffmpeg — нет. Её min_os выше — это забытый MACOSX_DEPLOYMENT_TARGET.
pub fn too_new_for(m: &Manifest, oldest: &str) -> Vec<String> {
    let starts = |e: &Entry| e.min_os.as_deref().is_none_or(|v| version_le(v, oldest));
    let spare = |e: &Entry| e.name != "ffmpeg" && select(m, &e.name, &e.platform, "999.0.0", oldest).is_some();
    let macos = m.components.iter().filter(|e| e.platform.starts_with("macos"));
    macos
        .filter(|e| !starts(e) && !spare(e))
        .map(|e| format!("{}: min_os {}, the app runs on {oldest}", id(e), e.min_os.as_deref().unwrap_or_default()))
        .collect()
}

/// Архивы этого релиза лежат в каталоге с теми же размером и суммой, а рядом с каждой своей
/// сборкой ffmpeg — всё, чего требует LGPL.
pub fn release_complete(m: &Manifest, release: &Release) -> Vec<String> {
    let mut p = Vec::new();
    for e in &m.components {
        for file in e.archive.urls.iter().filter_map(|u| u.strip_prefix(release.prefix.as_str())) {
            let path = release.dir.join(file);
            let found = std::fs::metadata(&path).and_then(|md| Ok((md.len(), crate::sha256_file(&path)?)));
            match found {
                Ok((size, sum)) if size == e.archive.size && sum == e.archive.sha256 => {}
                Ok((size, sum)) => {
                    p.push(format!("{}: {file} is {size} bytes, sha256 {sum}: not as in the manifest", id(e)))
                }
                Err(err) => p.push(format!("{}: {file}: {err}", id(e))),
            }
            if e.name == "ffmpeg" {
                p.extend(lgpl_package(e, release, &path).into_iter().map(|why| format!("{}: {why}", id(e))));
            }
        }
    }
    p
}

/// LGPL 2.1 §4 и §0: исходник FFmpeg с подписью, исходники библиотек, скрипты сборки, строка
/// configure и правки — в том же релизе, что и бинарник, и ровно те, из которых он собран.
fn lgpl_package(e: &Entry, release: &Release, archive: &Path) -> Vec<String> {
    let Some(source) = e.source.as_deref().and_then(|s| s.strip_prefix(release.prefix.as_str())) else {
        return vec![format!("the source {:?} is not in this release", e.source)];
    };
    let info = match read_buildinfo(archive) {
        Ok(info) => info,
        Err(why) => return vec![format!("BUILDINFO.json: {why}")],
    };
    let text = |v: &Value, key: &str| v.pointer(key).and_then(Value::as_str).unwrap_or_default().to_owned();
    let mut p = Vec::new();
    if text(&info, "/configure").is_empty() {
        p.push("BUILDINFO.json has no configure line".to_owned());
    }
    if text(&info, "/source/file") != source {
        p.push(format!("built from {:?}, the manifest offers {source:?}", text(&info, "/source/file")));
    }
    let build = format!("{}-{}", text(&info, "/version"), text(&info, "/platform"));
    let mut need = vec![(source.to_owned(), Some(text(&info, "/source/sha256")))];
    for file in [
        format!("{source}.asc"),
        "changes.diff".into(),
        "SOURCES.md".into(),
        format!("configure-{build}.txt"),
        format!("BUILDINFO-{build}.json"),
        text(&info, "/build_scripts/file"),
    ] {
        need.push((file, None));
    }
    for lib in info["third_party"].as_array().into_iter().flatten() {
        need.push((text(lib, "/source_file"), Some(text(lib, "/sha256"))));
    }
    for (file, sum) in need {
        match crate::sha256_file(&release.dir.join(&file)) {
            Err(_) => p.push(format!("LGPL package: {file} is missing")),
            Ok(got) if sum.as_ref().is_some_and(|want| *want != got) => {
                p.push(format!("LGPL package: {file} is not the file this build used (sha256 {got})"));
            }
            Ok(_) => {}
        }
    }
    p
}

fn read_buildinfo(archive: &Path) -> Result<Value, String> {
    let file = std::fs::File::open(archive).map_err(|e| e.to_string())?;
    let mut zip = zip::ZipArchive::new(file).map_err(|e| e.to_string())?;
    let entry = zip.by_name("BUILDINFO.json").map_err(|e| e.to_string())?;
    serde_json::from_reader(entry).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::manifest::testkit;

    const OURS: &str = "https://github.com/FairSave/fairsave-tools/releases/download/";
    const BTBN: &str = "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/";
    const DENO: &str = DENO_RELEASES;

    fn trust() -> Trust {
        testkit::Signer::new().trust(1, &[OURS, BTBN, DENO])
    }

    /// Запись, к которой у выпуска нет вопросов.
    fn good(name: &str, platform: &str) -> Entry {
        let (version, url) = match (name, platform.starts_with("windows")) {
            ("deno", _) => ("2.9.8", format!("{DENO}v2.9.8/deno.zip")),
            (_, true) => ("9.1", format!("{BTBN}autobuild-2026-11-30-12-45/ffmpeg.zip")),
            (_, false) => ("9.1", format!("{OURS}tools-1/ffmpeg.zip")),
        };
        let mut e = testkit::entry(name, version, &url);
        e.platform = platform.into();
        e.file_sha256 = e.files.values().map(|f| (f.clone(), "b".repeat(64))).collect();
        e.macos_team_id = (name == "deno").then(|| DENO_TEAM_ID.into());
        e
    }

    fn problems(e: Entry) -> Vec<String> {
        lint(&testkit::manifest(2, vec![e]), &trust())
    }

    #[test]
    fn честные_записи_проходят() {
        for name in ["ffmpeg", "deno"] {
            for platform in crate::PLATFORMS {
                assert_eq!(problems(good(name, platform)), Vec::<String>::new(), "{name} {platform}");
            }
        }
    }

    #[test]
    fn каждая_ошибка_выпуска_названа_один_раз() {
        type Spoil = fn(&mut Entry);
        let cases: [(&str, &str, Spoil, &str); 17] = [
            ("ffmpeg", "macos-aarch64", |e| e.platform = "linux-x86_64".into(), "unknown platform"),
            ("ffmpeg", "macos-aarch64", |e| e.name = "ffprobe".into(), "unknown component"),
            ("ffmpeg", "macos-aarch64", |e| e.reports = "9.1 fs1".into(), "must be one word"),
            ("ffmpeg", "macos-aarch64", |e| e.min_app = "0.1.0\n  same     x".into(), "must be numbers"),
            ("ffmpeg", "macos-aarch64", |e| e.min_os = Some("11.0 ".into()), "must be numbers"),
            ("ffmpeg", "macos-aarch64", |e| e.min_app.clear(), "must be numbers"),
            ("ffmpeg", "windows-x86_64", |e| e.source = Some("https://x/\nsame".into()), "must be one address"),
            ("ffmpeg", "macos-aarch64", |e| e.file_sha256.clear(), "file_sha256 does not cover"),
            ("ffmpeg", "macos-aarch64", |e| drop(e.file_sha256.remove("bin/ffprobe")), "does not cover bin/ffprobe"),
            (
                "ffmpeg",
                "macos-aarch64",
                |e| e.archive.urls = vec![format!("{DENO}v2.9.8/x.zip")],
                "is not where ffmpeg",
            ),
            ("ffmpeg", "macos-aarch64", |e| e.archive.urls = vec![format!("{BTBN}auto/x.zip")], "is not where ffmpeg"),
            (
                "ffmpeg",
                "windows-x86_64",
                |e| e.archive.urls = vec![format!("{OURS}tools-1/x.zip")],
                "is not where ffmpeg",
            ),
            ("deno", "windows-x86_64", |e| e.archive.urls.push(format!("{BTBN}auto/x.zip")), "is not where deno"),
            ("deno", "windows-x86_64", |e| e.archive.urls = vec![format!("{DENO}v2.9.80/x.zip")], "is another version"),
            ("deno", "windows-x86_64", |e| e.reports = "2.9.7".into(), "reports its own version"),
            ("deno", "macos-aarch64", |e| e.macos_team_id = None, "must pin Developer ID team"),
            ("deno", "windows-x86_64", |e| e.license = Some("Apache-2.0".into()), "deno license must be MIT"),
        ];
        for (name, platform, spoil, needle) in cases {
            let mut e = good(name, platform);
            spoil(&mut e);
            let got = problems(e);
            // Неизвестному компоненту неоткуда приходить: у него вторым отказом — адрес
            assert_eq!(got.iter().filter(|p| p.contains(needle)).count(), 1, "{needle}: {got:?}");
            assert!(got.len() == 1 || needle == "unknown component", "{needle}: {got:?}");
        }
        // Правила приложения входят в правила выпуска
        let mut gpl = good("ffmpeg", "macos-aarch64");
        gpl.license = Some("GPL-3.0-or-later".into());
        assert!(problems(gpl)[0].contains("ffmpeg must be LGPL"));
    }

    #[test]
    fn на_самой_старой_macos_есть_что_запустить() {
        let with = |name: &str, min_os: &str| {
            let mut e = good(name, "macos-aarch64");
            e.min_os = Some(min_os.into());
            e
        };
        let check = |entries: &[Entry]| too_new_for(&testkit::manifest(2, entries.to_vec()), "12.3").len();
        for name in ["ffmpeg", "deno"] {
            assert_eq!((check(&[with(name, "12.3")]), check(&[with(name, "13.0")])), (0, 1), "{name}");
        }
        assert_eq!(check(&[with("deno", "13.0"), with("deno", "12.0")]), 0, "старым системам — запасная");
        assert_eq!(check(&[with("ffmpeg", "27.0"), with("ffmpeg", "11.0")]), 1, "забытый MACOSX_DEPLOYMENT_TARGET");
        assert_eq!(check(&[good("ffmpeg", "windows-x86_64")]), 0);
    }

    #[test]
    fn релиз_без_любого_файла_lgpl_не_полон() {
        let dir = std::env::temp_dir().join(format!("fs-lint-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let put = |name: &str, data: &[u8]| std::fs::write(dir.join(name), data).unwrap();
        let info = serde_json::json!({
            "version": "9.1-fs2", "platform": "macos-aarch64", "configure": "--enable-shared",
            "source": {"file": "ffmpeg-9.1.tar.xz", "sha256": crate::sha256_bytes(b"ffmpeg")},
            "third_party": [{"source_file": "opus-1.tar.gz", "sha256": crate::sha256_bytes(b"opus")}],
            "build_scripts": {"file": "fairsave-tools-build-scripts-c.tar.gz"},
        });
        let mut zip = zip::ZipWriter::new(std::fs::File::create(dir.join("ffmpeg.zip")).unwrap());
        zip.start_file("BUILDINFO.json", zip::write::SimpleFileOptions::default()).unwrap();
        std::io::Write::write_all(&mut zip, info.to_string().as_bytes()).unwrap();
        zip.finish().unwrap();
        let package = [
            ("ffmpeg-9.1.tar.xz", b"ffmpeg".as_slice()),
            ("ffmpeg-9.1.tar.xz.asc", b"sig"),
            ("opus-1.tar.gz", b"opus"),
            ("changes.diff", b"none"),
            ("SOURCES.md", b"x"),
            ("configure-9.1-fs2-macos-aarch64.txt", b"x"),
            ("BUILDINFO-9.1-fs2-macos-aarch64.json", b"{}"),
            ("fairsave-tools-build-scripts-c.tar.gz", b"x"),
        ];
        for (name, data) in package {
            put(name, data);
        }
        let release = Release { prefix: format!("{OURS}tools-2/"), dir: dir.clone() };
        let mut e = good("ffmpeg", "macos-aarch64");
        e.archive.urls = vec![format!("{}ffmpeg.zip", release.prefix)];
        e.archive.size = std::fs::metadata(dir.join("ffmpeg.zip")).unwrap().len();
        e.archive.sha256 = crate::sha256_file(&dir.join("ffmpeg.zip")).unwrap();
        e.source = Some(format!("{}ffmpeg-9.1.tar.xz", release.prefix));
        let check = |e: &Entry| release_complete(&testkit::manifest(2, vec![e.clone()]), &release);
        assert_eq!(check(&e), Vec::<String>::new());

        for (name, data) in package {
            std::fs::remove_file(dir.join(name)).unwrap();
            let got = check(&e);
            assert!(got.len() == 1 && got[0].contains(name), "{name}: {got:?}");
            put(name, data);
        }
        put("opus-1.tar.gz", b"other opus");
        assert!(check(&e)[0].contains("opus-1.tar.gz is not the file this build used"));
        put("opus-1.tar.gz", b"opus");
        let mut size = e.clone();
        size.archive.size += 1;
        assert!(check(&size)[0].contains("not as in the manifest"));
        let mut elsewhere = e;
        elsewhere.source = Some("https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz".into());
        assert!(check(&elsewhere)[0].contains("is not in this release"));
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
