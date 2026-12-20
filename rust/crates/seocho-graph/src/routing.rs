//! Optional host-side routing for disjoint, immutable partitions of one metric.
//! The host owns the entire manifest, pool identities, caller and grant check.
//! Neither a database name nor a model's selection grants access to a partition.

use super::{decode, Aggregate, Error};
use futures_util::{stream, StreamExt};
use neo4rs::{query, Graph};
use seocho_query::cypher::{Binding, Selection};
use std::{
    collections::{BTreeMap, BTreeSet},
    sync::Arc,
    time::Duration,
};
use tokio::{sync::Semaphore, time::Instant};

const MAX_SHARDS: usize = 64;
const MAX_BATCH: usize = 8;

#[derive(Debug, PartialEq, Eq)]
pub enum RouteError {
    InvalidManifest,
    DeniedOrStale,
    Busy,
    Read(Error),
    Overflow,
}

fn valid(s: &str) -> bool {
    !s.is_empty() && s.trim() == s
}

/// Share one handle per canonical (instance, database) across routers.
/// The host must connect the supplied graph to that database with read-only credentials.
pub struct Pool {
    instance: String,
    database: String,
    graph: Graph,
    slots: Semaphore,
}

impl Pool {
    pub fn new(
        instance: String,
        database: String,
        graph: Graph,
        slots: usize,
    ) -> Result<Arc<Self>, RouteError> {
        if !valid(&instance) || !valid(&database) || !(1..=Semaphore::MAX_PERMITS).contains(&slots)
        {
            return Err(RouteError::InvalidManifest);
        }
        Ok(Arc::new(Self {
            instance,
            database: database.to_ascii_lowercase(),
            graph,
            slots: Semaphore::new(slots),
        }))
    }
}

/// Every shard is mandatory. Replicas must contain the same facts at the same revision.
pub struct Shard {
    pub id: String,
    pub workspace: String,
    pub replicas: Vec<Arc<Pool>>,
}

pub struct Manifest {
    pub binding: Binding,
    pub snapshot: String,
    pub unit: String,
    pub shards: Vec<Shard>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Target {
    pub shard: String,
    pub instance: String,
    pub database: String,
    pub workspace: String,
    pub snapshot: String,
    pub unit: String,
    pub definition_id: String,
    pub version: String,
}

#[derive(Debug, PartialEq, Eq)]
pub struct Report {
    pub total: i64,
    /// In manifest order, even if the last shard finishes first.
    pub parts: Vec<(Target, i64)>,
    /// One entry per logical statement, in completion order.
    pub statements: Vec<Statement>,
}

#[derive(Debug, PartialEq, Eq)]
pub struct Statement {
    pub shards: Vec<String>,
    /// Time waiting for a routing slot, excluding neo4rs checkout.
    pub queue: Duration,
    /// Includes checkout, driver retries and result consumption.
    pub read: Duration,
}

/// Allocate once per caller (or tenant) and share across that caller's routers.
pub struct CallerLimit(Semaphore);

impl CallerLimit {
    pub fn new(max_requests: usize) -> Result<Arc<Self>, RouteError> {
        if !(1..=Semaphore::MAX_PERMITS).contains(&max_requests) {
            return Err(RouteError::InvalidManifest);
        }
        Ok(Arc::new(Self(Semaphore::new(max_requests))))
    }
}

/// One shared router per authorization domain and manifest. Request admission
/// is fail-fast. The statement limit is per request, and Pool limits span callers.
pub struct Router {
    manifest: Manifest,
    caller: Arc<CallerLimit>,
    parallelism: usize,
    batch: bool,
}

struct Group<'a> {
    pool: &'a Pool,
    targets: Vec<Target>,
}

impl Router {
    /// Default to sequential, individual reads. Enable batching only on a
    /// database supporting Cypher variable scope clauses.
    /// Supply the required shard IDs from independent catalog metadata.
    pub fn new(
        manifest: Manifest,
        required: &[&str],
        caller: Arc<CallerLimit>,
    ) -> Result<Self, RouteError> {
        if !valid(&manifest.snapshot)
            || !valid(&manifest.unit)
            || !(1..=MAX_SHARDS).contains(&manifest.shards.len())
            || required.len() != manifest.shards.len()
        {
            return Err(RouteError::InvalidManifest);
        }
        let mut ids = BTreeSet::new();
        let mut placements = BTreeSet::new();
        let mut pools = BTreeMap::new();
        for shard in &manifest.shards {
            if !valid(&shard.id)
                || !valid(&shard.workspace)
                || !ids.insert(shard.id.as_str())
                || shard.replicas.is_empty()
            {
                return Err(RouteError::InvalidManifest);
            }
            for p in &shard.replicas {
                let key = (&p.instance, &p.database);
                let registered = pools.entry(key).or_insert(p);
                if !Arc::ptr_eq(registered, p) || !placements.insert((key, &shard.workspace)) {
                    return Err(RouteError::InvalidManifest);
                }
            }
        }
        if ids != required.iter().copied().collect() {
            return Err(RouteError::InvalidManifest);
        }
        Ok(Self {
            manifest,
            caller,
            parallelism: 1,
            batch: false,
        })
    }

    pub fn scheduling(mut self, parallelism: usize, batch: bool) -> Result<Self, RouteError> {
        if !(1..=MAX_SHARDS).contains(&parallelism) {
            return Err(RouteError::InvalidManifest);
        }
        self.parallelism = parallelism;
        self.batch = batch;
        Ok(self)
    }

    fn groups(&self, allowed: &impl Fn(&Target) -> bool) -> Result<Vec<Group<'_>>, RouteError> {
        let m = &self.manifest;
        let mut groups: Vec<Group<'_>> = Vec::new();
        for shard in &m.shards {
            // Prefer the first approved replica on ties. Never retry on another
            // replica after a query starts.
            let (pool, target) = shard
                .replicas
                .iter()
                .map(|pool| {
                    let target = Target {
                        shard: shard.id.clone(),
                        instance: pool.instance.clone(),
                        database: pool.database.clone(),
                        workspace: shard.workspace.clone(),
                        snapshot: m.snapshot.clone(),
                        unit: m.unit.clone(),
                        definition_id: m.binding.definition_id.clone(),
                        version: m.binding.version.clone(),
                    };
                    (pool.as_ref(), target)
                })
                .filter(|(_, t)| allowed(t))
                .min_by_key(|(p, _)| std::cmp::Reverse(p.slots.available_permits()))
                .ok_or(RouteError::DeniedOrStale)?;
            if let Some(group) = groups.iter_mut().find(|g| std::ptr::eq(g.pool, pool)) {
                group.targets.push(target);
            } else {
                groups.push(Group {
                    pool,
                    targets: vec![target],
                });
            }
        }
        let mut plan = Vec::new();
        for group in groups {
            let width = group.targets.len();
            if self.batch
                && (width > self.parallelism || width > group.pool.slots.available_permits())
            {
                for chunk in group.targets.chunks(MAX_BATCH) {
                    plan.push(Group {
                        pool: group.pool,
                        targets: chunk.to_vec(),
                    });
                }
            } else {
                plan.extend(group.targets.into_iter().map(|t| Group {
                    pool: group.pool,
                    targets: vec![t],
                }));
            }
        }
        Ok(plan)
    }

    /// The synchronous callback must check caller authorization and the live
    /// approval, identity, unit and immutable revision of this exact target.
    /// The selection is validated against the host binding before any dispatch.
    pub async fn execute(
        &self,
        selection: &Selection,
        budget: Duration,
        allowed: impl Fn(&Target) -> bool,
    ) -> Result<Report, RouteError> {
        let expired = RouteError::Read(Error::Deadline);
        let started = Instant::now();
        let end = started
            .checked_add(budget)
            .filter(|&t| t > started)
            .ok_or(expired)?;
        let _request = self.caller.0.try_acquire().map_err(|_| RouteError::Busy)?;
        tokio::time::timeout_at(end, async {
            let binding = &self.manifest.binding;
            binding
                .compile_with_coverage(selection)
                .map_err(|e| RouteError::Read(Error::Refused(e)))?;
            let groups = self.groups(&allowed)?;
            let mut pending = groups
                .into_iter()
                .map(|g| read_group(g, binding, selection, end, &allowed));
            let mut active = stream::FuturesUnordered::new();
            active.extend(pending.by_ref().take(self.parallelism));
            let mut statements = Vec::new();
            let mut values = BTreeMap::new();
            while let Some(chunk) = active.next().await {
                let (observations, timing) = match chunk {
                    Ok(result) => result,
                    Err(e) => {
                        // Drain in-flight siblings, never schedule a new one after failure.
                        while active.next().await.is_some() {}
                        return Err(e);
                    }
                };
                statements.push(timing);
                for (target, value) in observations {
                    values.insert(target.shard.clone(), (target, value));
                }
                if let Some(next) = pending.next() {
                    active.push(next);
                }
            }
            let mut parts = Vec::new();
            for shard in &self.manifest.shards {
                let (target, value) = values
                    .remove(&shard.id)
                    .ok_or(RouteError::Read(Error::UnexpectedResult))?;
                if !allowed(&target) {
                    return Err(RouteError::DeniedOrStale);
                }
                parts.push((target, value));
            }
            let total = checked_total(parts.iter().map(|(_, n)| *n))?;
            if Instant::now() >= end {
                return Err(RouteError::Read(Error::Deadline));
            }
            Ok(Report {
                total,
                parts,
                statements,
            })
        })
        .await
        .map_err(|_| RouteError::Read(Error::Deadline))?
    }
}

fn checked_total(values: impl Iterator<Item = i64>) -> Result<i64, RouteError> {
    // Up to MAX_SHARDS signed observations. Allow intermediate cancellation.
    i64::try_from(values.map(i128::from).sum::<i128>()).map_err(|_| RouteError::Overflow)
}

async fn read_group(
    g: Group<'_>,
    binding: &Binding,
    selection: &Selection,
    end: Instant,
    allowed: &impl Fn(&Target) -> bool,
) -> Result<(Vec<(Target, i64)>, Statement), RouteError> {
    let waiting = Instant::now();
    let _slot = g.pool.slots.acquire().await.map_err(|_| RouteError::Busy)?;
    let queue = waiting.elapsed();
    if !g.targets.iter().all(allowed) {
        return Err(RouteError::DeniedOrStale);
    }
    if Instant::now() >= end {
        return Err(RouteError::Read(Error::Deadline));
    }
    let single = g.targets.len() == 1;
    let expected: BTreeMap<_, _> = g
        .targets
        .into_iter()
        .map(|t| (t.workspace.clone(), t))
        .collect();
    let q = if let Some((workspace, _)) = expected.first_key_value().filter(|_| single) {
        Aggregate::prepare(binding, selection, workspace)
            .map_err(RouteError::Read)?
            .0
    } else {
        let read = binding
            .compile_workspace_batch(selection)
            .map_err(|e| RouteError::Read(Error::Refused(e)))?;
        let scopes: Vec<_> = expected.keys().cloned().collect();
        query(&read.cypher)
            .params(read.parameters)
            .param("scopes", scopes)
            .param("limit", 1_i64)
    };
    let reading = Instant::now();
    let mut rows = g
        .pool
        .graph
        .execute_on(&g.pool.database, q)
        .await
        .map_err(|_| RouteError::Read(Error::Database))?;
    let unexpected = || RouteError::Read(Error::UnexpectedResult);
    // Drain the bounded stream even when coverage fails on the first row.
    // Otherwise a pooled connection may retain a pending Bolt response.
    let mut records = Vec::with_capacity(expected.len());
    while let Some(row) = rows
        .next()
        .await
        .map_err(|_| RouteError::Read(Error::Database))?
    {
        if records.len() >= expected.len() {
            return Err(unexpected());
        }
        records.push(row);
    }
    let parts = checked_rows(expected, records)?;
    let timing = Statement {
        shards: parts.iter().map(|(t, _)| t.shard.clone()).collect(),
        queue,
        read: reading.elapsed(),
    };
    Ok((parts, timing))
}

fn checked_rows(
    mut expected: BTreeMap<String, Target>,
    records: Vec<neo4rs::Row>,
) -> Result<Vec<(Target, i64)>, RouteError> {
    let unexpected = || RouteError::Read(Error::UnexpectedResult);
    let single = expected.len() == 1;
    let mut parts = Vec::new();
    for row in records {
        let target = if single {
            expected.pop_first().ok_or_else(unexpected)?.1
        } else {
            let ws = row.get::<String>("ws").map_err(|_| unexpected())?;
            expected.remove(&ws).ok_or_else(unexpected)?
        };
        parts.push((target, decode(&row).map_err(RouteError::Read)?));
    }
    if !expected.is_empty() {
        return Err(unexpected());
    }
    Ok(parts)
}

#[cfg(test)]
mod tests {
    use super::*;
    use seocho_query::cypher::Refusal;
    use std::cell::Cell;

    type TestResult = Result<(), Box<dyn std::error::Error>>;

    async fn pool(instance: &str) -> Result<Arc<Pool>, Box<dyn std::error::Error>> {
        // Lazy pool. Offline tests must complete without checking out a connection.
        let graph = Graph::new("bolt://127.0.0.1:1", "unused", "unused").await?;
        Pool::new(instance.into(), "neo4j".into(), graph, 2).map_err(|e| format!("{e:?}").into())
    }

    fn limit() -> Result<Arc<CallerLimit>, Box<dyn std::error::Error>> {
        CallerLimit::new(1).map_err(|e| format!("{e:?}").into())
    }

    fn shard(id: &str, pool: &Arc<Pool>) -> Shard {
        Shard {
            id: id.into(),
            workspace: id.into(),
            replicas: vec![Arc::clone(pool)],
        }
    }

    fn manifest(shards: Vec<Shard>) -> serde_json::Result<Manifest> {
        Ok(Manifest {
            shards,
            binding: serde_json::from_str(include_str!("../../seocho-query/tests/volume.json"))?,
            snapshot: "published-v1".into(),
            unit: "USD".into(),
        })
    }

    fn selection() -> serde_json::Result<Selection> {
        serde_json::from_value(serde_json::json!({
            "definition_id":"volume","version":"1.0.0","role":"sender",
            "entity":"Atlas","filters":{"currency":"USD","status":"settled"}
        }))
    }

    #[tokio::test]
    async fn reject_duplicate_or_empty_placements() -> TestResult {
        let p = pool("one").await?;
        let alias = pool("one").await?;
        let mut duplicate = shard("b", &p);
        duplicate.workspace = "a".into();
        for shards in [
            vec![],
            vec![shard("a", &p)],
            vec![shard("a", &p), shard("c", &p)],
            vec![shard(" a", &p), shard("b", &p)],
            vec![
                Shard {
                    workspace: " ".into(),
                    ..shard("a", &p)
                },
                shard("b", &p),
            ],
            vec![shard("a", &p), shard("a", &p)],
            vec![shard("a", &p), duplicate],
            vec![shard("a", &p), shard("b", &alias)],
            vec![
                Shard {
                    replicas: vec![],
                    ..shard("a", &p)
                },
                shard("b", &p),
            ],
        ] {
            assert!(matches!(
                Router::new(manifest(shards)?, &["a", "b"], limit()?),
                Err(RouteError::InvalidManifest)
            ));
        }
        Ok(())
    }

    #[tokio::test]
    async fn batch_only_with_consent_and_pressure() -> TestResult {
        let p = pool("one").await?;
        let router = Router::new(
            manifest(vec![shard("a", &p), shard("b", &p)])?,
            &["a", "b"],
            limit()?,
        )
        .map_err(|e| format!("{e:?}"))?;
        let width = |router: &Router| router.groups(&|_| true).map(|v| v.len());
        assert_eq!(width(&router), Ok(2));
        let router = router.scheduling(2, true).map_err(|e| format!("{e:?}"))?;
        assert_eq!(width(&router), Ok(2));
        let _held = p.slots.acquire().await?;
        assert_eq!(width(&router), Ok(1));
        Ok(())
    }

    #[tokio::test]
    async fn one_approved_replica_and_all_shards_required() -> TestResult {
        let a = pool("one").await?;
        let b = pool("two").await?;
        let mut first = shard("left", &a);
        first.replicas.push(Arc::clone(&b));
        let router = Router::new(
            manifest(vec![first, shard("right", &b)])?,
            &["left", "right"],
            limit()?,
        )
        .map_err(|e| format!("{e:?}"))?;
        let plan = router.groups(&|_| true).map_err(|e| format!("{e:?}"))?;
        assert_eq!(plan[0].targets[0].instance, "one");
        let _held = a.slots.acquire().await?;
        let plan = router.groups(&|_| true).map_err(|e| format!("{e:?}"))?;
        assert_eq!(plan[0].targets[0].instance, "two");
        assert_eq!(plan.len(), 2);
        let plan = router
            .groups(&|t| t.shard == "right" || t.instance == "one")
            .map_err(|e| format!("{e:?}"))?;
        assert_eq!(plan[0].targets[0].instance, "one");
        let budget = Duration::from_secs(1);
        assert_eq!(
            router
                .execute(&selection()?, budget, |t| t.instance == "one")
                .await,
            Err(RouteError::DeniedOrStale)
        );
        assert_eq!(
            router
                .execute(&selection()?, budget, |t| t.snapshot == "published-v2")
                .await,
            Err(RouteError::DeniedOrStale)
        );
        Ok(())
    }

    #[tokio::test]
    async fn check_before_dispatch_and_bound_queue_time() -> TestResult {
        let p = pool("one").await?;
        let r = Router::new(manifest(vec![shard("a", &p)])?, &["a"], limit()?)
            .map_err(|e| format!("{e:?}"))?;
        let budget = Duration::from_millis(10);
        let mut stale = selection()?;
        stale.version = "old".into();
        assert_eq!(
            r.execute(&stale, budget, |_| true).await,
            Err(RouteError::Read(Error::Refused(Refusal::StaleDefinition)))
        );
        let revoked = Cell::new(false);
        assert_eq!(
            r.execute(&selection()?, budget, |_| !revoked.replace(true))
                .await,
            Err(RouteError::DeniedOrStale)
        );
        let _blocked = p.slots.acquire_many(2).await?;
        assert_eq!(
            r.execute(&selection()?, budget, |_| true).await,
            Err(RouteError::Read(Error::Deadline))
        );
        let _held = r.caller.0.try_acquire()?;
        assert_eq!(
            r.execute(&selection()?, budget, |_| true).await,
            Err(RouteError::Busy)
        );
        Ok(())
    }

    #[tokio::test]
    async fn shared_caller_and_bounded_batches() -> TestResult {
        let p = pool("one").await?;
        let caller = limit()?;
        let ids = ["a", "b", "c", "d", "e", "f", "g", "h", "i"];
        let shards = ids.iter().map(|id| shard(id, &p)).collect();
        let router = Router::new(manifest(shards)?, &ids, caller.clone())
            .and_then(|r| r.scheduling(1, true))
            .map_err(|e| format!("{e:?}"))?;
        let groups = router.groups(&|_| true).map_err(|e| format!("{e:?}"))?;
        assert_eq!(
            groups.iter().map(|g| g.targets.len()).collect::<Vec<_>>(),
            [8, 1]
        );
        let _other_request = caller.0.try_acquire()?;
        assert_eq!(
            router
                .execute(&selection()?, Duration::from_secs(1), |_| true)
                .await,
            Err(RouteError::Busy)
        );
        Ok(())
    }

    #[tokio::test]
    async fn require_each_batch_workspace_exactly_once() -> TestResult {
        use neo4rs::{BoltList, Row};
        let p = pool("one").await?;
        let r = Router::new(
            manifest(vec![shard("a", &p), shard("b", &p)])?,
            &["a", "b"],
            limit()?,
        )
        .map_err(|e| format!("{e:?}"))?;
        let expected: BTreeMap<_, _> = r
            .groups(&|_| true)
            .map_err(|e| format!("{e:?}"))?
            .into_iter()
            .flat_map(|group| group.targets)
            .map(|t| (t.workspace.clone(), t))
            .collect();
        let row = |ws: &str| {
            Row::new(
                BoltList {
                    value: ["ws", "candidates", "matched", "valued", "total"]
                        .into_iter()
                        .map(Into::into)
                        .collect(),
                },
                BoltList {
                    value: vec![
                        ws.into(),
                        1_i64.into(),
                        1_i64.into(),
                        1_i64.into(),
                        7_i64.into(),
                    ],
                },
            )
        };
        for records in [
            vec![row("a")],
            vec![row("a"), row("a")],
            vec![row("a"), row("c")],
        ] {
            assert_eq!(
                checked_rows(expected.clone(), records),
                Err(RouteError::Read(Error::UnexpectedResult))
            );
        }
        assert_eq!(
            checked_rows(expected, vec![row("b"), row("a")]).map(|v| v.len()),
            Ok(2)
        );
        Ok(())
    }

    #[test]
    fn reduction_is_order_independent_and_checked() {
        assert_eq!(checked_total([i64::MAX, 1, -1].into_iter()), Ok(i64::MAX));
        assert_eq!(
            checked_total([1, i64::MAX].into_iter()),
            Err(RouteError::Overflow)
        );
        assert_eq!(
            checked_total([i64::MIN, -1].into_iter()),
            Err(RouteError::Overflow)
        );
    }
}
