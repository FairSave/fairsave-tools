//! ci/trust.json (выпуск) и local/dev-trust.json (локальный издатель): те же
//! значения, что прибиты в приложении (src-tauri/src/tools_config.rs, ToolsConfig
//! в релизе и tools_config::dev в отладке). fs-verify проверяет манифест ровно
//! этими ключами и этим списком URL — поэтому файл обязан совпадать с приложением;
//! пока владелец не вписал свои ключи, заглушки REPLACE… не дают ничего опубликовать.

use crate::manifest::Trust;
use serde::Deserialize;
use std::path::Path;

#[derive(Debug, Clone, Deserialize)]
pub struct TrustFile {
    /// Вторые строки файлов .minisign.pub: ключ CI и офлайн-резервный.
    pub pinned_keys: Vec<String>,
    /// Префиксы URL архивов (…/releases/download/ своего репозитория, deno, BtbN).
    /// Имя поля — как ToolsConfig::allowed_hosts приложения: значения переносятся один в один.
    #[serde(alias = "allowed_prefixes")]
    pub allowed_hosts: Vec<String>,
    pub min_serial: u64,
    /// Откуда приложение берёт манифест (latest/download/tools-manifest.json).
    #[serde(default)]
    pub manifest_urls: Vec<String>,
}

pub fn load(path: &Path) -> Result<(Trust, TrustFile), String> {
    let text = std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
    parse(&text, &path.display().to_string())
}

/// Префикс, который приложение может прибить: https://…/ или (только dev) http://127.0.0.1:<порт>/.
/// Приложение само требует «/» на конце в момент сравнения (иначе «…:8765» пропустил
/// бы «…:87650»), но молча: здесь такая опечатка — ошибка конфигурации, а не тихий отказ.
fn prefix_ok(p: &str) -> bool {
    let dev = p
        .strip_prefix("http://127.0.0.1:")
        .and_then(|rest| rest.split_once('/'))
        .is_some_and(|(port, _)| !port.is_empty() && port.chars().all(|c| c.is_ascii_digit()));
    (p.starts_with("https://") || dev) && p.ends_with('/') && !p.contains('@') && !p.contains("..")
}

pub fn parse(text: &str, label: &str) -> Result<(Trust, TrustFile), String> {
    let tf: TrustFile = serde_json::from_str(text).map_err(|e| format!("{label}: {e}"))?;
    let placeholders: Vec<&String> =
        tf.pinned_keys.iter().chain(&tf.allowed_hosts).chain(&tf.manifest_urls).filter(|s| s.contains("REPLACE")).collect();
    if !placeholders.is_empty() {
        return Err(format!(
            "{label} is not configured yet (README: step 4 - pin the two public keys and the repo URL): {placeholders:?}"
        ));
    }
    if tf.pinned_keys.is_empty() {
        return Err(format!("{label}: no pinned keys"));
    }
    if let Some(bad) = tf.allowed_hosts.iter().find(|p| !prefix_ok(p)) {
        return Err(format!("{label}: allowed prefix must be https://…/ (or http://127.0.0.1:<port>/ in dev): {bad}"));
    }
    let keys: Vec<&str> = tf.pinned_keys.iter().map(String::as_str).collect();
    let prefixes: Vec<&str> = tf.allowed_hosts.iter().map(String::as_str).collect();
    let trust = Trust::new(&keys, tf.min_serial, &prefixes).map_err(|e| format!("{label}: {e}"))?;
    Ok((trust, tf))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ci_trust_повторяет_production_приложения() {
        // tools_config::PRODUCTION: ключ CI первым, офлайн-резервный вторым (ключи владельца, 09.12)
        let (t, tf) = parse(include_str!("../../ci/trust.json"), "ci/trust.json").unwrap();
        assert_eq!(
            tf.pinned_keys,
            vec![
                "RWQ1BuVxHuukaUXAY6lQV5hloSI1+BKnudZ9s45JymrUBbOcWQifzjN2".to_string(),
                "RWR+r0rhApvH6vPDArEnDx304CeIz1geqUMPBXJzkjcobIpCq8D4C9bx".to_string(),
            ]
        );
        assert_eq!(
            tf.manifest_urls,
            vec!["https://github.com/FairSave/fairsave-tools/releases/latest/download/tools-manifest.json".to_string()]
        );
        assert_eq!(tf.min_serial, 1);
        assert!(t.url_allowed("https://github.com/FairSave/fairsave-tools/releases/download/tools-1/ffmpeg-9.0.2-fs1-macos-aarch64.zip"));
        assert!(t.url_allowed("https://github.com/denoland/deno/releases/download/v2.9.7/deno-aarch64-apple-darwin.zip"));
        assert!(t.url_allowed("https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-10-31-12-49/x.zip"));
        assert!(!t.url_allowed("https://github.com/FairSave/other/releases/download/tools-1/x.zip"));
    }

    #[test]
    fn заглушки_не_дают_публиковать() {
        let text = r#"{"pinned_keys": ["REPLACE-WITH-CI-PUBLIC-KEY-BASE64"],
            "allowed_hosts": ["https://github.com/FairSave/fairsave-tools/releases/download/"], "min_serial": 1}"#;
        let err = parse(text, "ci/trust.json").unwrap_err();
        assert!(err.contains("not configured"), "{err}");
    }

    #[test]
    fn dev_trust_повторяет_dev_конфигурацию_приложения() {
        // tools_config::dev::config_for("http://127.0.0.1:8765/tools-manifest.json"):
        // ключ dev, свой адрес и upstream deno — и больше ничего.
        let (t, tf) = parse(include_str!("../../local/dev-trust.json"), "local/dev-trust.json").unwrap();
        assert_eq!(tf.pinned_keys, vec!["RWQwHo4Zr4yDDsNmyDV5eZaBEiLyUcugcD3E7OjdD4ou30tvvab+CvnR".to_string()]);
        assert!(t.url_allowed("http://127.0.0.1:8765/ffmpeg-9.0.2-fs1-macos-aarch64.zip"));
        assert!(t.url_allowed("https://github.com/denoland/deno/releases/download/v2.9.7/deno-aarch64-apple-darwin.zip"));
        assert!(!t.url_allowed("http://127.0.0.1:9999/x.zip"), "другой порт — другой сервер");
        assert!(!t.url_allowed("https://github.com/BtbN/FFmpeg-Builds/releases/download/x/y.zip"));
        assert_eq!(tf.manifest_urls, vec!["http://127.0.0.1:8765/tools-manifest.json".to_string()]);
        assert_eq!(tf.min_serial, 1);
    }

    #[test]
    fn опечатка_в_префиксе_ловится_при_чтении() {
        let k = "RWQwHo4Zr4yDDsNmyDV5eZaBEiLyUcugcD3E7OjdD4ou30tvvab+CvnR";
        for bad in ["https://github.com/x", "http://evil.example.com/", "http://127.0.0.1:8765", "https://a@b/", "http://127.0.0.1:/"] {
            let text = format!(r#"{{"pinned_keys": ["{k}"], "allowed_hosts": ["{bad}"], "min_serial": 1}}"#);
            assert!(parse(&text, "t").is_err(), "{bad}");
        }
        let text = r#"{"pinned_keys": [], "allowed_prefixes": [], "min_serial": 1}"#; // старое имя поля тоже читается
        assert!(parse(text, "t").unwrap_err().contains("no pinned keys"));
    }
}
