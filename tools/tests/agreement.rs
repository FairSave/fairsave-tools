//! Векторы согласия: проверка манифеста (manifest.rs — байт-в-байт копия
//! приложения) даёт ровно те вердикты, что записаны в testdata/agreement/cases.json.
//! Зачем, если копия и так идентична: приложения У ПОЛЬЗОВАТЕЛЕЙ работают со СТАРЫМИ
//! копиями проверки. Изменение правил в приложении после sync-verifier.sh покажет
//! здесь, какие вердикты сдвинулись, — а манифест обязан проходить и у старых версий.
#[path = "support/verdict.rs"]
mod verdict;

use fairsave_tools::manifest::Trust;
use serde_json::Value;
use std::path::Path;

#[test]
fn векторы_согласия_дают_записанные_вердикты() {
    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("testdata/agreement");
    let doc: Value = serde_json::from_slice(&std::fs::read(dir.join("cases.json")).unwrap()).unwrap();
    let keys: Vec<&str> = doc["pinned_keys"].as_array().unwrap().iter().map(|k| k.as_str().unwrap()).collect();
    let prefixes: Vec<&str> = doc["allowed_prefixes"].as_array().unwrap().iter().map(|k| k.as_str().unwrap()).collect();
    let cases = doc["cases"].as_array().unwrap();
    assert!(cases.len() >= 15, "векторы на месте: {}", cases.len());
    for c in cases {
        let trust = Trust::new(&keys, c["min_serial"].as_u64().unwrap(), &prefixes).unwrap();
        let bytes = std::fs::read(dir.join(c["manifest"].as_str().unwrap())).unwrap();
        let sig = std::fs::read_to_string(dir.join(c["sig"].as_str().unwrap())).unwrap();
        let got = verdict::verdict(&bytes, &sig, &trust, c["last_serial"].as_u64().unwrap(), c["now"].as_u64().unwrap(), &c["expect"]);
        assert_eq!(got, c["expect"], "vector {}", c["id"]);
    }
}
