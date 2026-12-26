//! Подпись манифеста компонентов: job sign в окружении «release» или владелец офлайн-ключом.
//!
//!   fs-sign <ключ.minisign.key | -> <tools-manifest.json>     пишет <манифест>.minisig
//!   fs-sign --check <ключ.minisign.key>                       открывает ли пароль ключ
//!
//! «-» — ключ со стандартного ввода: на раннере CI он не ложится на диск. Пароль — из
//! FS_MINISIGN_PASSWORD или скрытым вводом.

use fairsave_tools::{keys, trustfile};
use std::fs;
use std::path::Path;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    let done = match args.as_slice() {
        ["--check", key] => check(key),
        [key, manifest] => sign(key, manifest),
        _ => {
            eprintln!("usage: fs-sign <secret-key-file | -> <tools-manifest.json>");
            eprintln!("       fs-sign --check <secret-key-file>");
            std::process::exit(64);
        }
    };
    if let Err(why) = done {
        eprintln!("fs-sign: {why}");
        std::process::exit(2);
    }
}

fn open(key: &str) -> Result<minisign::SecretKey, String> {
    let text = if key == "-" { std::io::read_to_string(std::io::stdin()) } else { fs::read_to_string(key) };
    let text = text.map_err(|e| format!("{key}: {e}"))?;
    let password = match std::env::var("FS_MINISIGN_PASSWORD") {
        Ok(p) => p,
        Err(_) => keys::ask(&format!("Password of {} (hidden): ", keys::label(&text)))?,
    };
    keys::open(&text, &password)
}

fn sign(key: &str, manifest: &str) -> Result<(), String> {
    let bytes = fs::read(manifest).map_err(|e| format!("{manifest}: {e}"))?;
    let sk = open(key)?;
    let out = format!("{manifest}.minisig");
    fs::write(&out, keys::sign(&bytes, &sk)?).map_err(|e| format!("{out}: {e}"))?;
    let pk = minisign::PublicKey::from_secret_key(&sk).map_err(|e| e.to_string())?;
    println!("signed {manifest} ({} bytes) with key {} -> {out}", bytes.len(), keys::key_id(&pk));
    Ok(())
}

/// До того как задать секрет: пароль подходит, и ключ — тот, что прибит в ci/trust.json.
fn check(key: &str) -> Result<(), String> {
    let pk = minisign::PublicKey::from_secret_key(&open(key)?).map_err(|e| e.to_string())?;
    println!("OK: the password opens key {}", keys::key_id(&pk));
    let (_, trust) = trustfile::load(Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/../ci/trust.json")))?;
    match trust.pinned_keys.iter().position(|k| *k == pk.to_base64()) {
        Some(0) => println!("ci/trust.json: pinned first, as the CI key"),
        Some(_) => println!("ci/trust.json: pinned as the backup key"),
        None => return Err("this key is not pinned in ci/trust.json: no app would accept its signature".into()),
    }
    Ok(())
}
