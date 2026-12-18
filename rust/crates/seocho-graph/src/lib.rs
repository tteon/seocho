//! Scoped integer aggregates over an existing neo4rs pool.
//! Hosts authenticate the caller, resolve a unique entity, pin the definition
//! and pass a read-only connection for the correct database.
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
    UnexpectedResult,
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
        let read = binding.compile(selection).map_err(Error::Refused)?;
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
            let total = row
                .get::<i64>("total")
                .map_err(|_| Error::UnexpectedResult)?;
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
