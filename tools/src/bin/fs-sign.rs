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
use std::fs;

fn die(msg: &str) -> ! {
    eprintln!("fs-sign: {msg}");
    std::process::exit(2);
}

fn main() {
    let a: Vec<String> = std::env::args().collect();
    if a.len() != 3 {
        eprintln!("usage: fs-sign <secret-key-file> <tools-manifest.json>   (password in FS_MINISIGN_PASSWORD)");
        std::process::exit(64);
    }
    let (key, file) = (&a[1], &a[2]);
    let pw = std::env::var("FS_MINISIGN_PASSWORD").unwrap_or_else(|_| die("FS_MINISIGN_PASSWORD is not set"));
    let data = fs::read(file).unwrap_or_else(|e| die(&format!("{file}: {e}")));
    if data.len() > fairsave_tools::manifest::MAX_MANIFEST {
        die(&format!("{file} is {} bytes: every app refuses manifests above {}", data.len(), fairsave_tools::manifest::MAX_MANIFEST));
    }
    let sk_text = fs::read_to_string(key).unwrap_or_else(|e| die(&format!("{key}: {e}")));
    let sk = minisign::SecretKeyBox::from_string(&sk_text)
        .and_then(|b| b.into_secret_key(Some(pw)))
        .unwrap_or_else(|e| die(&format!("decrypt secret key (wrong password?): {e}")));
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
