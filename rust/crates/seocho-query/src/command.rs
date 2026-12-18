//! Input contract shared by the standalone compiler and graph reader.
use crate::cypher::{Binding, Selection};
use std::{
    env,
    fs::File,
    io::{self, Read},
};
const MAX_INPUT: u64 = 65536;

fn bounded(input: impl Read) -> Result<Vec<u8>, &'static str> {
    let mut data = Vec::new();
    input
        .take(MAX_INPUT + 1)
        .read_to_end(&mut data)
        .map_err(|_| "read_failed")?;
    if data.len() as u64 > MAX_INPUT {
        return Err("oversized_input");
    }
    Ok(data)
}

/// Read the host binding path from the only argument and the selection from stdin.
pub fn inputs() -> Result<(Binding, Selection), &'static str> {
    let mut args = env::args_os().skip(1);
    let path = args.next().ok_or("expected_binding_file")?;
    if args.next().is_some() {
        return Err("expected_binding_file");
    }
    let binding: Binding =
        serde_json::from_slice(&bounded(File::open(path).map_err(|_| "missing_binding")?)?)
            .map_err(|_| "invalid_binding")?;
    let selection: Selection =
        serde_json::from_slice(&bounded(io::stdin().lock())?).map_err(|_| "invalid_selection")?;
    Ok((binding, selection))
}
