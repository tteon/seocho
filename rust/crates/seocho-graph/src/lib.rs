//! Scoped integer aggregates over an existing neo4rs pool.
//! Hosts authenticate the caller, resolve a unique entity, pin the definition
//! and pass a read-only connection for the correct database.
pub mod routing;

use neo4rs::{query, Graph, Query};
use seocho_query::cypher::{Binding, Refusal, Selection};
use std::time::Duration;
use tokio::time::timeout;

#[derive(Debug, PartialEq, Eq)]
pub enum Error {
    InvalidWorkspace,
    Refused(Refusal),
    Deadline,
    Database,
    UnknownEntity,
    AmbiguousEntity,
    NoMatchingEdges,
    MissingValue,
    UnexpectedResult,
}

fn check_coverage(candidates: i64, matched: i64, valued: i64) -> Result<(), Error> {
    match (candidates, matched, valued) {
        (0, 0, 0) => Err(Error::UnknownEntity),
        (2, 0, 0) => Err(Error::AmbiguousEntity),
        (1, 0, 0) => Err(Error::NoMatchingEdges),
        (1, n, v) if n > 0 && v >= 0 && v < n => Err(Error::MissingValue),
        (1, n, v) if n > 0 && v == n => Ok(()),
        _ => Err(Error::UnexpectedResult),
    }
}

fn decode(row: &neo4rs::Row) -> Result<i64, Error> {
    let get = |key| row.get::<i64>(key).map_err(|_| Error::UnexpectedResult);
    check_coverage(get("candidates")?, get("matched")?, get("valued")?)?;
    get("total")
}

/// The only constructor compiles a selection. Text authored by a user or
/// a model cannot be passed in as an executable statement.
pub struct Aggregate(Query);

impl Aggregate {
    pub fn prepare(
        binding: &Binding,
        selection: &Selection,
        workspace: &str,
    ) -> Result<Self, Error> {
        if workspace.trim().is_empty() || workspace.trim() != workspace {
            return Err(Error::InvalidWorkspace);
        }
        let read = binding
            .compile_with_coverage(selection)
            .map_err(Error::Refused)?;
        let stmt = query(&read.cypher)
            .params(read.parameters)
            .param("workspace_id", workspace)
            .param("limit", 1_i64);
        Ok(Self(stmt))
    }

    /// Bound the caller's wait including pool checkout and stream consumption.
    /// Also configure a database transaction timeout for server-side work.
    pub async fn execute(self, graph: &Graph, budget: Duration) -> Result<i64, Error> {
        if budget.is_zero() {
            return Err(Error::Deadline);
        }
        timeout(budget, async {
            let mut stream = graph.execute(self.0).await.map_err(|_| Error::Database)?;
            let row = stream
                .next()
                .await
                .map_err(|_| Error::Database)?
                .ok_or(Error::UnexpectedResult)?;
            let total = decode(&row)?;
            if stream.next().await.map_err(|_| Error::Database)?.is_some() {
                return Err(Error::UnexpectedResult);
            }
            Ok(total)
        })
        .await
        .map_err(|_| Error::Deadline)?
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn require_one_anchor_and_complete_observations() {
        assert_eq!(check_coverage(0, 0, 0), Err(Error::UnknownEntity));
        assert_eq!(check_coverage(2, 0, 0), Err(Error::AmbiguousEntity));
        assert_eq!(check_coverage(1, 0, 0), Err(Error::NoMatchingEdges));
        assert_eq!(check_coverage(1, 3, 2), Err(Error::MissingValue));
        assert_eq!(check_coverage(1, 2, 2), Ok(()));
        for (c, n, v) in [(-1, 0, 0), (3, 0, 0), (1, 1, 2), (1, 0, -1), (0, 1, 1)] {
            assert_eq!(check_coverage(c, n, v), Err(Error::UnexpectedResult));
        }
    }

    #[test]
    fn compile_before_connecting() -> Result<(), Box<dyn std::error::Error>> {
        let binding: Binding =
            serde_json::from_str(include_str!("../../seocho-query/tests/volume.json"))?;
        let mut choice: Selection = serde_json::from_value(serde_json::json!({
            "definition_id":"volume","version":"1.0.0","role":"sender",
            "entity":"Atlas","filters":{"currency":"USD","status":"settled"}
        }))?;
        let Ok(Aggregate(q)) = Aggregate::prepare(&binding, &choice, "alpha") else {
            return Err("valid selection refused".into());
        };
        for key in ["workspace_id", "limit", "entity", "filter_0", "filter_1"] {
            assert!(q.has_param_key(key));
        }
        for ws in ["", " ", " alpha", "alpha\n"] {
            assert!(matches!(
                Aggregate::prepare(&binding, &choice, ws),
                Err(Error::InvalidWorkspace)
            ));
        }
        choice.version = "retired".into();
        assert!(matches!(
            Aggregate::prepare(&binding, &choice, "alpha"),
            Err(Error::Refused(Refusal::StaleDefinition))
        ));
        Ok(())
    }
}
