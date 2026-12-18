use std::{
    io::Write,
    process::{Command, Output, Stdio},
};

fn compile(input: &[u8]) -> Result<Output, Box<dyn std::error::Error>> {
    let mut child = Command::new(env!("CARGO_BIN_EXE_seocho-compile"))
        .arg("tests/volume.json")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()?;
    child
        .stdin
        .take()
        .ok_or("missing input")?
        .write_all(input)?;
    Ok(child.wait_with_output()?)
}

#[test]
fn host_owns_scope_and_limit() -> Result<(), Box<dyn std::error::Error>> {
    let mut selection = serde_json::json!({
        "definition_id":"volume", "version":"1.0.0", "role":"sender", "entity":"Atlas",
        "filters":{"currency":"USD","status":"settled"}
    });
    let out = compile(&serde_json::to_vec(&selection)?)?;
    assert!(out.status.success());
    let read: serde_json::Value = serde_json::from_slice(&out.stdout)?;
    assert_eq!(
        read["parameters"],
        serde_json::json!({"entity":"Atlas","filter_0":"USD","filter_1":"settled"})
    );
    for key in ["workspace_id", "limit", "cypher"] {
        selection[key] = "unexpected".into();
        let rejected = compile(&serde_json::to_vec(&selection)?)?;
        assert!(!rejected.status.success() && rejected.stdout.is_empty());
        selection.as_object_mut().ok_or("selection")?.remove(key);
    }
    let mut oversized = serde_json::to_vec(&selection)?;
    oversized.resize(65537, b' ');
    let out = compile(&oversized)?;
    assert!(!out.status.success() && out.stdout.is_empty());
    assert_eq!(out.stderr, b"oversized_input\n");
    Ok(())
}
