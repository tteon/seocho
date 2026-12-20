//! A bounded read compiler. The host selects a trusted mapping and pins the
//! workspace and limit. The question interpreter supplies only a Selection.
//! One matched relationship contributes one observation to the aggregate.
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

/// Loaded by the host from a reviewed catalog, never from the model.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Binding {
    pub definition_id: String,
    pub version: String,
    pub source: String,
    pub source_role: String,
    pub relationship: String,
    pub target: String,
    pub target_role: String,
    pub metric: Metric,
    pub required_filters: Vec<String>,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case", deny_unknown_fields)]
pub enum Metric {
    Sum(String),
    CountEdges,
}

/// A model may choose roles and supply values. It cannot choose identifiers,
/// an aggregation expression, workspace or limit.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selection {
    pub definition_id: String,
    pub version: String,
    pub role: String,
    pub entity: String,
    pub filters: BTreeMap<String, String>,
}

#[derive(Debug, Serialize, PartialEq, Eq)]
pub struct Read {
    pub cypher: String,
    pub parameters: BTreeMap<String, String>,
}

#[derive(Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Refusal {
    InvalidBinding,
    StaleDefinition,
    UnknownRole,
    MissingEntity,
    FilterMismatch,
}

fn identifier(value: &str) -> bool {
    value.len() <= 128
        && value.starts_with(|c: char| c.is_ascii_alphabetic())
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_')
}

impl Binding {
    /// Existing parameterized query for a host that resolves coverage itself.
    pub fn compile(&self, request: &Selection) -> Result<Read, Refusal> {
        self.render(request, false, "$workspace_id")
    }

    /// A single statement that returns coverage alongside the aggregate.
    /// The consumer must check candidates, matched and valued before using total.
    pub fn compile_with_coverage(&self, request: &Selection) -> Result<Read, Refusal> {
        self.render(request, true, "$workspace_id")
    }

    /// One independent coverage row per workspace in the host's $scopes list.
    /// Requires Cypher variable scope clauses (Neo4j 5.23+).
    pub fn compile_workspace_batch(&self, request: &Selection) -> Result<Read, Refusal> {
        let mut read = self.render(request, true, "ws")?;
        read.cypher = format!(
            "UNWIND $scopes AS ws CALL (ws) {{ {} }} RETURN ws, candidates, matched, valued, total",
            read.cypher
        );
        Ok(read)
    }

    fn render(
        &self,
        request: &Selection,
        coverage: bool,
        workspace: &str,
    ) -> Result<Read, Refusal> {
        let filters = &self.required_filters;
        if [
            &self.definition_id,
            &self.version,
            &self.source_role,
            &self.target_role,
        ]
        .iter()
        .any(|s| s.trim().is_empty() || s.trim() != s.as_str())
            || self.source_role == self.target_role
            || ![&self.source, &self.relationship, &self.target]
                .iter()
                .all(|s| identifier(s))
            || filters.len() > 32
            || filters.iter().any(|f| !identifier(f))
            || filters.iter().collect::<BTreeSet<_>>().len() != filters.len()
        {
            return Err(Refusal::InvalidBinding);
        }
        let total = match &self.metric {
            Metric::Sum(key) if identifier(key) => format!("sum(r.{key})"),
            Metric::CountEdges => "count(r)".to_string(),
            _ => return Err(Refusal::InvalidBinding),
        };
        if self.definition_id != request.definition_id || self.version != request.version {
            return Err(Refusal::StaleDefinition);
        }
        let anchor = if request.role == self.source_role {
            "a"
        } else if request.role == self.target_role {
            "b"
        } else {
            return Err(Refusal::UnknownRole);
        };
        if request.entity.trim().is_empty() {
            return Err(Refusal::MissingEntity);
        }
        if filters.len() != request.filters.len() {
            return Err(Refusal::FilterMismatch);
        }
        let mut parameters = BTreeMap::from([("entity".to_owned(), request.entity.clone())]);
        let mut conditions = vec![format!("{anchor}.name = $entity")];
        for (i, key) in filters.iter().enumerate() {
            let value = request
                .filters
                .get(key)
                .filter(|v| !v.trim().is_empty())
                .ok_or(Refusal::FilterMismatch)?;
            let name = format!("filter_{i}");
            conditions.push(format!("r.{key} = ${name}"));
            parameters.insert(name, value.clone());
        }
        conditions.push(format!("r._workspace_id = {workspace}"));
        for alias in ["a", "r", "b"] {
            conditions.push(format!("coalesce({alias}._superseded_by, '') = ''"));
        }
        let pattern = format!(
            "(a:{} {{_workspace_id:{workspace}}})-[r:{}]->(b:{} {{_workspace_id:{workspace}}})",
            self.source, self.relationship, self.target
        );
        let predicate = conditions.join(" AND ");
        let cypher = if coverage {
            let label = if anchor == "a" {
                &self.source
            } else {
                &self.target
            };
            let valued = match &self.metric {
                Metric::Sum(key) => format!("count(r.{key})"),
                Metric::CountEdges => "count(r)".to_string(),
            };
            // Bound candidate collection before traversing. An empty optional
            // match still emits one row with a zero matched count.
            format!(
                "MATCH (n:{label} {{_workspace_id:{workspace}, name:$entity}}) WHERE coalesce(n._superseded_by, '') = '' \
                 WITH n LIMIT 2 \
                 WITH count(n) AS candidates, head(collect(n)) AS {anchor} \
                 OPTIONAL MATCH {pattern} WHERE candidates = 1 AND {predicate} \
                 RETURN candidates, count(r) AS matched, {valued} AS valued, \
                 {total} AS total LIMIT $limit"
            )
        } else {
            format!("MATCH {pattern} WHERE {predicate} RETURN {total} AS total LIMIT $limit")
        };
        Ok(Read { cypher, parameters })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn example() -> (Binding, Selection) {
        (
            Binding {
                definition_id: "volume".into(),
                version: "1".into(),
                source: "Account".into(),
                source_role: "sender".into(),
                relationship: "TRANSFER".into(),
                target: "Account".into(),
                target_role: "recipient".into(),
                metric: Metric::Sum("amount".into()),
                required_filters: vec!["currency".into(), "status".into()],
            },
            Selection {
                definition_id: "volume".into(),
                version: "1".into(),
                role: "sender".into(),
                entity: "O'Connor".into(),
                filters: BTreeMap::from([
                    ("currency".into(), "USD".into()),
                    ("status".into(), "settled".into()),
                ]),
            },
        )
    }

    #[test]
    fn batch_preserves_scope_and_bound_values() {
        let (binding, mut request) = example();
        request.entity = "untrusted text".into();
        let Ok(read) = binding.compile_workspace_batch(&request) else {
            panic!("valid batch refused");
        };
        assert!(read.cypher.starts_with("UNWIND $scopes AS ws CALL (ws)"));
        assert_eq!(read.cypher.matches("_workspace_id:ws").count(), 3);
        assert!(read.cypher.contains("r._workspace_id = ws"));
        assert!(!read.cypher.contains("$workspace_id"));
        assert!(!read.cypher.contains(&request.entity));
        assert_eq!(read.parameters["entity"], request.entity);
    }

    #[test]
    fn direction_scope_and_grain() -> Result<(), Refusal> {
        let (mut binding, mut req) = example();
        let outbound = binding.compile(&req)?;
        assert!(outbound.cypher.contains("a.name = $entity"));
        assert_eq!(outbound.cypher.matches("$workspace_id").count(), 3);
        assert!(outbound
            .cypher
            .ends_with("RETURN sum(r.amount) AS total LIMIT $limit"));
        for value in outbound.parameters.values() {
            assert!(!outbound.cypher.contains(value));
        }
        assert_eq!(outbound.parameters["filter_0"], "USD");
        assert_eq!(outbound.parameters["filter_1"], "settled");
        req.role = "recipient".into();
        let incoming = binding.compile(&req)?;
        assert_eq!(outbound.cypher.replace("a.name", "b.name"), incoming.cypher);
        binding.metric = Metric::CountEdges;
        assert!(binding.compile(&req)?.cypher.contains("count(r)"));
        Ok(())
    }

    #[test]
    fn ignore_retired_rows_before_disambiguation_and_aggregation() -> Result<(), Refusal> {
        let (binding, mut request) = example();
        for role in ["sender", "recipient"] {
            request.role = role.into();
            let covered = binding.compile_with_coverage(&request)?;
            assert!(covered
                .cypher
                .contains("WHERE coalesce(n._superseded_by, '') = '' WITH n LIMIT 2"));
            for plan in [covered, binding.compile(&request)?] {
                for var in ["a", "b", "r"] {
                    assert!(plan
                        .cypher
                        .contains(&format!("coalesce({var}._superseded_by, '') = ''")));
                }
            }
        }
        Ok(())
    }

    #[test]
    fn coverage_checks_the_selected_role_inside_one_statement() -> Result<(), Refusal> {
        let (mut binding, mut request) = example();
        for (role, anchor) in [("sender", "a"), ("recipient", "b")] {
            request.role = role.into();
            let read = binding.compile_with_coverage(&request)?;
            assert_eq!(read.parameters, binding.compile(&request)?.parameters);
            assert!(read.cypher.contains("WITH n LIMIT 2"));
            assert!(read
                .cypher
                .contains(&format!("head(collect(n)) AS {anchor} ")));
            assert!(read.cypher.contains("WHERE candidates = 1 AND"));
            assert!(read
                .cypher
                .contains("count(r) AS matched, count(r.amount) AS valued"));
            assert_eq!(read.cypher.matches("$workspace_id").count(), 4);
        }
        binding.metric = Metric::CountEdges;
        let edges = binding.compile_with_coverage(&request)?;
        assert!(edges.cypher.contains("count(r) AS valued"));
        assert!(!edges.cypher.contains("r.amount"));
        Ok(())
    }

    #[test]
    fn incomplete_or_stale_means_no_query() {
        let (binding, mut req) = example();
        req.version = "0".into();
        assert_eq!(binding.compile(&req), Err(Refusal::StaleDefinition));
        req.version = "1".into();
        req.role = "beneficiary".into();
        assert_eq!(binding.compile(&req), Err(Refusal::UnknownRole));
        req.role = "sender".into();
        req.filters.remove("currency");
        assert_eq!(binding.compile(&req), Err(Refusal::FilterMismatch));
        req.filters.insert("other".into(), "USD".into());
        assert_eq!(binding.compile(&req), Err(Refusal::FilterMismatch));
        req.entity.clear();
        assert_eq!(binding.compile(&req), Err(Refusal::MissingEntity));
    }

    #[test]
    fn reject_ambiguous_mappings_and_reserved_fields() {
        let (mut binding, req) = example();
        binding.required_filters[1] = "currency".into();
        assert_eq!(binding.compile(&req), Err(Refusal::InvalidBinding));
        binding.required_filters[1] = "_workspace_id".into();
        assert_eq!(binding.compile(&req), Err(Refusal::InvalidBinding));
        binding.required_filters[1] = "status".into();
        binding.source_role = binding.target_role.clone();
        assert_eq!(binding.compile(&req), Err(Refusal::InvalidBinding));
        binding.source_role = "sender".into();
        binding.metric = Metric::Sum("gross amount".into());
        assert_eq!(binding.compile(&req), Err(Refusal::InvalidBinding));
        binding.metric = Metric::CountEdges;
        binding.source = "123".into();
        assert_eq!(binding.compile(&req), Err(Refusal::InvalidBinding));
    }
}
