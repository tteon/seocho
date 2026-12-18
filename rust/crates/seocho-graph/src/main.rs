//! Local, one-shot executor. A production caller can reuse its own neo4rs pool.
use neo4rs::{ConfigBuilder, Graph};
use seocho_graph::{Aggregate, Error};
use std::{env, process::ExitCode, time::Duration};

fn required(name: &'static str) -> Result<String, &'static str> {
    env::var(name)
        .ok()
        .filter(|value| !value.trim().is_empty())
        .ok_or(name)
}

async fn run() -> Result<(), &'static str> {
    let (binding, selection) = seocho_query::command::inputs()?;
    let workspace = required("SEOCHO_WORKSPACE_ID")?;
    let prepared = Aggregate::prepare(&binding, &selection, &workspace)
        .map_err(|_| "invalid_selection_or_scope")?;
    let port = required("SEOCHO_GRAPH_PORT")?
        .parse::<std::num::NonZeroU16>()
        .map_err(|_| "invalid_port")?;
    let config = ConfigBuilder::default()
        .uri(format!("bolt://127.0.0.1:{port}"))
        .user(required("SEOCHO_GRAPH_USER")?)
        .password(required("SEOCHO_GRAPH_PASSWORD")?)
        .db(required("SEOCHO_GRAPH_DATABASE")?)
        .max_connections(1)
        .fetch_size(2)
        .build()
        .map_err(|_| "invalid_config")?;
    let graph = Graph::connect(config)
        .await
        .map_err(|_| "connection_failed")?;
    let total = prepared
        .execute(&graph, Duration::from_secs(10))
        .await
        .map_err(|err| match err {
            Error::UnknownEntity => "unknown_entity",
            Error::AmbiguousEntity => "ambiguous_entity",
            Error::NoMatchingEdges => "no_matching_edges",
            Error::MissingValue => "missing_value",
            _ => "read_failed",
        })?;
    println!("{}", serde_json::json!({"total":total}));
    Ok(())
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> ExitCode {
    match run().await {
        Ok(()) => ExitCode::SUCCESS,
        Err(code) => {
            eprintln!("{code}");
            ExitCode::FAILURE
        }
    }
}
