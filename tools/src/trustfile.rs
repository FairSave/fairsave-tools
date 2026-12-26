//! Корень доверия издателя: ci/trust.json (выпуск) и local/dev-trust.json (локальный издатель).
//! Поля — те же, что вкомпилированы в приложение (src-tauri/src/supply/config.rs): fs-verify
//! проверяет манифест ровно этими ключами и этим списком адресов.

use crate::manifest::Trust;
use serde::Deserialize;
use std::path::Path;

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TrustFile {
    #[serde(rename = "_comment", default)]
    _comment: String,
    /// Вторые строки файлов .minisign.pub: ключ CI и офлайн-резервный.
    pub pinned_keys: Vec<String>,
    /// Начала адресов архивов, до «/» включительно.
    pub allowed_urls: Vec<String>,
    pub min_serial: u64,
    /// Откуда приложение берёт манифест.
    pub manifest_urls: Vec<String>,
}

pub fn load(path: &Path) -> Result<(Trust, TrustFile), String> {
    let text = std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
    parse(&text).map_err(|e| format!("{}: {e}", path.display()))
}

/// https://…/ или (только dev) http://127.0.0.1:<порт>/. Префикс без «/» приложение молча
/// не примет, а здесь это ошибка конфигурации.
fn prefix_ok(p: &str) -> bool {
    let dev = p
        .strip_prefix("http://127.0.0.1:")
        .and_then(|rest| rest.split_once('/'))
        .is_some_and(|(port, _)| port.parse::<u16>().is_ok());
    (p.starts_with("https://") || dev) && p.ends_with('/') && !p.contains('@') && !p.contains("..")
}

fn parse(text: &str) -> Result<(Trust, TrustFile), String> {
    let tf: TrustFile = serde_json::from_str(text).map_err(|e| e.to_string())?;
    if tf.pinned_keys.is_empty() {
        return Err("no pinned keys".into());
    }
    if let Some(bad) = tf.allowed_urls.iter().find(|p| !prefix_ok(p)) {
        return Err(format!("an allowed url must look like https://…/ : {bad}"));
    }
    let keys: Vec<&str> = tf.pinned_keys.iter().map(String::as_str).collect();
    let prefixes: Vec<&str> = tf.allowed_urls.iter().map(String::as_str).collect();
    let trust = Trust::new(&keys, tf.min_serial, &prefixes).map_err(|e| e.to_string())?;
    Ok((trust, tf))
}

#[cfg(test)]
mod tests {
    use super::*;

    // С приложением ci/trust.json сверяет tools/sync-verifier.sh
    #[test]
    fn отладочному_ключу_и_адресу_выпуск_не_верит() {
        let (release, file) = parse(include_str!("../../ci/trust.json")).unwrap();
        let (dev, dev_file) = parse(include_str!("../../local/dev-trust.json")).unwrap();
        assert!(file.pinned_keys.iter().all(|k| !dev_file.pinned_keys.contains(k)));
        assert!(file.allowed_urls.iter().chain(&file.manifest_urls).all(|u| u.starts_with("https://")));
        let local = "http://127.0.0.1:8765/x.zip";
        assert!(dev.url_allowed(local) && !release.url_allowed(local));
        assert!(!dev.url_allowed("http://127.0.0.1:9999/x.zip"), "другой порт — другой сервер");
    }

    #[test]
    fn опечатка_ловится_при_чтении() {
        let k = "RWQwHo4Zr4yDDsNmyDV5eZaBEiLyUcugcD3E7OjdD4ou30tvvab+CvnR";
        let file = |keys: &str, url: &str, field: &str| {
            format!(r#"{{"pinned_keys": [{keys}], "{field}": ["{url}"], "min_serial": 1, "manifest_urls": []}}"#)
        };
        let key = format!("{k:?}");
        assert!(parse(&file(&key, "https://github.com/x/", "allowed_urls")).is_ok());
        for bad in [
            "https://github.com/x",
            "http://evil.example.com/",
            "http://127.0.0.1:8765",
            "https://a@b/",
            "http://127.0.0.1:/",
        ] {
            assert!(parse(&file(&key, bad, "allowed_urls")).is_err(), "{bad}");
        }
        assert!(parse(&file("", "https://github.com/x/", "allowed_urls")).unwrap_err().contains("no pinned keys"));
        assert!(parse(&file(&key, "https://github.com/x/", "alowed_urls")).unwrap_err().contains("unknown field"));
    }
}
