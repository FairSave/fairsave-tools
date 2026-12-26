//! Инструменты издателя компонентов FairSave: fs-keygen (пара ключей, только офлайн), fs-sign
//! (подпись tools-manifest.json) и fs-verify (проверка перед публикацией кодом приложения).
//!
//! manifest.rs — байт-в-байт копия src-tauri/src/manifest.rs приложения. Здесь её не правят
//! (tools/sync-verifier.sh): иначе CI подпишет то, что приложения отвергнут.

pub mod changes;
pub mod keys;
pub mod lint;
pub mod manifest;
pub mod trustfile;

use sha2::{Digest, Sha256};
use std::path::Path;

/// Платформы — как их называет приложение: std::env::consts::{OS}-{ARCH}.
pub const PLATFORMS: &[&str] = &["macos-aarch64", "macos-x86_64", "windows-x86_64", "windows-aarch64"];

pub fn sha256_file(p: &Path) -> std::io::Result<String> {
    let mut h = Sha256::new();
    std::io::copy(&mut std::fs::File::open(p)?, &mut h)?;
    Ok(hex::encode(h.finalize()))
}

pub fn sha256_bytes(b: &[u8]) -> String {
    hex::encode(Sha256::digest(b))
}

#[cfg(test)]
mod tests {
    #[test]
    fn проверка_манифеста_байт_в_байт_как_в_приложении() {
        // Красный тест = manifest.rs поправили здесь: верните копию (tools/sync-verifier.sh)
        let sync = include_str!("manifest.rs.sync");
        let pinned = sync.lines().find_map(|l| l.strip_prefix("sha256 ")).expect("строка «sha256 <hex>»");
        assert_eq!(super::sha256_bytes(include_bytes!("manifest.rs")), pinned);
    }
}
