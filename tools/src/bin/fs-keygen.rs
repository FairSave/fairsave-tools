//! Пара ключей minisign для манифеста компонентов — ТОЛЬКО офлайн, у владельца.
//!
//!   fs-keygen <каталог> <имя>        например: fs-keygen ~/fairsave-keys ci
//!                                              fs-keygen ~/fairsave-keys backup
//! Пишет <имя>.minisign.key (секретный, зашифрован паролем, права 0600) и
//! <имя>.minisign.pub, печатает строку base64 — её прибивают в приложении
//! (tools_config.rs) и в ci/trust.json. Пароль: FS_MINISIGN_PASSWORD или
//! интерактивный ввод дважды. Существующие файлы не перезаписываются.
//!
//! Почему не в CI: ключ, рождённый на раннере, уже побывал на чужой машине.
//! Ключ CI потом кладётся в секреты environment «release»; резервный не
//! покидает офлайн-носитель и нужен, только если ключ CI скомпрометирован.
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::Path;

fn die(msg: &str) -> ! {
    eprintln!("fs-keygen: {msg}");
    std::process::exit(2);
}

fn write_new(path: &Path, text: &str, mode: u32) {
    let mut o = OpenOptions::new();
    o.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        o.mode(mode);
    }
    #[cfg(not(unix))]
    let _ = mode;
    let mut f = o.open(path).unwrap_or_else(|e| die(&format!("{}: {e} (refusing to overwrite an existing key)", path.display())));
    f.write_all(text.as_bytes()).unwrap_or_else(|e| die(&format!("{}: {e}", path.display())));
    f.sync_all().unwrap_or_else(|e| die(&format!("{}: {e}", path.display())));
}

fn main() {
    let a: Vec<String> = std::env::args().collect();
    if a.len() != 3 {
        eprintln!("usage: fs-keygen <out-dir> <name>     (e.g. fs-keygen ~/fairsave-keys ci)");
        std::process::exit(64);
    }
    if std::env::var_os("GITHUB_ACTIONS").is_some() || std::env::var_os("CI").is_some() {
        die("refusing to generate a signing key on a CI runner: generate it offline on your own machine");
    }
    let (dir, name) = (Path::new(&a[1]), &a[2]);
    if name.is_empty() || !name.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-') {
        die("name must be a plain word like ci or backup");
    }
    fs::create_dir_all(dir).unwrap_or_else(|e| die(&format!("{}: {e}", dir.display())));
    let sk_path = dir.join(format!("{name}.minisign.key"));
    let pk_path = dir.join(format!("{name}.minisign.pub"));
    for p in [&sk_path, &pk_path] {
        if p.exists() {
            die(&format!("{} already exists (refusing to overwrite an existing key)", p.display()));
        }
    }
    // None = minisign спросит пароль дважды на терминале. Пустой пароль не принимаем:
    // секретный ключ CI лежит в секретах GitHub, пароль — отдельным секретом.
    let pw = std::env::var("FS_MINISIGN_PASSWORD").ok();
    if pw.as_deref() == Some("") {
        die("FS_MINISIGN_PASSWORD is empty");
    }
    let kp = minisign::KeyPair::generate_encrypted_keypair(pw).unwrap_or_else(|e| die(&format!("generate: {e}")));
    let id = fairsave_tools::key_id_hex(kp.pk.keynum());
    let sk_text = kp
        .sk
        .to_box(Some(&format!("FairSave tools {name} key {id}")))
        .unwrap_or_else(|e| die(&format!("secret key box: {e}")))
        .into_string();
    // Enter на оба вопроса minisign — пустой пароль, и ключ записан бы открытым: секрет
    // пароля в CI его не откроет («Wrong password for that key»). Отказ — до записи файлов.
    if fairsave_tools::has_no_password(&sk_text) {
        die("the password is empty: the key would be stored unprotected. Run again and type a password (input is hidden; mind the keyboard layout)");
    }
    let pk_text = kp.pk.to_box().unwrap_or_else(|e| die(&format!("public key box: {e}"))).into_string();
    write_new(&sk_path, &sk_text, 0o600);
    write_new(&pk_path, &pk_text, 0o644);
    // Самопроверка: ключ читается обратно и подписывает то, что проверяет код приложения.
    let pw2 = std::env::var("FS_MINISIGN_PASSWORD").ok();
    let sk = minisign::SecretKeyBox::from_string(&sk_text)
        .and_then(|b| b.into_secret_key(pw2))
        .unwrap_or_else(|e| die(&format!("the new key does not load back: {e}")));
    let probe = br#"{"format":"fairsave-tools/1","serial":0,"issued":0,"expires":1,"components":[]}"#;
    let sig = fairsave_tools::sign_manifest(probe, &sk).unwrap_or_else(|e| die(&e));
    // Тем же кодом, что у приложения (manifest::accept): ключ годится для манифестов.
    fairsave_tools::self_check(probe, &sig, &kp.pk.to_base64()).unwrap_or_else(|e| die(&format!("self-check: {e}")));
    println!("secret key: {}  (keep it offline; for the CI key: its whole content goes into the TOOLS_MINISIGN_KEY secret)", sk_path.display());
    println!("public key: {}", pk_path.display());
    println!("key id:     {id}");
    println!("PIN THIS (public, base64): {}", kp.pk.to_base64());
}
