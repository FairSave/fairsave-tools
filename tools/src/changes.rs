//! Чем новый манифест отличается от опубликованного: это владелец читает, когда подтверждает выпуск.

use crate::lint::id;
use crate::manifest::{select, version_le, Entry, Manifest};
use std::fmt::Write;

/// Что получит самое новое приложение на самой новой системе.
fn current<'a>(m: &'a Manifest, name: &str, platform: &str) -> Option<&'a Entry> {
    select(m, name, platform, "999.0.0", "99.0")
}

/// Кто остался бы без компонента: опубликованный манифест его даёт, новый — нет.
pub fn lost(was: &Manifest, next: &Manifest) -> Vec<String> {
    let mut p = Vec::new();
    for name in ["ffmpeg", "deno"] {
        for platform in crate::PLATFORMS {
            if let (Some(old), None) = (current(was, name, platform), current(next, name, platform)) {
                p.push(format!("{} is published, the new manifest has nothing for it", id(old)));
            }
        }
    }
    p
}

/// Под опубликованной версией — другой архив: у кого она стоит, тому его не предложат, остальным достанется не то.
pub fn replaced(was: &Manifest, next: &Manifest) -> Vec<String> {
    let published = |e: &Entry| was.components.iter().find(|old| id(old) == id(e));
    let sums = next.components.iter().filter_map(|e| Some((e, &e.archive.sha256, &published(e)?.archive.sha256)));
    sums.filter(|(_, new, old)| new != old)
        .map(|(e, new, old)| format!("{} is published with sha256 {old}, now it is {new}", id(e)))
        .collect()
}

/// Запись за записью: новое — с адресами и суммой, прежнее — одной строкой.
pub fn describe(was: Option<&Manifest>, next: &Manifest) -> String {
    let mut s = String::new();
    let old = was.map_or(&[][..], |m| &m.components);
    for e in &next.components {
        if old.contains(e) {
            let _ = writeln!(s, "  same     {}", id(e));
            continue;
        }
        let before = was.and_then(|m| current(m, &e.name, &e.platform));
        let from = match before {
            None => " (nothing published for it)".to_owned(),
            Some(b) if b.version == e.version => " (the same archive: its address or terms have changed)".to_owned(),
            Some(b) if version_le(core(&e.version), core(&b.version)) && core(&e.version) != core(&b.version) => {
                format!(" (OLDER than the published {})", b.version)
            }
            Some(b) => format!(" (was {})", b.version),
        };
        let _ = writeln!(s, "  NEW      {}{from}", id(e));
        for u in e.archive.urls.iter().chain(&e.source) {
            let _ = writeln!(s, "             {u}");
        }
        let min_os = e.min_os.as_deref().unwrap_or("-");
        let (size, sum) = (e.archive.size, &e.archive.sha256);
        let _ = writeln!(s, "             {size} bytes, sha256 {sum}, min_app {}, min_os {min_os}", e.min_app);
    }
    for e in old.iter().filter(|e| next.components.iter().all(|n| id(n) != id(e))) {
        let _ = writeln!(s, "  removed  {}", id(e));
    }
    s
}

/// «9.1» из «9.1-fs2»: метка сборки старше версию не делает.
fn core(version: &str) -> &str {
    version.split('-').next().unwrap_or(version)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::manifest::testkit::{entry, manifest};

    #[test]
    fn владелец_видит_что_изменилось() {
        let ffmpeg = entry("ffmpeg", "9.0.3-fs1", "https://x/tools-1/a.zip");
        let deno = entry("deno", "2.9.8", "https://x/deno.zip");
        let was = manifest(1, vec![ffmpeg.clone(), deno.clone()]);
        let new = entry("ffmpeg", "9.1-fs2", "https://x/tools-2/b.zip");
        let next = manifest(2, vec![new, deno.clone()]);
        assert_eq!(
            describe(Some(&was), &next),
            format!(
                "  NEW      ffmpeg 9.1-fs2 macos-aarch64 (was 9.0.3-fs1)\n             https://x/tools-2/b.zip\n             \
                 http://127.0.0.1:8765/ffmpeg-9.0.2.tar.xz\n             10 bytes, sha256 {}, min_app 0.1.0, min_os 11.0\n  \
                 same     deno 2.9.8 macos-aarch64\n  removed  ffmpeg 9.0.3-fs1 macos-aarch64\n",
                "a".repeat(64)
            )
        );
        assert!(describe(None, &next).contains("deno 2.9.8 macos-aarch64 (nothing published for it)"));
        assert!(
            describe(Some(&next), &was).contains("ffmpeg 9.0.3-fs1 macos-aarch64 (OLDER than the published 9.1-fs2)")
        );
        let mut moved = deno;
        moved.archive.urls = vec!["https://y/deno.zip".into()];
        let next = manifest(2, vec![ffmpeg.clone(), moved.clone()]);
        let text = describe(Some(&was), &next);
        assert!(text.contains("NEW      deno 2.9.8 macos-aarch64 (the same archive: "), "{text}");
        assert!(!text.contains("removed"), "{text}");
        assert!(replaced(&was, &next).is_empty());
        moved.archive.sha256 = "b".repeat(64);
        let got = replaced(&was, &manifest(2, vec![ffmpeg, moved]));
        assert!(
            got.len() == 1 && got[0].starts_with("deno 2.9.8 macos-aarch64 is published with sha256 aaa"),
            "{got:?}"
        );
    }

    #[test]
    fn компонент_не_пропадает_молча() {
        let was = manifest(1, vec![entry("ffmpeg", "9.1-fs1", "u"), entry("deno", "2.9.8", "u")]);
        let next = manifest(2, vec![entry("ffmpeg", "9.1-fs2", "u")]);
        assert_eq!(lost(&was, &next), ["deno 2.9.8 macos-aarch64 is published, the new manifest has nothing for it"]);
        assert!(lost(&next, &was).is_empty());
    }
}
