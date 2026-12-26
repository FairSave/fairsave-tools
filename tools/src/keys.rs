//! Ключи minisign издателя: открыть секретный ключ паролем, подписать манифест, проверить подпись.

use crate::manifest::{self, Manifest, Trust};
use minisign::{PublicKey, SecretKey, SecretKeyBox};

const COMMENT: &str = "untrusted comment:";

/// Комментарий под подписью: приложение ищет в нём serial=N (manifest::accept).
pub fn trusted_comment(serial: u64) -> String {
    format!("fairsave-tools serial={serial}")
}

/// Идентификатор ключа так, как его печатает minisign: «0E838CAF198E1E30».
pub fn key_id(pk: &PublicKey) -> String {
    let mut b = [0u8; 8];
    b.copy_from_slice(&pk.keynum()[..8]);
    format!("{:016X}", u64::from_le_bytes(b))
}

/// Скрытый ввод пароля.
pub fn ask(prompt: &str) -> Result<String, String> {
    rpassword::prompt_password(prompt).map_err(|e| format!("can't ask for the password: {e}"))
}

/// Имя ключа из первой строки его файла («FairSave tools ci key 69A4…»).
pub fn label(key_file: &str) -> &str {
    key_file.trim_start().lines().next().and_then(|l| l.strip_prefix(COMMENT)).map_or("this key", str::trim)
}

/// Секретный ключ из текста файла и пароля. minisign 0.7 любую беду называет «wrong password»:
/// в секрет попала одна строка файла из двух, вместо пароля — файл, у ключа нет пароля
/// (всё это было с секретами tools-1). Здесь каждая названа сама.
pub fn open(key_file: &str, password: &str) -> Result<SecretKey, String> {
    let lines: Vec<&str> = key_file.lines().map(str::trim).filter(|l| !l.is_empty()).collect();
    let text = match lines.as_slice() {
        [comment, key] if comment.starts_with(COMMENT) && !key.starts_with(COMMENT) => format!("{comment}\n{key}\n"),
        _ => return Err(format!("not a whole .minisign.key file: 2 lines expected, got {}", lines.len())),
    };
    // Перевод строки в конце — от секрета, заданного из файла: в пароль он не входит
    let password = password.strip_suffix('\n').map_or(password, |p| p.strip_suffix('\r').unwrap_or(p));
    if password.is_empty() {
        return Err("the password is empty".into());
    }
    if password.contains(COMMENT) || password.contains('\n') {
        return Err("the password is the content of a file, not the password typed at fs-keygen".into());
    }
    let unlock = |p: &str| SecretKeyBox::from_string(&text)?.into_secret_key(Some(p.to_owned()));
    unlock(password).map_err(|e| match unlock("") {
        Ok(_) => format!("{} has no password: generate a new one with fs-keygen", label(&text)),
        Err(_) => format!("{}: {e}", label(&text)),
    })
}

/// Подпись манифеста, текст .minisig. serial берётся из самого манифеста: с файлом не разойдётся.
pub fn sign(bytes: &[u8], sk: &SecretKey) -> Result<String, String> {
    if bytes.len() > manifest::MAX_MANIFEST {
        return Err(format!(
            "the manifest is {} bytes, every app refuses above {}",
            bytes.len(),
            manifest::MAX_MANIFEST
        ));
    }
    let m: Manifest = serde_json::from_slice(bytes).map_err(|e| format!("manifest json: {e}"))?;
    let pk = PublicKey::from_secret_key(sk).map_err(|e| e.to_string())?;
    let comment = trusted_comment(m.serial);
    let sig = minisign::sign(Some(&pk), sk, bytes, Some(&comment), Some("FairSave tools manifest signature"))
        .map_err(|e| e.to_string())?
        .into_string();
    // Кодом приложения: формат, подпись этим ключом и serial в комментарии
    let trust = Trust::new(&[&pk.to_base64()], 0, &[]).map_err(|e| e.to_string())?;
    manifest::accept(bytes, &sig, &trust, 0, 0).map_err(|e| format!("self-check: {e}"))?;
    Ok(sig)
}

#[cfg(test)]
mod tests {
    use super::*;
    use minisign::KeyPair;

    const NAME: &str = "FairSave tools ci key 0";

    fn key_file(password: &str) -> (KeyPair, String) {
        let kp = KeyPair::generate_encrypted_keypair(Some(password.into())).unwrap();
        let text = kp.sk.to_box(Some(NAME)).unwrap().into_string();
        (kp, text)
    }

    #[test]
    fn идентификатор_ключа_как_у_minisign() {
        // «untrusted comment: minisign public key: 0E838CAF198E1E30» — dev.minisign.pub
        let pk = PublicKey::from_base64("RWQwHo4Zr4yDDsNmyDV5eZaBEiLyUcugcD3E7OjdD4ou30tvvab+CvnR").unwrap();
        assert_eq!(key_id(&pk), "0E838CAF198E1E30");
    }

    #[test]
    fn ключ_открывается_паролем_как_его_хранит_секрет() {
        let (kp, text) = key_file(" пароль с пробелами ");
        let (comment, key) = text.split_once('\n').unwrap();
        for (file, password) in [
            (text.clone(), " пароль с пробелами "),
            (format!("\n{comment}\r\n{key}\r\n\n"), " пароль с пробелами \n"),
            (text.clone(), " пароль с пробелами \r\n"),
        ] {
            let sk = open(&file, password).unwrap();
            assert_eq!(PublicKey::from_secret_key(&sk).unwrap().to_base64(), kp.pk.to_base64());
        }
        assert_eq!(label(&text), NAME);
    }

    #[test]
    fn у_каждой_беды_с_секретом_своё_имя() {
        let (kp, text) = key_file("пароль");
        let (comment, key) = text.split_once('\n').unwrap();
        let public = kp.pk.to_box().unwrap().into_string();
        let (_, open_key) = key_file("");
        let two_comments = format!("{comment}\n{comment}");
        for (file, password, needle) in [
            (key, "пароль", "2 lines expected, got 1"),
            (comment, "пароль", "2 lines expected, got 1"),
            (&two_comments, "пароль", "not a whole .minisign.key file"),
            ("", "пароль", "2 lines expected, got 0"),
            (&text, "", "the password is empty"),
            (&text, "\n", "the password is empty"),
            (&text, &text, "the content of a file"),
            (&text, &public, "the content of a file"),
            (&text, "другой", "FairSave tools ci key 0: Wrong password"),
            (&open_key, "любой", "FairSave tools ci key 0 has no password"),
        ] {
            let err = open(file, password).map(|_| ()).unwrap_err();
            assert!(err.contains(needle), "{needle}: {err}");
        }
    }

    #[test]
    fn подпись_проверяется_кодом_приложения() {
        let kp = KeyPair::generate_unencrypted_keypair().unwrap();
        let good = br#"{"format":"fairsave-tools/1","serial":7,"issued":0,"expires":1,"components":[]}"#;
        assert!(sign(good, &kp.sk).unwrap().contains("trusted comment: fairsave-tools serial=7"));
        let alien = br#"{"format":"fairsave-tools/2","serial":7,"issued":0,"expires":1,"components":[]}"#;
        assert!(sign(alien, &kp.sk).unwrap_err().contains("unknown manifest format"));
        assert!(sign(&vec![b' '; manifest::MAX_MANIFEST + 1], &kp.sk).unwrap_err().contains("every app refuses"));
    }
}
