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

/// Как задать секрет ключа CI, не теряя строк: файл целиком, без буфера обмена.
pub const SECRET_KEY_FIX: &str =
    "the secret must hold the whole <name>.minisign.key file, both lines: \
     gh secret set TOOLS_MINISIGN_KEY --env release --repo <owner>/fairsave-tools < ci.minisign.key";

/// Секретный ключ minisign до разбора: две строки — «untrusted comment: …» и сам ключ.
/// В секрет CI первого выпуска (tools-1, 09.12) попала одна строка из двух, и minisign
/// ответил «Missing encoded key in secret key» под подсказкой «wrong password?» — пароль
/// был ни при чём. Пустые строки по краям и CRLF не мешают: возвращается текст, который
/// minisign разберёт (он берёт первые две строки как есть).
pub fn secret_key_text(text: &str) -> Result<String, String> {
    let is_comment = |l: &str| l.starts_with("untrusted comment:");
    let lines: Vec<&str> = text.lines().map(str::trim).filter(|l| !l.is_empty()).collect();
    match lines.as_slice() {
        [comment, key] if is_comment(comment) && !is_comment(key) => Ok(format!("{comment}\n{key}\n")),
        [] => Err(format!("the secret key is empty; {SECRET_KEY_FIX}")),
        [one] if is_comment(one) => {
            Err(format!("the secret key has only the 'untrusted comment:' line, the key line is missing; {SECRET_KEY_FIX}"))
        }
        [_] => Err(format!("the secret key has one line, the 'untrusted comment:' line before it is missing; {SECRET_KEY_FIX}")),
        _ => Err(format!(
            "the secret key has {} lines instead of two ('untrusted comment:' and the key); {SECRET_KEY_FIX}",
            lines.len()
        )),
    }
}

/// Как задать пароль ключа CI: тот, что вводили в fs-keygen, а не содержимое файла.
pub const PASSWORD_FIX: &str = "TOOLS_MINISIGN_PASSWORD is not a file: it is the password typed twice when \
     fs-keygen generated this key (the CI key, ci.minisign.key); set it with \
     gh secret set TOOLS_MINISIGN_PASSWORD --env release --repo <owner>/fairsave-tools (the value is asked hidden)";

/// Пароль ключа из секрета до minisign. Во второй попытке tools-1 (10.12) в секрет пароля
/// попало содержимое файла ключа — с «untrusted comment:», — и minisign ответил только
/// «Wrong password for that key». Перевод строки в конце (секрет, заданный из файла) —
/// не часть пароля: minisign читает пароль строкой без него.
pub fn password_text(raw: &str) -> Result<String, String> {
    let pw = raw.strip_suffix('\n').map(|p| p.strip_suffix('\r').unwrap_or(p)).unwrap_or(raw);
    if pw.is_empty() {
        return Err(format!("the password is empty; {PASSWORD_FIX}"));
    }
    if pw.contains("untrusted comment:") || pw.contains('\n') {
        return Err(format!("the password holds a file's content ('untrusted comment: …' or several lines); {PASSWORD_FIX}"));
    }
    Ok(pw.to_owned())
}

/// Имя ключа из его первой строки («FairSave tools ci key 69A4…» — так пишет fs-keygen):
/// по нему в отказе видно, какой ключ лежит в секрете, не раскрывая сам ключ.
pub fn key_label(sk_text: &str) -> &str {
    sk_text.lines().next().and_then(|l| l.strip_prefix("untrusted comment:")).map_or("", str::trim)
}

/// Ключ без пароля. minisign 0.7 на пустой ввод в fs-keygen (Enter на оба вопроса) пишет
/// ключ открытым, с той же меткой «Sc», что у зашифрованного, — и на любой непустой пароль
/// отвечает тем же «Wrong password for that key». Пустой пароль scrypt не запускает:
/// проверка мгновенная и ничего не раскрывает.
pub fn has_no_password(sk_text: &str) -> bool {
    minisign::SecretKeyBox::from_string(sk_text).and_then(|b| b.into_secret_key(Some(String::new()))).is_ok()
}

/// Что делать, когда пароль не открывает ключ. Ввод пароля скрыт и в fs-keygen: набранный
/// в русской раскладке пароль — кириллица, и вспомнить его «латиницей» нельзя.
pub const WRONG_PASSWORD_FIX: &str = "check the password on your machine first: fs-sign --check <the key file> asks it hidden, the same way fs-keygen did. The input is hidden at fs-keygen too: a pasted password may be not what you think (an old clipboard, a trailing space), a typed one may be in the other keyboard layout (EN/RU) or with Caps Lock. If the password is lost, generate a new CI key (README: step 2) and pin it in ci/trust.json";

/// Ключ без пароля в CI не годится: секрет пароля не бывает пустым (GitHub не даёт задать
/// пустой), а ключ, сгенерированный с паролем, — правило издателя.
pub fn no_password_error(label: &str) -> String {
    format!(
        "this key ({label}) has no password: fs-keygen got an empty one (Enter at both prompts), so no \
         TOOLS_MINISIGN_PASSWORD opens it. Generate a new CI key with a password (README: step 2; fs-keygen \
         refuses an empty one now) and pin its public key in ci/trust.json instead of this one"
    )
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
    fn секретный_ключ_без_одной_из_двух_строк_назван_прямо() {
        // Ключ, как его пишет fs-keygen, — с паролем, как у ключа CI
        let pw = "проверка".to_string();
        let kp = minisign::KeyPair::generate_encrypted_keypair(Some(pw.clone())).unwrap();
        let full = kp.sk.to_box(Some("FairSave tools ci key 0")).unwrap().into_string();
        let mut lines = full.lines();
        let (comment, key) = (lines.next().unwrap(), lines.next().unwrap());

        // Целиком, и с мусором секрета по краям (CRLF, пустые строки) — тот же ключ
        for text in [full.clone(), format!("\n{comment}\r\n{key}\r\n\n")] {
            let ok = secret_key_text(&text).unwrap();
            let sk = minisign::SecretKeyBox::from_string(&ok).unwrap().into_secret_key(Some(pw.clone())).unwrap();
            assert_eq!(minisign::PublicKey::from_secret_key(&sk).unwrap().to_base64(), kp.pk.to_base64());
        }
        // Секрет tools-1: одна строка из двух. Раньше — «Missing encoded key… (wrong password?)»
        let only_key = secret_key_text(key).unwrap_err();
        assert!(only_key.contains("'untrusted comment:' line before it is missing"), "{only_key}");
        let only_comment = secret_key_text(comment).unwrap_err();
        assert!(only_comment.contains("key line is missing"), "{only_comment}");
        assert!(secret_key_text("\n").unwrap_err().contains("empty"));
        assert!(secret_key_text(&format!("{comment}\n{comment}")).is_err());
        // Каждый отказ говорит, как задать секрет правильно
        assert!(only_key.contains("gh secret set TOOLS_MINISIGN_KEY --env release"));
    }

    #[test]
    fn ключ_без_пароля_назван_прямо() {
        // Пустой ввод в fs-keygen: minisign пишет ключ открытым — и на любой пароль отвечает
        // «Wrong password for that key», как будто пароль просто не тот
        let open = minisign::KeyPair::generate_encrypted_keypair(Some(String::new())).unwrap();
        let open_text = open.sk.to_box(Some("FairSave tools ci key 0")).unwrap().into_string();
        assert!(has_no_password(&open_text));
        let e = minisign::SecretKeyBox::from_string(&open_text)
            .unwrap()
            .into_secret_key(Some("любой".into()))
            .unwrap_err()
            .to_string();
        assert!(e.contains("Wrong password"), "{e}");
        assert!(no_password_error(key_label(&open_text)).contains("(FairSave tools ci key 0) has no password"));
        // С паролем — не «без пароля», а имя ключа видно без пароля
        let kp = minisign::KeyPair::generate_encrypted_keypair(Some("пароль".into())).unwrap();
        let text = kp.sk.to_box(Some("FairSave tools backup key EAC79B02E14AAF7E")).unwrap().into_string();
        assert!(!has_no_password(&text));
        assert_eq!(key_label(&text), "FairSave tools backup key EAC79B02E14AAF7E");
        assert_eq!(key_label("нет комментария"), "");
    }

    #[test]
    fn пароль_из_секрета_назван_прямо() {
        let pw = "проверка ключа".to_string();
        let kp = minisign::KeyPair::generate_encrypted_keypair(Some(pw.clone())).unwrap();
        let full = kp.sk.to_box(Some("FairSave tools ci key 0")).unwrap().into_string();
        let open = |p: String| minisign::SecretKeyBox::from_string(&full).unwrap().into_secret_key(Some(p));
        // Пароль как есть и с переводом строки секрета, заданного из файла, — тот же ключ
        for raw in [pw.clone(), format!("{pw}\n"), format!("{pw}\r\n")] {
            assert!(open(password_text(&raw).unwrap()).is_ok(), "{raw:?}");
        }
        // Вторая попытка tools-1: в секрет пароля попал файл — ключа или открытого ключа
        let pk_file = kp.pk.to_box().unwrap().into_string();
        for file in [full.as_str(), pk_file.as_str()] {
            let e = password_text(file).unwrap_err();
            assert!(e.contains("holds a file's content") && e.contains("fs-keygen"), "{e}");
        }
        assert!(password_text("").unwrap_err().contains("empty"));
        assert!(password_text("\n").unwrap_err().contains("empty"));
        // Пробелы внутри и по краям — часть пароля: их не трогаем
        assert_eq!(password_text(" a b ").unwrap(), " a b ");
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
