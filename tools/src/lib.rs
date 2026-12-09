//! Инструменты издателя управляемых компонентов FairSave.
//!
//!   fs-keygen  пара ключей minisign — ТОЛЬКО офлайн, у владельца (никогда в CI)
//!   fs-sign    подпись tools-manifest.json: trusted comment «fairsave-tools serial=N»
//!   fs-verify  проверка перед публикацией тем же кодом, что у приложения
//!              (manifest.rs), плюс политика выпуска (lint.rs)
//!
//! manifest.rs — БАЙТ-В-БАЙТ копия src-tauri/src/manifest.rs приложения (её сумма
//! записана в src/manifest.rs.sync, сверяет тест ниже). Здесь её не правят: правка
//! делается в приложении, потом tools/sync-verifier.sh. Иначе CI подпишет то, что
//! приложения отвергнут, или пропустит то, что они примут.

pub mod lint;
pub mod manifest;
pub mod trustfile;

use sha2::{Digest, Sha256};
use std::io::Read;
use std::path::Path;

/// Платформы — как их называет приложение: std::env::consts::{OS}-{ARCH}.
pub const PLATFORMS: &[&str] = &["macos-aarch64", "macos-x86_64", "windows-x86_64", "windows-aarch64"];

/// Trusted comment подписи: приложение ищет в нём токен serial=N (manifest::accept).
pub fn trusted_comment(serial: u64) -> String {
    format!("fairsave-tools serial={serial}")
}

pub fn sha256_file(p: &Path) -> std::io::Result<String> {
    let mut f = std::fs::File::open(p)?;
    let mut h = Sha256::new();
    let mut buf = vec![0u8; 1 << 20];
    loop {
        let n = f.read(&mut buf)?;
        if n == 0 {
            break;
        }
        h.update(&buf[..n]);
    }
    Ok(hex::encode(h.finalize()))
}

pub fn sha256_bytes(b: &[u8]) -> String {
    hex::encode(Sha256::digest(b))
}

/// Идентификатор ключа так, как его печатает minisign: «minisign public key: 0E838CAF198E1E30».
pub fn key_id_hex(keynum: &[u8]) -> String {
    let mut b = [0u8; 8];
    b.copy_from_slice(&keynum[..8]);
    format!("{:016X}", u64::from_le_bytes(b))
}

/// Подписать байты манифеста секретным ключом; возвращает текст .minisig.
/// serial берётся из САМОГО манифеста — подпись не может разойтись с файлом.
pub fn sign_manifest(bytes: &[u8], sk: &minisign::SecretKey) -> Result<String, String> {
    let m: manifest::Manifest = serde_json::from_slice(bytes).map_err(|e| format!("manifest json: {e}"))?;
    if m.format != manifest::FORMAT {
        return Err(format!("unknown manifest format {:?}", m.format));
    }
    let pk = minisign::PublicKey::from_secret_key(sk).map_err(|e| format!("public key from secret key: {e}"))?;
    let sig = minisign::sign(
        Some(&pk),
        sk,
        std::io::Cursor::new(bytes),
        Some(&trusted_comment(m.serial)),
        Some("FairSave tools manifest signature"),
    )
    .map_err(|e| format!("sign: {e}"))?;
    Ok(sig.into_string())
}

/// Самопроверка подписи ОДНИМ ключом — кодом приложения (manifest::accept):
/// подпись, формат, serial в trusted comment. Возвращает trusted comment.
pub fn self_check(bytes: &[u8], sig: &str, public_b64: &str) -> Result<String, String> {
    let trust = manifest::Trust::new(&[public_b64], 0, &[]).map_err(|e| e.to_string())?;
    let comment = manifest::verify_signature(bytes, sig, &trust).map_err(|e| e.to_string())?;
    manifest::accept(bytes, sig, &trust, 0, 0).map_err(|e| e.to_string())?;
    Ok(comment)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn идентификатор_ключа_совпадает_с_тем_что_печатает_minisign() {
        // dev.minisign.pub исследования: «untrusted comment: minisign public key: 0E838CAF198E1E30»
        let pk = minisign::PublicKey::from_base64("RWQwHo4Zr4yDDsNmyDV5eZaBEiLyUcugcD3E7OjdD4ou30tvvab+CvnR").unwrap();
        assert_eq!(key_id_hex(pk.keynum()), "0E838CAF198E1E30");
    }

    #[test]
    fn проверка_манифеста_байт_в_байт_как_в_приложении() {
        // Сумма записана sync-verifier.sh в момент копирования из приложения.
        // Красный тест = файл поправили здесь: верните копию приложения
        // (tools/sync-verifier.sh <репозиторий FairSave>) или правьте в приложении.
        let sync = include_str!("manifest.rs.sync");
        let pinned = sync
            .lines()
            .find_map(|l| l.strip_prefix("sha256 "))
            .expect("manifest.rs.sync: строка «sha256 <hex>»")
            .trim();
        assert_eq!(sha256_bytes(include_bytes!("manifest.rs")), pinned, "manifest.rs разошёлся с копией приложения");
    }

    #[test]
    fn самопроверка_ловит_чужой_ключ() {
        let kp = minisign::KeyPair::generate_unencrypted_keypair().unwrap();
        let other = minisign::KeyPair::generate_unencrypted_keypair().unwrap();
        let m = br#"{"format":"fairsave-tools/1","serial":7,"issued":0,"expires":1,"components":[]}"#;
        let sig = sign_manifest(m, &kp.sk).unwrap();
        assert_eq!(self_check(m, &sig, &kp.pk.to_base64()).unwrap(), "fairsave-tools serial=7");
        assert!(self_check(m, &sig, &other.pk.to_base64()).unwrap_err().contains("no pinned key"));
    }
}
