# Verify the origin role before reusing a report

An assistant wants the number of items shipped from small sites in 2025,
grouped by origin region. The analyst and reviewer already agreed on the
origin role and allowed the year change in the [warehouse demo](../../src/seocho/cli/demo.py).
A second system now calls its link `shippedFrom`. Does that link still
identify the dispatch site?

Run the host check from the repository root with no external services.

```sh
uv run --locked python examples/r2rml/replay.py
```

The default receiver uses SQLite to simulate the link table. To run the
[SPARQL query](origin.rq) over the [R2RML mapping](origin.ttl), install
[Ontop CLI](https://github.com/ontop/ontop/releases/tag/ontop-5.5.0) and place a [DuckDB JDBC
driver](https://repo.maven.apache.org/maven2/org/duckdb/duckdb_jdbc/1.5.3.0/) matching the Python DuckDB version in the CLI's `jdbc/` directory.
Supply the executable from a trusted installation. The example was checked
on Linux with Java 17, Ontop 5.5.0 and DuckDB 1.5.3 (JDBC 1.5.3.0).

```sh
uv run --locked --extra duckdb python examples/r2rml/replay.py --ontop /path/to/ontop
```

Both runs should end with the same three decisions.

```text
Original confirmed_sql (('east', 30),)
Swapped HELD review the shipment-to-origin mapping
Restored confirmed_sql (('east', 30),)
```

## Why a count misses the swap

Only the receiver's view changes. It projects either `origin` or
`destination` as `site_id`. The predicate, mapping file and request stay
fixed. Both views cover two shipments, two sites and 80 items.

| Shipment | Items | Dispatch site | Destination |
| --- | ---: | --- | --- |
| 4 | 30 | 1 (small, east) | 2 (large, west) |
| 5 | 50 | 2 (large, west) | 1 (small, east) |

Filtering the swapped view for a small site would count 50 items in the
east. The host checks the complete shipment/site pairs against its dispatch
register **before** applying the segment filter. Row order can change.
A missing, repeated or reassigned pair stops the read.

## Trust and limits

The [host](replay.py) previews the current approval, checks both the
grouping and filter roles, then asks for fresh links. The approved SQLite
report supplies the answer through [confirmed execution](../../docs/GRAPH_RAG_AGENT_HANDOFF_SPEC.md#confirm-a-saved-report-before-reuse).
Matching links cannot authorize a report or restore a withdrawn approval.
Restoring the view is an explicit fixture change. There is no automatic repair.

The fixture gives the host permission to read both copies. It keeps raw
identifiers inside that boundary. Use aligned snapshots and an independent,
authorized register. If both systems share the same wrong definition, or
every origin happens to equal its destination, these pairs cannot reveal
the mistake. This check covers the observed links only. It cannot certify
future rows, other attributes or a user's intent. It reads the whole scoped
cohort into memory and starts a fresh CLI process for each live check.
