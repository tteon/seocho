//! Compile one typed selection from stdin against a host-supplied mapping.
use seocho_query::cypher::{Binding, Selection};
use std::{
    env,
    fs::File,
    io::{self, Read},
    process::ExitCode,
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

fn run() -> Result<(), &'static str> {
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
    let read = binding.compile(&selection).map_err(|reason| {
        eprintln!("{reason:?}");
        "refused"
    })?;
    serde_json::to_writer(io::stdout().lock(), &read).map_err(|_| "write_failed")?;
    Ok(())
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(code) => {
            eprintln!("{code}");
            ExitCode::FAILURE
        }
    }
}
