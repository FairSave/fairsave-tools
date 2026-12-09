//! Генератор векторов согласия tools/testdata/agreement — общих для приложения и
//! издателя. Каждый вектор: байты манифеста + .minisig + ожидаемый вердикт
//! (accept, затем check_entry каждой записи, затем select). Ожидания записаны
//! ЗДЕСЬ руками (это спецификация), а перед записью файлов генератор убеждается,
//! что каноническая реализация с ними согласна.
//!
//!   cargo run --example gen_agreement            (перезаписывает testdata/agreement)
//! Ключ одноразовый, создаётся при каждом запуске и нигде не прибит: векторы
//! проверяют логику, а не ключ.
#[path = "../tests/support/verdict.rs"]
mod verdict;

use fairsave_tools::manifest::Trust;
use verdict::verdict;
use fairsave_tools::sign_manifest;
use serde_json::{json, Value};
use std::path::Path;

const NOW: u64 = 1_792_500_000; // 2026-10-20

fn base(serial: u64) -> Value {
    json!({
      "format": "fairsave-tools/1", "serial": serial, "issued": 1792400000u64, "expires": 1802768000u64,
      "components": [
        {"name": "ffmpeg", "version": "9.0.2-fs1", "reports": "9.0.2-fs1", "platform": "macos-aarch64",
         "min_app": "0.1.0", "min_os": "11.0",
         "archive": {"urls": ["https://github.com/fairsave/fairsave-tools/releases/download/tools-1/ffmpeg-9.0.2-fs1-macos-aarch64.zip"],
                     "size": 27229784u64, "sha256": "15d86ebf633b77d628dc55d9f58b600153f535a1e2cf806d203c632faa2f4912"},
         "unpacked_size": 58436660u64, "files": {"ffmpeg": "bin/ffmpeg", "ffprobe": "bin/ffprobe"},
         "file_sha256": {"bin/ffmpeg": "f2d501c208ebf51530c64b50a8395050f407d8128ba9b2a578383853ce804c74",
                         "bin/ffprobe": "51838c4f6459fc880d729162ba8aabd7a1fd9458a48c95147127e79176d17db9"},
         "license": "LGPL-2.1-or-later",
         "source": "https://github.com/fairsave/fairsave-tools/releases/download/tools-1/ffmpeg-9.0.2.tar.xz"},
        {"name": "ffmpeg", "version": "9.0.2-btbn20261019", "reports": "n9.0.2-28-g669f5ab083-20261019", "platform": "windows-x86_64",
         "min_app": "0.1.0",
         "archive": {"urls": ["https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-10-19-13-06/ffmpeg-n9.0.2-28-g669f5ab083-win64-lgpl-shared-9.0.zip"],
                     "size": 77232683u64, "sha256": "557513674c1628d82cad40515d75bc28d26c4730582b4029b018c4a1ff77a49c"},
         "unpacked_size": 191015245u64,
         "files": {"ffmpeg": "ffmpeg-n9.0.2-28-g669f5ab083-win64-lgpl-shared-9.0/bin/ffmpeg.exe",
                   "ffprobe": "ffmpeg-n9.0.2-28-g669f5ab083-win64-lgpl-shared-9.0/bin/ffprobe.exe"},
         "file_sha256": {"ffmpeg-n9.0.2-28-g669f5ab083-win64-lgpl-shared-9.0/bin/ffmpeg.exe": "45f8120f4d03de0c140b0f955574958df73859a2d64f9f18b5f9c1f9165c15f8",
                         "ffmpeg-n9.0.2-28-g669f5ab083-win64-lgpl-shared-9.0/bin/ffprobe.exe": "b1b78608e5031ad0d6e81c9ef8ecb24a919838aaae406622bd79b94363dac5eb"},
         "license": "LGPL-3.0-or-later", "source": "https://github.com/FFmpeg/FFmpeg/commit/669f5ab083"},
        {"name": "deno", "version": "2.9.7", "reports": "2.9.7", "platform": "macos-aarch64", "min_app": "0.1.0", "min_os": "12.0",
         "archive": {"urls": ["https://github.com/denoland/deno/releases/download/v2.9.7/deno-aarch64-apple-darwin.zip"],
                     "size": 38469316u64, "sha256": "5cd46d6268f6f78f5d88bdc7159d20bd44cdaa4b3303474839f87ec6fe7ae25c"},
         "unpacked_size": 80982000u64, "files": {"deno": "deno"},
         "file_sha256": {"deno": "b73737579d5a84c160e3316487594783fa5c15f4e13252a6a07050b755317f1a"},
         "license": "MIT", "macos_team_id": "2H4KBF436B"}
      ]
    })
}

struct Case {
    id: &'static str,
    manifest: Vec<u8>,
    sig: String,
    last_serial: u64,
    min_serial: u64,
    now: u64,
    expect: Value,
}

fn main() {
    let kp = minisign::KeyPair::generate_unencrypted_keypair().unwrap();
    let other = minisign::KeyPair::generate_unencrypted_keypair().unwrap();
    let key = kp.pk.to_base64();
    let prefixes = [
        "https://github.com/fairsave/fairsave-tools/releases/download/",
        "https://github.com/denoland/deno/releases/download/",
        "https://github.com/BtbN/FFmpeg-Builds/releases/download/",
    ];
    let pretty = |v: &Value| serde_json::to_vec_pretty(v).unwrap();
    let signed = |b: &[u8]| sign_manifest(b, &kp.sk).unwrap();
    let with_comment = |b: &[u8], c: &str| minisign::sign(None, &kp.sk, std::io::Cursor::new(b), Some(c), None).unwrap().into_string();
    let ok_entries = json!({"ffmpeg 9.0.2-fs1 macos-aarch64": "ok", "ffmpeg 9.0.2-btbn20261019 windows-x86_64": "ok", "deno 2.9.7 macos-aarch64": "ok"});
    let selects = json!([
        {"name": "ffmpeg", "platform": "macos-aarch64", "app": "0.1.0", "os": "11.0", "version": "9.0.2-fs1"},
        {"name": "deno", "platform": "macos-aarch64", "app": "0.1.0", "os": "11.7.10", "version": null},
        {"name": "deno", "platform": "macos-aarch64", "app": "0.1.0", "os": "12.0", "version": "2.9.7"},
        {"name": "deno", "platform": "macos-aarch64", "app": "0.1.0", "os": "0", "version": null},
        {"name": "ffmpeg", "platform": "windows-x86_64", "app": "0.1.0", "os": "0", "version": "9.0.2-btbn20261019"},
        {"name": "ffmpeg", "platform": "windows-aarch64", "app": "0.1.0", "os": "10.0", "version": null},
        {"name": "ffmpeg", "platform": "macos-aarch64", "app": "0.0.9", "os": "15.0", "version": null}
    ]);

    let mut cases = Vec::new();
    let b = pretty(&base(31));
    cases.push(Case { id: "01-ok", sig: signed(&b), manifest: b.clone(), last_serial: 30, min_serial: 1, now: NOW,
        expect: json!({"accept": "ok", "fresh": "Fresh", "entries": ok_entries, "select": selects}) });
    cases.push(Case { id: "02-expired", sig: signed(&b), manifest: b.clone(), last_serial: 0, min_serial: 1, now: 1_802_768_001,
        expect: json!({"accept": "ok", "fresh": "Stale"}) });
    let mut flipped = b.clone();
    flipped[10] ^= 1;
    cases.push(Case { id: "03-flipped-byte", sig: signed(&b), manifest: flipped, last_serial: 0, min_serial: 1, now: NOW,
        expect: json!({"accept": "bad_signature"}) });
    cases.push(Case { id: "04-replay", sig: signed(&b), manifest: b.clone(), last_serial: 32, min_serial: 1, now: NOW,
        expect: json!({"accept": "replay"}) });
    cases.push(Case { id: "05-same-serial-again", sig: signed(&b), manifest: b.clone(), last_serial: 31, min_serial: 1, now: NOW,
        expect: json!({"accept": "ok", "fresh": "Fresh"}) });
    cases.push(Case { id: "06-comment-serial-mismatch", sig: with_comment(&b, "fairsave-tools serial=99"), manifest: b.clone(),
        last_serial: 0, min_serial: 1, now: NOW, expect: json!({"accept": "serial_mismatch"}) });
    cases.push(Case { id: "07-other-key", sig: sign_manifest(&b, &other.sk).unwrap(), manifest: b.clone(), last_serial: 0, min_serial: 1,
        now: NOW, expect: json!({"accept": "bad_signature"}) });
    cases.push(Case { id: "08-below-shipped-floor", sig: signed(&b), manifest: b.clone(), last_serial: 0, min_serial: 40, now: NOW,
        expect: json!({"accept": "replay"}) });
    let mut big = base(31);
    let one = big["components"][0].clone();
    while pretty(&big).len() <= fairsave_tools::manifest::MAX_MANIFEST {
        big["components"].as_array_mut().unwrap().push(one.clone());
    }
    let bb = pretty(&big);
    cases.push(Case { id: "09-too-large", sig: signed(&bb), manifest: bb, last_serial: 0, min_serial: 1, now: NOW,
        expect: json!({"accept": "too_large"}) });
    let mut fmt = base(31);
    fmt["format"] = json!("fairsave-tools/2");
    let fb = pretty(&fmt);
    cases.push(Case { id: "10-unknown-format", sig: with_comment(&fb, "fairsave-tools serial=31"), manifest: fb, last_serial: 0,
        min_serial: 1, now: NOW, expect: json!({"accept": "format"}) });
    let junk = b"{\"format\": \"fairsave-tools/1\", \"serial\": ".to_vec();
    cases.push(Case { id: "11-signed-junk", sig: with_comment(&junk, "fairsave-tools serial=1"), manifest: junk, last_serial: 0,
        min_serial: 1, now: NOW, expect: json!({"accept": "json"}) });
    let mut evil = base(31);
    evil["components"][0]["archive"]["urls"] = json!(["https://evil.example.com/ffmpeg.zip"]);
    evil["components"][1]["files"]["ffprobe"] = json!("../../../bin/sh");
    evil["components"][2]["version"] = json!("../../2.9.7");
    let eb = pretty(&evil);
    cases.push(Case { id: "12-signed-evil-entries", sig: signed(&eb), manifest: eb, last_serial: 0, min_serial: 1, now: NOW,
        expect: json!({"accept": "ok", "fresh": "Fresh", "entries": {
            "ffmpeg 9.0.2-fs1 macos-aarch64": "url_not_allowed",
            "ffmpeg 9.0.2-btbn20261019 windows-x86_64": "bad_entry",
            "deno ../../2.9.7 macos-aarch64": "bad_entry"}}) });
    let mut dots = base(31);
    dots["components"][0]["archive"]["urls"] =
        json!(["https://github.com/BtbN/FFmpeg-Builds/releases/download/../../../evil/repo/releases/download/x.zip"]);
    let db = pretty(&dots);
    cases.push(Case { id: "13-prefix-dot-dot", sig: signed(&db), manifest: db, last_serial: 0, min_serial: 1, now: NOW,
        expect: json!({"accept": "ok", "fresh": "Fresh", "entries": {"ffmpeg 9.0.2-fs1 macos-aarch64": "url_not_allowed"}}) });

    // Правила приложения, которых не было в прототипе: версия — имя каталога (не с «.»,
    // не длиннее 64), путь без «:» и «\\» (диск и разделитель Windows), «@» в URL.
    let mut win = base(31);
    win["components"][0]["version"] = json!(".hidden");
    win["components"][1]["files"]["ffmpeg"] = json!("C:/Windows/System32/cmd.exe");
    win["components"][2]["archive"]["urls"] = json!(["https://github.com/denoland/deno/releases/download/v2.9.7@evil.example.com/x.zip"]);
    let wb = pretty(&win);
    cases.push(Case { id: "14-dir-drive-userinfo", sig: signed(&wb), manifest: wb, last_serial: 0, min_serial: 1, now: NOW,
        expect: json!({"accept": "ok", "fresh": "Fresh", "entries": {
            "ffmpeg .hidden macos-aarch64": "bad_entry",
            "ffmpeg 9.0.2-btbn20261019 windows-x86_64": "bad_entry",
            "deno 2.9.7 macos-aarch64": "url_not_allowed"}}) });
    let mut long = base(31);
    long["components"][2]["version"] = json!("2.9.7-".to_string() + &"x".repeat(60));
    long["components"][0]["archive"]["sha256"] = json!("15D86EBF633B77D628DC55D9F58B600153F535A1E2CF806D203C632FAA2F4912");
    let lb = pretty(&long);
    let long_id = format!("deno 2.9.7-{} macos-aarch64", "x".repeat(60));
    let mut long_entries = serde_json::Map::new();
    long_entries.insert(long_id, json!("bad_entry"));
    long_entries.insert("ffmpeg 9.0.2-fs1 macos-aarch64".into(), json!("bad_entry"));
    cases.push(Case { id: "15-long-version-uppercase-sha", sig: signed(&lb), manifest: lb, last_serial: 0, min_serial: 1, now: NOW,
        expect: json!({"accept": "ok", "fresh": "Fresh", "entries": Value::Object(long_entries)}) });

    let out = Path::new(env!("CARGO_MANIFEST_DIR")).join("testdata/agreement");
    let _ = std::fs::remove_dir_all(&out);
    std::fs::create_dir_all(&out).unwrap();
    let mut index = Vec::new();
    for c in &cases {
        // каноническая реализация обязана совпасть с записанным ожиданием
        let trust = Trust::new(&[key.as_str()], c.min_serial, &prefixes).unwrap();
        let got = verdict(&c.manifest, &c.sig, &trust, c.last_serial, c.now, &c.expect);
        assert_eq!(got, c.expect, "case {}: canonical implementation disagrees with the spec", c.id);
        std::fs::write(out.join(format!("{}.json", c.id)), &c.manifest).unwrap();
        std::fs::write(out.join(format!("{}.json.minisig", c.id)), &c.sig).unwrap();
        index.push(json!({"id": c.id, "manifest": format!("{}.json", c.id), "sig": format!("{}.json.minisig", c.id),
            "last_serial": c.last_serial, "min_serial": c.min_serial, "now": c.now, "expect": c.expect}));
    }
    let doc = json!({
        "_comment": "Векторы согласия проверки манифеста: приложение и fs-verify обязаны давать одинаковый вердикт. Сгенерировано cargo run --example gen_agreement; ключ одноразовый и нигде не прибит.",
        "pinned_keys": [key], "allowed_prefixes": prefixes, "cases": index
    });
    std::fs::write(out.join("cases.json"), serde_json::to_vec_pretty(&doc).unwrap()).unwrap();
    println!("wrote {} cases into {}", cases.len(), out.display());
}
