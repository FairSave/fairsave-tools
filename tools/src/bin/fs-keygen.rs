//! Пара ключей minisign для манифеста компонентов — только офлайн, у владельца: ключ, рождённый
//! на раннере CI, уже побывал на чужой машине.
//!
//!   fs-keygen <каталог> <имя>        fs-keygen ~/fairsave-keys ci
//!
//! Пишет <имя>.minisign.key (зашифрован паролем, 0600) и <имя>.minisign.pub, печатает открытый
//! ключ для ci/trust.json и приложения. Готовые файлы не перезаписывает.

use fairsave_tools::keys;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::Path;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let [dir, name] = args.as_slice() else {
        eprintln!("usage: fs-keygen <out-dir> <name>     (e.g. fs-keygen ~/fairsave-keys ci)");
        std::process::exit(64);
    };
    if let Err(why) = generate(Path::new(dir), name) {
        eprintln!("fs-keygen: {why}");
        std::process::exit(2);
    }
}

fn generate(dir: &Path, name: &str) -> Result<(), String> {
    if std::env::var_os("GITHUB_ACTIONS").is_some() || std::env::var_os("CI").is_some() {
        return Err("a signing key is made offline, on your own machine, never on a CI runner".into());
    }
    if name.is_empty() || !name.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-') {
        return Err("the name must be a plain word like ci or backup".into());
    }
    let (secret, public) = (dir.join(format!("{name}.minisign.key")), dir.join(format!("{name}.minisign.pub")));
    if let Some(p) = [&secret, &public].into_iter().find(|p| p.exists()) {
        return Err(format!("{} already exists", p.display()));
    }
    let password = match std::env::var("FS_MINISIGN_PASSWORD") {
        Ok(p) => p,
        Err(_) => {
            let first = keys::ask("Password for the new key (hidden): ")?;
            if keys::ask("The same password again: ")? != first {
                return Err("the passwords differ".into());
            }
            first
        }
    };
    if password.is_empty() {
        return Err("the password is empty: the key would be stored unprotected".into());
    }
    let kp = minisign::KeyPair::generate_encrypted_keypair(Some(password.clone())).map_err(|e| e.to_string())?;
    let id = keys::key_id(&kp.pk);
    let label = format!("FairSave tools {name} key {id}");
    let secret_text = kp.sk.to_box(Some(&label)).map_err(|e| e.to_string())?.into_string();
    let public_text = kp.pk.to_box().map_err(|e| e.to_string())?.into_string();
    // До записи: ключ открывается тем же паролем и подписывает то, что примет приложение
    let sk = keys::open(&secret_text, &password)?;
    keys::sign(br#"{"format":"fairsave-tools/1","serial":0,"issued":0,"expires":1,"components":[]}"#, &sk)?;

    fs::create_dir_all(dir).map_err(|e| format!("{}: {e}", dir.display()))?;
    write_new(&secret, &secret_text, 0o600)?;
    write_new(&public, &public_text, 0o644)?;
    println!("secret key: {}  (keep it offline)", secret.display());
    println!("public key: {}", public.display());
    println!("key id:     {id}");
    println!("PIN THIS:   {}", kp.pk.to_base64());
    Ok(())
}

fn write_new(path: &Path, text: &str, mode: u32) -> Result<(), String> {
    let mut o = OpenOptions::new();
    o.write(true).create_new(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut o, mode);
    #[cfg(not(unix))]
    let _ = mode;
    let write = |mut f: fs::File| f.write_all(text.as_bytes()).and_then(|()| f.sync_all());
    o.open(path).and_then(write).map_err(|e| format!("{}: {e}", path.display()))
}
