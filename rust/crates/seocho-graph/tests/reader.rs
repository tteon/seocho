//! These CLI checks run without any graph server.
use std::{
    io::Write,
    process::{Command, Output, Stdio},
};

fn execute(role: &str, ws: Option<&str>) -> Result<Output, Box<dyn std::error::Error>> {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_seocho-graph"));
    cmd.env_clear()
        .arg("../seocho-query/tests/volume.json")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    if let Some(workspace) = ws {
        cmd.env("SEOCHO_WORKSPACE_ID", workspace);
    }
    let mut child = cmd.spawn()?;
    let request = serde_json::json!({"definition_id":"volume","version":"1.0.0","role":role,
        "entity":"Atlas","filters":{"currency":"USD","status":"settled"}});
    child
        .stdin
        .take()
        .ok_or("missing input")?
        .write_all(&serde_json::to_vec(&request)?)?;
    Ok(child.wait_with_output()?)
}

#[test]
fn refuses_early_without_a_valid_host_context() -> Result<(), Box<dyn std::error::Error>> {
    for (role, ws, msg) in [
        ("sender", None, "SEOCHO_WORKSPACE_ID"),
        ("unresolved", Some("alpha"), "invalid_selection_or_scope"),
        ("sender", Some("alpha"), "SEOCHO_GRAPH_PORT"),
    ] {
        let output = execute(role, ws)?;
        assert!(!output.status.success());
        assert!(output.stdout.is_empty());
        assert_eq!(output.stderr, format!("{msg}\n").as_bytes());
    }
    Ok(())
}

/// Requires the local transfer fixture documented in the graph handoff spec.
/// The test uses the same read-only identity and workspace as the CLI.
#[test]
#[ignore = "requires local Bolt credentials and a seeded transfer workspace"]
fn live_directions() -> Result<(), Box<dyn std::error::Error>> {
    for (role, expected) in [("sender", 140), ("recipient", 30)] {
        let mut child = Command::new(env!("CARGO_BIN_EXE_seocho-graph"))
            .arg("../seocho-query/tests/volume.json")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        let request = serde_json::json!({"definition_id":"volume","version":"1.0.0","role":role,
            "entity":"Atlas","filters":{"currency":"USD","status":"settled"}});
        child
            .stdin
            .take()
            .ok_or("missing input")?
            .write_all(&serde_json::to_vec(&request)?)?;
        let output = child.wait_with_output()?;
        assert!(output.status.success());
        let response: serde_json::Value = serde_json::from_slice(&output.stdout)?;
        assert_eq!(response, serde_json::json!({"total":expected}));
    }
    Ok(())
}
