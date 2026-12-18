//! Compile one typed selection from stdin against a host-supplied mapping.
use std::{io, process::ExitCode};
fn run() -> Result<(), &'static str> {
    let (binding, selection) = seocho_query::command::inputs()?;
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
