//! Disposable DozerDB fixtures only. See the graph handoff spec for layout.
use neo4rs::{ConfigBuilder, Graph};
use seocho_graph::{
    routing::{CallerLimit, Manifest, Pool, RouteError, Router, Shard},
    Error,
};
use seocho_query::cypher::Selection;
use serde_json::json;
use std::{cell::Cell, env, sync::Arc, time::Duration};

type TestResult<T> = Result<T, Box<dyn std::error::Error>>;
const BUDGET: Duration = Duration::from_secs(15);

async fn pool(instance: &str, database: &str) -> TestResult<Arc<Pool>> {
    let port = env::var(format!("PORT_{instance}"))?.parse::<u16>()?;
    // Deliberately leave the driver's default database at neo4j. The reader
    // must use the explicit database, including for the east partition.
    let graph = Graph::connect(
        ConfigBuilder::default()
            .uri(format!("bolt://127.0.0.1:{port}"))
            .user("neo4j")
            .password(env::var(format!("KEY_{instance}"))?)
            .max_connections(4)
            .fetch_size(1)
            .build()?,
    )
    .await?;
    Pool::new(instance.into(), database.into(), graph, 4).map_err(|e| format!("{e:?}").into())
}

fn router(
    pools: &[Arc<Pool>; 2],
    workspaces: [&str; 2],
    width: usize,
    batch: bool,
) -> TestResult<Router> {
    let binding = serde_json::from_value(json!({
        "definition_id":"pages","version":"1","source":"Library","source_role":"owner",
        "relationship":"PRINTED","target":"Edition","target_role":"edition",
        "metric":{"sum":"pages"},"required_filters":["state"]
    }))?;
    let shards = ["west", "east"]
        .into_iter()
        .zip(workspaces)
        .zip(pools)
        .map(|((id, ws), p)| Shard {
            id: id.into(),
            workspace: ws.into(),
            replicas: vec![Arc::clone(p)],
        })
        .collect();
    let manifest = Manifest {
        binding,
        shards,
        snapshot: "seed".into(),
        unit: "pages".into(),
    };
    let caller = CallerLimit::new(2).map_err(|e| format!("{e:?}"))?;
    Router::new(manifest, &["west", "east"], caller)
        .and_then(|r| r.scheduling(width, batch))
        .map_err(|e| format!("{e:?}").into())
}

#[tokio::test]
#[ignore = "requires four seeded local DozerDB instances"]
async fn live_routes() -> TestResult<()> {
    let selection: Selection = serde_json::from_value(json!({
        "definition_id":"pages","version":"1","role":"owner","entity":"North","filters":{"state":"issued"}
    }))?;
    let shared = pool("shared", "neo4j").await?;
    let layouts = [
        [Arc::clone(&shared), shared],
        [pool("multi", "neo4j").await?, pool("multi", "east").await?],
        [pool("left", "neo4j").await?, pool("right", "neo4j").await?],
    ];
    for (i, pools) in layouts.iter().enumerate() {
        for (a, b, n) in [("a32", "b32", 32_i64), ("a2048", "b2048", 2048)] {
            let oracle = n * (n + 1) / 2;
            for (width, batch) in [(1, false), (1, true), (2, true)] {
                eprintln!("layout {i}, n {n}, width {width}, batch {batch}");
                let r = router(pools, [a, b], width, batch)?;
                let report = r
                    .execute(&selection, BUDGET, |t| t.snapshot == "seed")
                    .await
                    .map_err(|e| format!("{e:?}"))?;
                assert_eq!(report.total, oracle * 3);
                assert_eq!(report.parts[0].1, oracle);
                assert_eq!(report.parts[1].1, oracle * 2);
                assert_eq!(
                    report.statements.len(),
                    if i == 0 && batch && width == 1 { 1 } else { 2 }
                );
                assert_eq!(
                    report
                        .statements
                        .iter()
                        .map(|s| s.shards.len())
                        .sum::<usize>(),
                    2
                );
                let miss = router(pools, [a, "missing"], width, batch)?;
                assert_eq!(
                    miss.execute(&selection, BUDGET, |_| true).await,
                    Err(RouteError::Read(Error::UnknownEntity))
                );
                let grants = Cell::new(0);
                let result = r
                    .execute(&selection, BUDGET, |t| {
                        if t.shard == "west" {
                            grants.set(grants.get() + 1);
                            return grants.get() < 3;
                        }
                        true
                    })
                    .await;
                assert_eq!(result, Err(RouteError::DeniedOrStale));
                assert_eq!(grants.get(), 3);
            }
        }
    }
    // A missing physical database must never fall back to the default one.
    let broken = [Arc::clone(&layouts[0][0]), pool("multi", "absent").await?];
    let result = router(&broken, ["a32", "b32"], 2, false)?
        .execute(&selection, Duration::from_secs(2), |_| true)
        .await;
    assert!(matches!(
        result,
        Err(RouteError::Read(Error::Database | Error::Deadline))
    ));
    // Check the same handles again after both negative controls.
    let valid = router(&layouts[0], ["a32", "b32"], 2, false)?;
    let (a, b) = tokio::join!(
        valid.execute(&selection, BUDGET, |_| true),
        valid.execute(&selection, BUDGET, |_| true)
    );
    assert_eq!(a.map(|r| r.total), Ok(1584));
    assert_eq!(b.map(|r| r.total), Ok(1584));
    Ok(())
}
