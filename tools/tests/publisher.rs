//! Программы издателя целиком: fs-keygen → fs-sign → fs-verify.

use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::process::Command;

const PASSWORD: &str = "test-only-password";
const NOW: u64 = 1_792_500_000;

struct Dir(PathBuf);

impl Dir {
    fn new(name: &str) -> Self {
        let d = Path::new(env!("CARGO_TARGET_TMPDIR")).join(format!("{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        Self(d)
    }
    fn path(&self, name: &str) -> String {
        self.0.join(name).to_string_lossy().into_owned()
    }
    fn put(&self, name: &str, v: &Value) -> String {
        std::fs::write(self.0.join(name), serde_json::to_vec_pretty(v).unwrap()).unwrap();
        self.path(name)
    }
}

impl Drop for Dir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn run(exe: &str, args: &[&str], password: Option<&str>) -> (i32, String) {
    let mut c = Command::new(exe);
    c.args(args).env_remove("CI").env_remove("GITHUB_ACTIONS").env_remove("FS_MINISIGN_PASSWORD");
    if let Some(p) = password {
        c.env("FS_MINISIGN_PASSWORD", p);
    }
    let out = c.output().unwrap();
    let text = String::from_utf8_lossy(&out.stdout).into_owned() + &String::from_utf8_lossy(&out.stderr);
    (out.status.code().unwrap_or(-1), text)
}

fn keygen(args: &[&str]) -> (i32, String) {
    run(env!("CARGO_BIN_EXE_fs-keygen"), args, Some(PASSWORD))
}
fn sign(args: &[&str], password: &str) -> (i32, String) {
    run(env!("CARGO_BIN_EXE_fs-sign"), args, Some(password))
}
fn verify(args: &[&str]) -> (i32, String) {
    run(env!("CARGO_BIN_EXE_fs-verify"), args, None)
}

fn manifest(serial: u64) -> Value {
    json!({
        "format": "fairsave-tools/1", "serial": serial, "issued": NOW, "expires": NOW + 120 * 86400,
        "components": [{
            "name": "deno", "version": "2.9.7", "reports": "2.9.7", "platform": "macos-aarch64",
            "min_app": "0.1.0", "min_os": "12.0",
            "archive": {
                "urls": ["https://github.com/denoland/deno/releases/download/v2.9.7/deno-aarch64-apple-darwin.zip"],
                "size": 38469316,
                "sha256": "5cd46d6268f6f78f5d88bdc7159d20bd44cdaa4b3303474839f87ec6fe7ae25c",
            },
            "unpacked_size": 80982000, "files": {"deno": "deno"},
            "file_sha256": {"deno": "b73737579d5a84c160e3316487594783fa5c15f4e13252a6a07050b755317f1a"},
            "license": "MIT", "macos_team_id": "2H4KBF436B",
        }],
    })
}

/// Каталог с ключом ci и корнем доверия, который верит только ему.
fn publisher(name: &str) -> Dir {
    let d = Dir::new(name);
    let (rc, out) = keygen(&[&d.path(""), "ci"]);
    assert_eq!(rc, 0, "{out}");
    let pin = out.lines().find_map(|l| l.strip_prefix("PIN THIS:")).unwrap().trim();
    let urls = ["https://github.com/denoland/deno/releases/download/"];
    d.put("trust.json", &json!({"pinned_keys": [pin], "allowed_urls": urls, "min_serial": 1, "manifest_urls": []}));
    d
}

#[test]
fn ключ_создаётся_один_раз_и_не_на_раннере() {
    let d = publisher("keygen");
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = std::fs::metadata(d.path("ci.minisign.key")).unwrap().permissions().mode();
        assert_eq!(mode & 0o777, 0o600);
    }
    let before = std::fs::read(d.path("ci.minisign.key")).unwrap();
    let (rc, out) = keygen(&[&d.path(""), "ci"]);
    assert!(rc != 0 && out.contains("already exists"), "{out}");
    assert_eq!(std::fs::read(d.path("ci.minisign.key")).unwrap(), before);

    let (rc, out) = run(env!("CARGO_BIN_EXE_fs-keygen"), &[&d.path(""), "backup"], Some(""));
    assert!(rc != 0 && out.contains("the password is empty"), "{out}");
    let on_runner = Command::new(env!("CARGO_BIN_EXE_fs-keygen"))
        .args([&d.path(""), "backup"])
        .env("GITHUB_ACTIONS", "true")
        .env("FS_MINISIGN_PASSWORD", PASSWORD)
        .output()
        .unwrap();
    assert!(!on_runner.status.success());
    assert!(!d.0.join("backup.minisign.key").exists(), "отказ — до записи файлов");

    // Чужой для ci/trust.json ключ --check называет, хотя пароль подходит
    let (rc, out) = sign(&["--check", &d.path("ci.minisign.key")], PASSWORD);
    assert!(rc != 0 && out.contains("OK: the password opens key") && out.contains("not pinned"), "{out}");
}

#[test]
fn подписанное_проходит_проверку_а_правленое_нет() {
    let d = publisher("sign");
    let (trust, key) = (d.path("trust.json"), d.path("ci.minisign.key"));
    let m = d.put("tools-manifest.json", &manifest(31));
    let published = d.put("published.json", &manifest(30));
    let now = (NOW + 86400).to_string();
    let check = |extra: &[&str]| {
        verify(&[&["--trust", &trust, "--manifest", &m, "--published", &published, "--now", &now], extra].concat())
    };

    // До подписи — то же содержание и то же решение
    let (rc, out) = check(&["--unsigned"]);
    assert_eq!(rc, 0, "{out}");
    assert!(out.contains("OK (not signed yet) serial 31 (published 30), 1 entries, valid 119 more days"), "{out}");
    let sum = fairsave_tools::sha256_file(Path::new(&m)).unwrap();
    assert!(out.contains(&format!("sha256 {sum}")) && out.contains("same     deno 2.9.7 macos-aarch64"), "{out}");
    assert_eq!(check(&[]).0, 2, "без подписи — ошибка вызова, а не «можно»");

    let (rc, out) = sign(&[&key, &m], "wrong");
    assert!(rc != 0 && out.contains("FairSave tools ci key") && out.contains("Wrong password"), "{out}");
    let (rc, out) = sign(&[&key, &m], PASSWORD);
    assert_eq!(rc, 0, "{out}");
    let (rc, out) = check(&[]);
    assert!(rc == 0 && out.starts_with("OK serial 31 (published 30)"), "{out}");

    std::fs::write(&m, std::fs::read_to_string(&m).unwrap().replace("2.9.7", "2.9.8")).unwrap();
    let (rc, out) = check(&[]);
    assert!(rc == 1 && out.contains("REFUSE: bad signature"), "{out}");
}

#[test]
fn ключ_со_стандартного_ввода() {
    use std::io::Write;
    let d = publisher("stdin");
    let m = d.put("tools-manifest.json", &manifest(31));
    let mut child = Command::new(env!("CARGO_BIN_EXE_fs-sign"))
        .args(["-", &m])
        .env("FS_MINISIGN_PASSWORD", PASSWORD)
        .stdin(std::process::Stdio::piped())
        .spawn()
        .unwrap();
    child.stdin.take().unwrap().write_all(&std::fs::read(d.path("ci.minisign.key")).unwrap()).unwrap();
    assert!(child.wait().unwrap().success());
    assert!(Path::new(&format!("{m}.minisig")).exists());
}

#[test]
fn отказы_выпуска() {
    let d = publisher("refuse");
    let trust = d.path("trust.json");
    let published = d.put("published.json", &manifest(30));
    let soon = NOW.to_string();
    let late = (NOW + 121 * 86400).to_string();
    let mut empty = manifest(31);
    empty["components"] = json!([]);
    let mut junk = manifest(31);
    junk["format"] = json!("fairsave-tools/2");
    let mut elsewhere = manifest(31);
    elsewhere["components"][0]["archive"]["urls"] = json!(["https://evil.example.com/deno.zip"]);
    let mut replaced = manifest(31);
    replaced["components"][0]["archive"]["sha256"] = json!("a".repeat(64));
    let cases = [
        (manifest(30), &soon, "replayed or old manifest: serial 30 < 31"),
        (manifest(31), &late, "the manifest is already expired"),
        (empty, &soon, "deno 2.9.7 macos-aarch64 is published, the new manifest has nothing for it"),
        (junk, &soon, "format must be \"fairsave-tools/1\""),
        (replaced, &soon, "deno 2.9.7 macos-aarch64 is published with sha256 5cd46d6268f6f78f"),
        (elsewhere, &soon, "deno 2.9.7 macos-aarch64: url not on the allow-list: https://evil.example.com/deno.zip"),
    ];
    for (m, now, needle) in cases {
        let m = d.put("m.json", &m);
        let args = ["--trust", &trust, "--manifest", &m, "--unsigned", "--published", &published, "--now", now];
        let (rc, out) = verify(&args);
        assert!(rc == 1 && out.contains(&format!("REFUSE: {needle}")), "{needle}: {out}");
    }
    assert_eq!(verify(&["--trust", &trust]).0, 2);
    assert_eq!(verify(&["--trust", &trust, "--manifest", &published, "--assets-dir", "."]).0, 2);
}

#[test]
fn опубликованный_проверяется_правилами_приложения_а_не_выпуска() {
    // Настоящие байты и подпись прототипа (serial 62, ключ dev): у него ещё нет macos_team_id и
    // file_sha256, и срок его вышел бы — переносить записи это не мешает, а выпустить такой нельзя
    let root = env!("CARGO_MANIFEST_DIR");
    let m = format!("{root}/tests/fixtures/tools-manifest-62.json");
    let trust = format!("{root}/../local/dev-trust.json");
    let late = "1802877558";
    let (rc, out) = verify(&["--trust", &trust, "--manifest", &m, "--already-published", "--now", late]);
    assert!(rc == 0 && out.contains("OK serial 62"), "{out}");
    let (rc, out) = verify(&["--trust", &trust, "--manifest", &m, "--now", late]);
    assert_eq!(rc, 1, "{out}");
    for needle in ["must pin Developer ID team", "file_sha256 does not cover", "already expired"] {
        assert!(out.contains(needle), "{needle}: {out}");
    }
    // Ключ выпуска чужую подпись не примет
    let release = format!("{root}/../ci/trust.json");
    let (rc, out) = verify(&["--trust", &release, "--manifest", &m, "--already-published"]);
    assert!(rc == 1 && out.contains("REFUSE: bad signature"), "{out}");
}
