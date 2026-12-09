//! Вердикт проверки манифеста в форме векторов согласия testdata/agreement:
//! {"accept": "ok"|<класс отказа>, "fresh"?, "entries"?, "select"?} — ровно по
//! ключам, которые есть в ожидании. Общий для генератора (examples/gen_agreement.rs)
//! и теста (tests/agreement.rs); приложению, если оно захочет прогнать векторы
//! само, достаточно скопировать эти строки.
#![allow(dead_code)]
use fairsave_tools::manifest::{accept, check_entry, select, ManifestError, Trust};
use serde_json::{json, Value};

/// Класс отказа accept(). Match без «_»: новый вариант ошибки в приложении ломает
/// сборку здесь — и векторы приходится пересмотреть осознанно.
pub fn class(e: &ManifestError) -> &'static str {
    match e {
        ManifestError::TooLarge(_) => "too_large",
        ManifestError::BadSignature(_) => "bad_signature",
        ManifestError::Json(_) => "json",
        ManifestError::Format(_) => "format",
        ManifestError::SerialMismatch { .. } => "serial_mismatch",
        ManifestError::Replay { .. } => "replay",
        ManifestError::Key(_) => "bad_key",
    }
}

/// Класс отказа check_entry() (он возвращает текст): URL вне списка — отдельно,
/// остальное (пути, версия, суммы, размеры) — bad_entry.
pub fn entry_class(err: &str) -> &'static str {
    if err.starts_with("url not on the allow-list") {
        "url_not_allowed"
    } else {
        "bad_entry"
    }
}

pub fn verdict(bytes: &[u8], sig: &str, trust: &Trust, last: u64, now: u64, want: &Value) -> Value {
    let mut v = serde_json::Map::new();
    match accept(bytes, sig, trust, last, now) {
        Err(e) => {
            v.insert("accept".into(), json!(class(&e)));
        }
        Ok((m, fresh)) => {
            v.insert("accept".into(), json!("ok"));
            v.insert("fresh".into(), json!(format!("{fresh:?}")));
            if want.get("entries").is_some() {
                let mut ents = serde_json::Map::new();
                for e in &m.components {
                    let id = format!("{} {} {}", e.name, e.version, e.platform);
                    let r = match check_entry(e, trust) {
                        Ok(()) => "ok",
                        Err(err) => entry_class(&err),
                    };
                    if want["entries"].get(&id).is_some() {
                        ents.insert(id, json!(r));
                    }
                }
                v.insert("entries".into(), Value::Object(ents));
            }
            if let Some(sel) = want.get("select").and_then(Value::as_array) {
                let got: Vec<Value> = sel
                    .iter()
                    .map(|s| {
                        let (n, p, a, o) = (s["name"].as_str().unwrap(), s["platform"].as_str().unwrap(), s["app"].as_str().unwrap(), s["os"].as_str().unwrap());
                        json!({"name": n, "platform": p, "app": a, "os": o, "version": select(&m, n, p, a, o).map(|e| e.version.clone())})
                    })
                    .collect();
                v.insert("select".into(), Value::Array(got));
            }
        }
    }
    Value::Object(v)
}
