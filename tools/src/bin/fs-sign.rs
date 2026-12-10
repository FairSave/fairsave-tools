//! Подпись манифеста компонентов (job sign в environment «release», или офлайн
//! резервным ключом у владельца).
//!
//!   fs-sign <секретный-ключ.minisign.key> <tools-manifest.json>
//! Пишет <tools-manifest.json>.minisig. Trusted comment — «fairsave-tools serial=N»,
//! где N читается из САМОГО манифеста: подпись не может разойтись с файлом, а
//! приложение отвергает подпись, чей комментарий не повторяет serial (тест D3).
//! Пароль ключа — только из FS_MINISIGN_PASSWORD: без него minisign открывает
//! /dev/tty, а на раннере CI это ENXIO (живая находка исследования).
//! После подписи — самопроверка тем же кодом, что у приложения (manifest.rs).
//!
//!   fs-sign --check <секретный-ключ.minisign.key>
//! Только у владельца, до того как задать секрет: открывает ли пароль ключ. Пароль — из
//! FS_MINISIGN_PASSWORD или скрытым вводом, как в fs-keygen; ничего не подписывает.
//! Говорит, нет ли у ключа пароля вовсе и прибит ли он в ci/trust.json.
use std::fs;

fn die(msg: &str) -> ! {
    eprintln!("fs-sign: {msg}");
    std::process::exit(2);
}

/// Пароль из окружения, если задан; иначе None — minisign спросит его скрыто на терминале.
fn password_from_env() -> Option<String> {
    let raw = std::env::var("FS_MINISIGN_PASSWORD").ok()?;
    Some(fairsave_tools::password_text(&raw).unwrap_or_else(|e| die(&e)))
}

/// fs-sign --check: открывает ли пароль ключ, и тот ли это ключ (ci/trust.json рядом с
/// исходниками, из которых собран fs-sign).
fn check(key: &str) -> ! {
    let sk_text = fs::read_to_string(key).unwrap_or_else(|e| die(&format!("{key}: {e}")));
    let sk_text = fairsave_tools::secret_key_text(&sk_text).unwrap_or_else(|e| die(&e));
    let label = fairsave_tools::key_label(&sk_text).to_owned();
    println!("key: {key} ({label})");
    if fairsave_tools::has_no_password(&sk_text) {
        die(&fairsave_tools::no_password_error(&label));
    }
    let pw = password_from_env();
    let asked = pw.is_none();
    let sk = minisign::SecretKeyBox::from_string(&sk_text).and_then(|b| b.into_secret_key(pw));
    if asked {
        println!();
    }
    let sk = sk.unwrap_or_else(|e| die(&format!("the password does not open this key: {e}; {}", fairsave_tools::WRONG_PASSWORD_FIX)));
    let pk = minisign::PublicKey::from_secret_key(&sk).unwrap_or_else(|e| die(&format!("{e}")));
    let pk_b64 = pk.to_base64();
    println!("OK: the password opens this key");
    println!("key id:     {}", fairsave_tools::key_id_hex(pk.keynum()));
    println!("public key: {pk_b64}");
    let trust = concat!(env!("CARGO_MANIFEST_DIR"), "/../ci/trust.json");
    match fairsave_tools::trustfile::load(std::path::Path::new(trust)) {
        Ok((_, tf)) => match tf.pinned_keys.iter().position(|k| k == &pk_b64) {
            Some(0) => println!("ci/trust.json: pinned first, as the CI key"),
            Some(i) => println!("ci/trust.json: pinned #{} (not first: the CI key is the first one)", i + 1),
            None => die("this key is NOT pinned in ci/trust.json: the release would not verify with it"),
        },
        Err(e) => println!("ci/trust.json not checked: {e}"),
    }
    std::process::exit(0);
}

fn main() {
    let a: Vec<String> = std::env::args().collect();
    if a.len() == 3 && a[1] == "--check" {
        check(&a[2]);
    }
    if a.len() != 3 {
        eprintln!("usage: fs-sign <secret-key-file> <tools-manifest.json>   (password in FS_MINISIGN_PASSWORD)");
        eprintln!("       fs-sign --check <secret-key-file>              (does the password open the key; asks it hidden)");
        std::process::exit(64);
    }
    let (key, file) = (&a[1], &a[2]);
    let pw = std::env::var("FS_MINISIGN_PASSWORD").unwrap_or_else(|_| die("FS_MINISIGN_PASSWORD is not set"));
    // Вид пароля — до minisign: содержимое файла ключа в секрете пароля (tools-1, 10.12)
    // давало одно «Wrong password for that key»
    let pw = fairsave_tools::password_text(&pw).unwrap_or_else(|e| die(&e));
    let data = fs::read(file).unwrap_or_else(|e| die(&format!("{file}: {e}")));
    if data.len() > fairsave_tools::manifest::MAX_MANIFEST {
        die(&format!("{file} is {} bytes: every app refuses manifests above {}", data.len(), fairsave_tools::manifest::MAX_MANIFEST));
    }
    let sk_text = fs::read_to_string(key).unwrap_or_else(|e| die(&format!("{key}: {e}")));
    // Вид ключа — до minisign: его «Missing encoded key» под «wrong password?» уводил в
    // пароль, когда в секрете была одна строка из двух (tools-1, 09.12).
    let sk_text = fairsave_tools::secret_key_text(&sk_text).unwrap_or_else(|e| die(&e));
    // Неверный пароль minisign называет сам: «Wrong password for that key». Так же он отвечает,
    // когда у ключа пароля нет вовсе (пустой ввод в fs-keygen) — это различаем; к отказу —
    // имя ключа из секрета (ci или backup) и как проверить пароль у себя
    let label = fairsave_tools::key_label(&sk_text).to_owned();
    let sk = minisign::SecretKeyBox::from_string(&sk_text).and_then(|b| b.into_secret_key(Some(pw))).unwrap_or_else(|e| {
        if fairsave_tools::has_no_password(&sk_text) {
            die(&fairsave_tools::no_password_error(&label));
        }
        die(&format!("secret key ({label}): {e}; {}; {}", fairsave_tools::PASSWORD_FIX, fairsave_tools::WRONG_PASSWORD_FIX))
    });
    let sig = fairsave_tools::sign_manifest(&data, &sk).unwrap_or_else(|e| die(&e));
    let pk = minisign::PublicKey::from_secret_key(&sk).unwrap_or_else(|e| die(&format!("{e}")));
    let comment = fairsave_tools::self_check(&data, &sig, &pk.to_base64()).unwrap_or_else(|e| die(&format!("self-check: {e}")));
    let out = format!("{file}.minisig");
    fs::write(&out, &sig).unwrap_or_else(|e| die(&format!("{out}: {e}")));
    println!(
        "signed {file} ({} bytes) with key {} ({}), trusted comment {comment:?} -> {out}",
        data.len(),
        fairsave_tools::key_id_hex(pk.keynum()),
        pk.to_base64()
    );
}
