"""Synthetic projections and DB-API contracts. No service or model required."""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from runpy import run_path
from typing import Any
from unittest.mock import MagicMock

import pytest

from seocho.memory.agent import Access, Scope
from seocho.semantic_layer.sql_router import Router
from seocho.semantic_layer.ossie_import import Binding, ImportAudit, Reference
from seocho.semantic_layer.report_paths import Column, Lookup, resolve
from seocho.semantic_layer.role_sql import Catalog, Clarify, CompositeEdge, Edge, Field
from seocho.semantic_layer.verified_sql import Dataset, compile_plan


CITY = Reference("sales/group/0", "orders", "customers", "city")
SCOPE = dict(workspace_id="acme", dataset_id="sales", revision="r1")
PAIR = (("buyer", "id"), ("tenant", "org"))


def documents(*, composite: bool = False, parallel: bool = False) -> tuple[dict, dict]:
    primary = ["org", "id"] if composite else ["id"]
    tables, terms, datasets = [], [], []
    for name, pk, fields in (
        ("orders", ["id"], ["id", "tenant", "buyer", "billing"]),
        ("customers", primary, ["id", "org", "city"]),
    ):
        columns = [dict(id=f"{name}.{c}", name=c) for c in fields]
        tables.append(dict(name=name, id=name, pk=pk, columns=columns))
        terms.append(
            dict(
                name=name,
                represents=[name],
                columns_attributes=[
                    dict(id="a" + c["id"], column_id=c["id"], name=c["name"])
                    for c in columns
                ],
            )
        )
        datasets.append(
            dict(
                name=name,
                source="db.public." + name,
                primary_key=pk,
                fields=[dict(name=c, expression={"sql": c}) for c in fields],
            )
        )

    relationships, joins, physical, semantic = [], [], [], []
    roles = {"buyer_role": PAIR if composite else PAIR[:1]}
    if parallel:
        roles["bill_to"] = (("billing", "id"),)
    for role, pairs in roles.items():
        relationships.append(
            {
                "name": role,
                "from": "orders",
                "to": "customers",
                "from_columns": [x for x, _ in pairs],
                "to_columns": [y for _, y in pairs],
            }
        )
        if role == "buyer_role":
            joins.append(
                dict(
                    source_table_id="orders",
                    target_table_id="customers",
                    join_columns=[dict(source=x, target=y) for x, y in pairs],
                )
            )
        for left, right in pairs:
            physical.append(
                dict(
                    source_column_id="orders." + left,
                    target_column_id="customers." + right,
                )
            )
            semantic.append(
                dict(
                    column_id="orders." + left,
                    column_attribute_id="acustomers." + right,
                    use_in_join_paths=True,
                    join_verified=None,
                )
            )
    schema = dict(name="public", database_name="db", tables=tables)
    return dict(datasets=datasets, relationships=relationships), dict(
        data_layer=dict(
            databases=[dict(schemas=[schema])], joins=joins, foreign_keys=physical
        ),
        semantic_layer=dict(terms=terms, semantic_fks=semantic),
    )


def database(*, mandatory: bool = True, composite: bool = False) -> Any:
    db = MagicMock(autocommit=False)
    cursor = db.cursor.return_value
    cursor.fetchone.side_effect = [
        ("on", "repeatable read"),
        ("db",),
        ("on", "repeatable read"),
    ]
    x, y = (["tenant", "buyer"], ["org", "id"]) if composite else (["buyer"], ["id"])
    cursor.fetchall.side_effect = [
        [
            ("db", "public", "orders", "public", "customers", x, y, mandatory),
            (
                "db",
                "public",
                "orders",
                "public",
                "customers",
                ["billing"],
                ["id"],
                True,
            ),
        ],
        [("id", "int4", True), ("buyer", "int4", False), ("tenant", "int4", False)],
        [("org", "int4", composite), ("id", "int4", True), ("city", "text", False)],
    ]
    return db


def dataset(edge: Edge | CompositeEdge, name: str = "buyer_role") -> Dataset:
    catalog = Catalog(
        "r1",
        {name: edge},
        {"region": Field("customers", "city", (name,), "TEXT", "approved")},
        {},
    )
    return Dataset("acme", "sales", "orders", "id", catalog)


def test_postgres_composite_remains_one_role() -> None:
    source, ao = documents(composite=True)
    db = database(composite=True)
    audit = ImportAudit(source, ao, exported=deepcopy(ao), db=db, **SCOPE)
    finding = audit.inspect(CITY)
    assert finding.selected == ("buyer_role",)
    assert finding.candidates[0][0].pairs == PAIR
    assert (
        finding.check_hint(
            (
                dict(
                    source_database="db",
                    source_schema="public",
                    source_table="orders",
                    source_column="buyer",
                    target_database="db",
                    target_schema="public",
                    target_table="customers",
                    target_column="id",
                ),
            )
        )
        == "PARTIAL_COMPOSITE"
    )
    data = dataset(CompositeEdge("orders", "customers", PAIR))
    col = audit.report_column(data, CITY)
    plan = resolve(data, Lookup("r1", (col,), ((col, "East"),)))
    bound = compile_plan(db, data, plan, (("region", "TEXT"),))
    assert bound.sql.count("LEFT JOIN") == 1
    assert 'a0."buyer" = a1."id" AND a0."tenant" = a1."org"' in bound.sql
    assert bound.args == ("East",)
    with pytest.raises(Clarify, match="keys differ"):
        audit.report_column(dataset(Edge("orders", "buyer", "customers", "id")), CITY)


@pytest.mark.parametrize("authorized", [False, True])
def test_imported_column_obeys_router_evidence_access(authorized: bool) -> None:
    source, ao = documents(composite=True)
    db = database(composite=True)
    audit = ImportAudit(source, ao, exported=ao, db=db, **SCOPE)
    data = dataset(CompositeEdge("orders", "customers", PAIR))
    lookup = Lookup("r1", (audit.report_column(data, CITY),))
    scope = Scope("acme", "reader", "analyst", "session")
    sources = {"sales", "approved"} if authorized else {"sales"}
    router = Router(lambda _: Access("v1", frozenset(sources)))
    expected = (("region", "TEXT"),)
    cursor = db.cursor.return_value
    if not authorized:
        with pytest.raises(PermissionError):
            router.run(scope, db, data, expected, lookup=lookup)
        cursor.fetchmany.assert_not_called()
        return
    cursor.fetchone.side_effect = [
        ("on", "repeatable read"),  # compilation
        ("on", "repeatable read"),  # execution
        None,  # grain guard
    ]
    cursor.description = [("region",)]
    cursor.fetchmany.return_value = [("East",)]
    report = router.run(scope, db, data, expected, lookup=lookup)
    assert report.route == "role_sql" and report.rows == (("East",),)
    assert report.paths == (("buyer_role",),)
    assert report.usage.model_calls == 0


def test_parallel_roles_require_independent_current_approval() -> None:
    source, ao = documents(parallel=True)
    audit = ImportAudit(source, ao, db=database(), exported=ao, **SCOPE)
    result = audit.inspect(CITY)
    assert result.status == "AMBIGUOUS_PATH" and result.selected is None
    assert len(result.candidates) == 2
    assert "NO_GROUPED_JOIN" in result.candidates[0][0].flags
    pin = Binding(result.fingerprint, ("bill_to",))
    data = dataset(Edge("orders", "billing", "customers", "id"), "bill_to")
    assert audit.report_column(data, CITY, pin) == Column(
        "customers", "city", ("bill_to",)
    )
    assert (
        audit.inspect(replace(CITY, occurrence="sales/filter/0"), pin).status
        == "STALE_BINDING"
    )
    assert audit.inspect(CITY, replace(pin, path=("bogus",))).status == "STALE_BINDING"
    assert audit.inspect(CITY, budget=1).status == "SEARCH_LIMIT"
    assert audit.inspect(CITY, budget=1).candidates == ()
    for scope in SCOPE:
        changed = ImportAudit(
            source, ao, db=database(), exported=ao, **{**SCOPE, scope: "changed"}
        )
        assert changed.inspect(CITY, pin).status == "STALE_BINDING"
    with pytest.raises(Clarify, match="scope"):
        audit.report_column(replace(data, workspace_id="other"), CITY, pin)
    with pytest.raises(Clarify, match="AMBIGUOUS_PATH"):
        audit.report_column(data, CITY)


@pytest.mark.parametrize(
    "case",
    [
        "MISSING_PHYSICAL_FK",
        "MISSING_SEMANTIC_FK",
        "VETO",
        "NULLABLE_FK",
        "UNVERIFIED_FK",
        "UNRESOLVED_JOIN",
    ],
)
def test_insufficient_evidence_blocks_even_pinned(case: str) -> None:
    source, ao = documents()
    db = database(mandatory=case != "NULLABLE_FK") if case != "UNVERIFIED_FK" else None
    if case == "MISSING_PHYSICAL_FK":
        ao["data_layer"]["foreign_keys"].clear()
    if case == "MISSING_SEMANTIC_FK":
        ao["semantic_layer"]["semantic_fks"].clear()
    if case == "VETO":
        ao["semantic_layer"]["semantic_fks"][0]["join_verified"] = False
    if case == "UNRESOLVED_JOIN":
        ao["data_layer"]["joins"].clear()
    audit = ImportAudit(source, ao, db=db, exported=ao, **SCOPE)
    result = audit.inspect(CITY)
    assert result.status == "REVIEW"
    assert case in result.candidates[0][0].flags
    assert (
        audit.inspect(CITY, Binding(result.fingerprint, ("buyer_role",))).selected
        is None
    )


def test_export_ids_can_change_but_semantics_cannot() -> None:
    source, ao = documents()
    after = deepcopy(ao)
    layer = after["semantic_layer"]
    layer["terms"][1]["columns_attributes"][0]["id"] = "new-id"
    layer["semantic_fks"][0]["column_attribute_id"] = "new-id"
    pre = ImportAudit(source, ao, db=database(), **SCOPE)
    assert (
        pre.version
        == ImportAudit(source, ao, exported=after, db=database(), **SCOPE).version
    )
    with pytest.raises(Clarify):
        pre.report_column(dataset(Edge("orders", "buyer", "customers", "id")), CITY)
    layer["terms"][1]["columns_attributes"][2]["column_id"] = "customers.org"
    drift = ImportAudit(source, ao, exported=after, db=database(), **SCOPE)
    assert drift.projection_changed and drift.inspect(CITY).status == "REVIEW"
    assert (
        drift.inspect(
            CITY, Binding(pre.inspect(CITY).fingerprint, ("buyer_role",))
        ).status
        == "STALE_BINDING"
    )


def test_declared_direction_and_aliases() -> None:
    source, ao = documents()
    source["datasets"][0]["fields"][2]["name"] = "buyer_code"
    ao["semantic_layer"]["terms"][0]["columns_attributes"][2]["name"] = "buyer_code"
    source["relationships"][0].update(
        {
            "from": "customers",
            "to": "orders",
            "cardinality": "OneToMany",
            "from_columns": ["id"],
            "to_columns": ["buyer_code"],
        }
    )
    audit = ImportAudit(source, ao, db=database(), **SCOPE)
    assert audit.inspect(CITY).status == "PLAN"
    assert (
        audit.inspect(replace(CITY, attribute="amount")).status
        == "MISSING_TERM_OR_ATTRIBUTE"
    )
    assert (
        audit.inspect(Reference("reverse", "customers", "orders", "id")).status
        == "MISSING_PATH"
    )


def test_entity_identity_and_link() -> None:
    source, ao = documents()
    concepts, mappings = [], []
    for name, table in [("Sale", "orders"), ("Buyer", "customers")]:
        rels, links = [], []
        if name == "Sale":
            rels.append(
                dict(
                    name="client",
                    multiplicity="ManyToOne",
                    roles=[dict(concept="Buyer")],
                )
            )
            links.append(
                dict(
                    relationship="client",
                    object_mapping=dict(concept="Buyer", expression="orders.buyer"),
                )
            )
        obj = dict(expression=f"{table}.id")
        concepts.append(
            dict(
                type="EntityType", concept=name, identify_by=["id"], relationships=rels
            )
        )
        mappings.append(
            dict(
                concept=name,
                object_mappings=[obj],
                link_mappings=[dict(object_mapping=obj, children=links)],
            )
        )
    bundle = dict(
        ontology=concepts,
        ontology_mappings=[dict(semantic_model=source, concept_mappings=mappings)],
    )
    result = ImportAudit(bundle, ao, **SCOPE).inspect(
        Reference("group", "Sale", "Buyer", "city")
    )
    assert result.candidates[0][0].role == "client"
    assert result.status == "REVIEW"
    mappings[1]["object_mappings"][0]["expression"] = "customers.city"
    with pytest.raises(Clarify):
        ImportAudit(bundle, ao, **SCOPE)


def test_catalog_snapshot_and_composite_primary_key() -> None:
    source, ao = documents()
    db = database()
    db.cursor.return_value.fetchone.side_effect = [("off", "read committed")]
    with pytest.raises(Clarify, match="stable"):
        ImportAudit(source, ao, db=db, **SCOPE)
    data = dataset(CompositeEdge("orders", "customers", PAIR))
    db = database()
    db.cursor.return_value.fetchall()
    with pytest.raises(Clarify, match="complete target"):
        compile_plan(
            db,
            data,
            resolve(data, Lookup("r1", (Column("customers", "city"),))),
            (("region", "TEXT"),),
        )
    with pytest.raises(Clarify):
        CompositeEdge("orders", "customers", (("tenant", "id"), ("buyer", "id")))


def test_crossed_key_pairs_and_join_veto_are_not_evidence() -> None:
    source, ao = documents(composite=True)
    source["relationships"][0]["to_columns"].reverse()
    finding = ImportAudit(source, ao, db=database(composite=True), **SCOPE).inspect(
        CITY
    )
    assert finding.status == "REVIEW"
    assert "UNVERIFIED_FK" in finding.candidates[0][0].flags
    source["relationships"][0]["from_columns"].reverse()
    assert (
        ImportAudit(source, ao, db=database(composite=True), **SCOPE)
        .inspect(CITY)
        .status
        == "PLAN"
    )
    ao["semantic_layer"]["semantic_fks"][0]["use_in_join_paths"] = False
    assert (
        ImportAudit(source, ao, db=database(composite=True), **SCOPE)
        .inspect(CITY)
        .status
        == "REVIEW"
    )


def test_longer_route_survives_and_back_edge_cannot_repeat_a_table() -> None:
    source, ao = documents(composite=True)
    source["datasets"].append(
        dict(
            name="countries",
            source="db.public.countries",
            fields=[dict(name="id", expression={"sql": "id"})],
        )
    )
    ao["data_layer"]["databases"][0]["schemas"][0]["tables"].append(
        dict(
            id="countries",
            name="countries",
            pk=["id"],
            columns=[dict(id="country", name="id")],
        )
    )
    ao["semantic_layer"]["terms"].append(
        dict(
            name="countries",
            represents=["countries"],
            columns_attributes=[dict(id="country-key", name="id", column_id="country")],
        )
    )
    for role, start, end in (
        ("home", "customers", "countries"),
        ("direct", "orders", "countries"),
        ("loop", "customers", "orders"),
    ):
        source["relationships"].append(
            {
                "name": role,
                "from": start,
                "to": end,
                "from_columns": ["id"],
                "to_columns": ["id"],
            }
        )
    result = ImportAudit(source, ao, **SCOPE).inspect(
        Reference("group", "orders", "countries", "id")
    )
    assert result.status == "AMBIGUOUS_PATH"
    assert [[h.relationship for h in p] for p in result.candidates] == [
        ["buyer_role", "home"],
        ["direct"],
    ]
    from seocho.semantic_layer.reviewed_import import (
        PathError,
        Selection,
        resolve_roles,
    )

    source["relationships"] = [
        r for r in source["relationships"] if r["name"] != "home"
    ]
    saved = Selection(
        Reference("group", "orders", "countries", "id"), ("buyer_role", "home")
    )
    with pytest.raises(PathError, match="E_INVALID_PATH_BINDING") as failure:
        resolve_roles(ImportAudit(source, ao, **SCOPE), (saved,))
    assert failure.value.step == 2
    # Model the hint comparator separately so partial keys cannot mask a later error.
    plan = replace(result, status="PLAN", selected=("buyer_role", "home"))
    first = dict(
        source_database="db",
        source_schema="public",
        source_table="orders",
        source_column="buyer",
        target_database="db",
        target_schema="public",
        target_table="customers",
        target_column="id",
    )
    assert plan.check_hint((first, first)) == "ROUTE_MISMATCH"
    second = dict(first, source_table="customers", target_table="countries")
    assert plan.check_hint((first, second)) == "ROLE_MISMATCH"


def test_even_a_local_field_requires_the_right_database() -> None:
    source, ao = documents()
    db = database()
    db.cursor.return_value.fetchone.side_effect = [
        ("on", "repeatable read"),
        ("different",),
    ]
    audit = ImportAudit(source, ao, exported=ao, db=db, **SCOPE)
    data = Dataset(
        "acme",
        "sales",
        "orders",
        "id",
        Catalog(
            "r1", {}, {"local": Field("orders", "id", (), "INTEGER", "approved")}, {}
        ),
    )
    with pytest.raises(Clarify, match="fact table"):
        audit.report_column(data, Reference("group", "orders", "orders", "id"))


@pytest.mark.parametrize(
    "case", ["alias", "cardinality", "duplicate", "multi_table", "expression", "empty"]
)
def test_invalid_imports_are_not_repaired(case: str) -> None:
    source, ao = documents()
    if case == "alias":
        source["datasets"][0]["source"] = "db.other.orders"
    elif case == "cardinality":
        source["relationships"][0]["cardinality"] = "ManyToMany"
    elif case == "duplicate":
        source["relationships"] *= 2
    elif case == "multi_table":
        ao["semantic_layer"]["terms"][0]["represents"].append("customers")
    elif case == "expression":
        source["datasets"][0]["fields"][2]["expression"] = {"sql": "lower(buyer)"}
    else:
        source["relationships"][0]["to_columns"] = []
    with pytest.raises(Clarify):
        ImportAudit(source, ao, **SCOPE)


def hint(source: str, target: str) -> dict:
    return dict(
        source_database="db",
        source_schema="public",
        source_table="orders",
        source_column=source,
        target_database="db",
        target_schema="public",
        target_table="customers",
        target_column=target,
    )


def test_grouped_hints_require_every_pair_once() -> None:
    source, ao = documents(composite=True)
    finding = ImportAudit(
        source, ao, exported=ao, db=database(composite=True), **SCOPE
    ).inspect(CITY)
    x, y = (hint(*pair) for pair in PAIR)
    assert finding.check_hint((y, x)) == "KEYS_MATCH"
    assert finding.check_hint((x, x)) == "ROUTE_MISMATCH"
    assert finding.check_hint((x, hint("tenant", "id"))) == "ROLE_MISMATCH"
    assert finding.check_hint((dict(x, source_schema="private"),)) == "ROUTE_MISMATCH"
    assert finding.check_hint((dict(x, target_column=[]),)) == "INVALID_HINT"
    raw: Any = "JOIN customers ON true"
    assert finding.check_hint((raw,)) == "INVALID_HINT"


def test_imported_report_checks_every_occurrence_on_current_snapshot() -> None:
    from seocho.semantic_layer.ossie_import import ImportedColumn, ImportedReport

    source, ao = documents(composite=True)
    db = database(composite=True)
    cursor = db.cursor.return_value
    cursor.fetchone.side_effect = [
        ("on", "repeatable read"),
        ("db",),
        ("on", "repeatable read"),
        ("on", "repeatable read"),
        None,
    ]
    cursor.description = [("region",)]
    cursor.fetchmany.return_value = [("East",)]
    data = dataset(CompositeEdge("orders", "customers", PAIR))
    scope = Scope("acme", "reader", "analyst", "session")
    router = Router(lambda _: Access("v1", frozenset({"sales", "approved"})))
    audit = ImportAudit(source, ao, exported=ao, db=database(composite=True), **SCOPE)
    pin = Binding(audit.inspect(CITY).fingerprint, ("buyer_role",))
    group = ImportedColumn(CITY, pin, hints=(hint("billing", "id"),))
    selection = ImportedColumn(
        replace(CITY, occurrence="sales/filter/0"), hints=(hint("buyer", "id"),)
    )
    request = ImportedReport(
        source=source,
        converted=ao,
        exported=ao,
        fields=(group,),
        filters=((selection, "East"),),
        **SCOPE,
    )
    report = router.run(
        scope,
        db,
        data,
        (("region", "TEXT"),),
        imported=request,
        required_filters=("region",),
    )
    assert report.route == "imported_sql" and report.rows == (("East",),)
    assert report.usage.model_calls == 0 and report.usage.memory_reads == 0
    assert [(h.occurrence, h.status, h.path) for h in report.hint_checks] == [
        ("sales/group/0", "ROLE_MISMATCH", ("buyer_role",)),
        ("sales/filter/0", "PARTIAL_COMPOSITE", ("buyer_role",)),
    ]
    assert "billing" not in repr(report)
    sql, args = cursor.execute.call_args.args
    assert sql.count("LEFT JOIN") == 1 and "billing" not in sql
    assert 'a0."buyer" = a1."id" AND a0."tenant" = a1."org"' in sql
    assert "East" not in sql and args == ("East",)


def test_imported_report_fails_closed_on_missing_authority() -> None:
    from seocho.semantic_layer.ossie_import import ImportedColumn, ImportedReport

    source, ao = documents(parallel=True)
    audit = ImportAudit(source, ao, exported=ao, db=database(), **SCOPE)
    pin = Binding(audit.inspect(CITY).fingerprint, ("buyer_role",))
    group = ImportedColumn(CITY, pin, (hint("billing", "id"),))
    other = replace(CITY, occurrence="sales/filter/0")
    request = ImportedReport(
        source=source, converted=ao, exported=ao, fields=(group,), **SCOPE
    )
    scope = Scope("acme", "reader", "analyst", "session")
    router = Router(lambda _: Access("v1", frozenset({"sales", "approved"})))
    data = dataset(Edge("orders", "buyer", "customers", "id"))
    expected = (("region", "TEXT"),)
    for req, why in (
        (
            replace(request, filters=((ImportedColumn(other), "East"),)),
            "AMBIGUOUS_PATH",
        ),
        (
            replace(request, filters=((ImportedColumn(other, pin), "East"),)),
            "STALE_BINDING",
        ),
        (replace(request, filters=((group, "East"),)), "occurrence"),
        (replace(request, fields=()), "shape"),
        (replace(request, fields=(group,) * 9), "shape"),
        (replace(request, workspace_id="foreign"), "scope"),
        (replace(request, revision="stale"), "scope"),
        (request, "missing required filters"),
    ):
        db = database()
        with pytest.raises(Clarify, match=why):
            router.run(
                scope, db, data, expected, imported=req, required_filters=("region",)
            )
        db.cursor.return_value.fetchmany.assert_not_called()
    db = database()
    with pytest.raises(Clarify, match="one route"):
        router.run(scope, db, data, expected, imported=request, lookup=Lookup("r1", ()))
    db.cursor.assert_not_called()
    with pytest.raises(PermissionError):
        Router(lambda _: Access("v1", frozenset())).run(
            scope, db, data, expected, imported=request
        )
    db.cursor.assert_not_called()
    with pytest.raises(PermissionError):
        Router(lambda _: Access("v1", frozenset({"sales"}))).run(
            scope, db, data, expected, imported=request
        )
    db.cursor.return_value.fetchmany.assert_not_called()


def test_discovery_requires_agreement_of_both_catalogs() -> None:
    from seocho.semantic_layer.ossie_import import ImportedColumn, ImportedReport

    source, ao = documents()
    data = dataset(Edge("orders", "buyer", "customers", "id"))
    req = ImportedReport(
        source=source,
        converted=ao,
        exported=ao,
        fields=(ImportedColumn(CITY),),
        **SCOPE,
    )
    assert req.plan(database(), data)[1][0].status == "NO_HINT"
    # A role missing from the import can still make the host catalog ambiguous.
    edges = {
        **data.catalog.edges,
        "bill_to": Edge("orders", "billing", "customers", "id"),
    }
    both = replace(data, catalog=replace(data.catalog, edges=edges))
    with pytest.raises(Clarify, match="ambiguous"):
        req.plan(database(), both)
    wrong = ImportedColumn(CITY, hints=(hint("billing", "id"),))
    with pytest.raises(Clarify, match="ROLE_MISMATCH"):
        replace(req, fields=(wrong,)).plan(database(), data)
    # A renderer changing values cannot pass an equality check.
    for adjustment in ({"trim": True}, {"method": "normalize"}):
        changed = ImportedColumn(CITY, hints=(dict(hint("buyer", "id"), **adjustment),))
        with pytest.raises(Clarify, match="UNSUPPORTED_HINT"):
            replace(req, fields=(changed,)).plan(database(), data)


def test_resolve_each_occurrence_before_classifying_ambiguity() -> None:
    from seocho.semantic_layer.reviewed_import import (
        PathError,
        Selection,
        resolve_roles,
    )

    source, ao = documents(parallel=True)
    group = Selection(CITY, ("buyer_role",))
    where = Selection(replace(CITY, occurrence="filter"), ("bill_to",))
    for _ in range(2):
        source["relationships"].reverse()
        audit = ImportAudit(source, ao, **SCOPE)
        cols = resolve_roles(audit, (group,), where)
        assert [c.binding.path for c in cols if c.binding] == [group.path, where.path]
        with pytest.raises(PathError, match="E_AMBIGUOUS_PATH"):
            resolve_roles(audit, (group,), replace(where, path=None))
        with pytest.raises(PathError, match="E_INVALID_PATH_BINDING") as failure:
            resolve_roles(
                audit, (replace(group, path=None),), replace(where, path=("gone",))
            )
        assert (failure.value.reference, failure.value.step) == (where.reference, 1)
        with pytest.raises(PathError, match="E_INVALID_QUERY"):
            resolve_roles(audit, (group,), group)
        with pytest.raises(PathError, match="E_NAME_NOT_FOUND"):
            resolve_roles(
                audit,
                (replace(group, path=None),),
                Selection(replace(CITY, occurrence="x", attribute="unknown")),
            )


def test_no_fallback_and_dimension_before_filter() -> None:
    from seocho.semantic_layer.reviewed_import import (
        PathError,
        Selection,
        resolve_roles,
    )

    source, ao = documents()
    missing = Selection(CITY, ("bill_to",))
    where = replace(missing, reference=replace(CITY, occurrence="filter"))
    audit = ImportAudit(source, ao, **SCOPE)
    with pytest.raises(PathError, match="E_INVALID_PATH_BINDING"):
        resolve_roles(audit, (missing,), where)
    source["relationships"].clear()
    audit = ImportAudit(source, ao, **SCOPE)
    with pytest.raises(PathError, match="E_NO_PATH") as failure:
        resolve_roles(audit, (missing,), where)
    assert failure.value.reference == CITY
    local = Selection(replace(CITY, end="orders", attribute="id"))
    with pytest.raises(PathError, match="E_UNSUPPORTED_FILTER_PATH"):
        resolve_roles(audit, (local,), where)


def test_reviewed_import_requires_an_approved_key_and_explicit_role() -> None:
    from seocho.semantic_layer.reviewed_import import ReviewedImport, Selection
    from seocho.semantic_layer.sql_handoff import REVIEW
    from seocho.semantic_layer.sql_router import Report, Usage
    from seocho.semantic_layer.verified_sql import Plan

    source, ao = documents()
    data = dataset(Edge("orders", "buyer", "customers", "id"))
    scope = Scope("acme", "reader", "analyst", "session")
    report = ReviewedImport(
        **SCOPE,
        key="approved",
        dimensions=(Selection(CITY, ("buyer_role",)),),
        metric="sales",
        unit="USD",
        output=(("region", "TEXT"), ("sales", "INTEGER")),
    )
    router = MagicMock(spec=Router)
    router.memory = MagicMock()
    router.policy = MagicMock(
        return_value=Access("v1", frozenset({"sales", REVIEW, "approved"}))
    )
    plan = Plan("r1", ("region",), (), "sales", "USD")

    def preview(*args, usage, **kwargs):
        usage.memory_reads += 1
        return "review"

    router.preview.side_effect = preview
    router.run.return_value = Report(
        "confirmed_sql",
        "acme",
        plan,
        report.output,
        (),
        (),
        (),
        "binding",
        (),
        None,
        None,
        Usage(memory_reads=3),
    )

    def run(item):
        return item.run(
            router, scope, database(), data, source=source, converted=ao, exported=ao
        )

    with pytest.raises(PermissionError):
        run(replace(report, workspace_id="elsewhere"))
    with pytest.raises(Clarify, match="explicit"):
        run(replace(report, dimensions=(Selection(CITY),)))
    with pytest.raises(Clarify, match="keys differ"):
        data = dataset(Edge("orders", "billing", "customers", "id"))
        run(report)
    router.preview.assert_not_called()
    router.run.assert_not_called()
    data = dataset(Edge("orders", "buyer", "customers", "id"))
    source["datasets"][1]["description"] = "A new description"
    result = run(report)
    assert router.preview.call_args.kwargs["previous"] == "approved"
    assert router.run.call_args.kwargs["confirmed"].requested == plan
    assert result.usage.memory_reads == 4


def test_named_constraints_cannot_supply_partial_or_spliced_evidence() -> None:
    source, ao = documents(composite=True)
    left, right = ao["data_layer"]["foreign_keys"]
    left["constraint_name"] = right["constraint_name"] = "fk_buyer"
    matching = ImportAudit(source, ao, db=database(composite=True), **SCOPE)
    assert matching.inspect(CITY).status == "PLAN"
    for changed in ("other", None):
        right["constraint_name"] = changed
        finding = ImportAudit(source, ao, db=database(composite=True), **SCOPE).inspect(
            CITY
        )
        assert finding.status == "REVIEW"
        assert "MISSING_PHYSICAL_FK" in finding.candidates[0][0].flags
    # A complete DB constraint on the smaller key does not split AO's larger one.
    right["constraint_name"] = "fk_buyer"
    single, projection = documents()
    projection["data_layer"]["foreign_keys"] = [left, right]
    finding = ImportAudit(single, projection, db=database(), **SCOPE).inspect(CITY)
    assert "MISSING_PHYSICAL_FK" in finding.candidates[0][0].flags


EXAMPLE = Path(__file__).resolve().parents[2] / "examples/audit_ossie_import.py"


def test_analysis_readback_is_separate_from_path_approval() -> None:
    compare = run_path(str(EXAMPLE))["compare_analysis"]
    source, submitted = documents()
    sql = "SELECT COUNT(id) * 1e0 / COUNT(DISTINCT buyer) FROM orders"
    submitted["semantic_layer"]["custom_analyses"] = [
        dict(id="ratio", sql=sql, sql_column_is=["orders.id", "orders.buyer"])
    ]
    live = deepcopy(submitted)
    analyses = live["semantic_layer"]["custom_analyses"]
    saved = analyses[0]
    saved.update(id="live", sql=sql.replace(" * 1e0", ""))
    # A path check cannot attest to a calculation made on the same columns.
    audit = ImportAudit(source, submitted, exported=live, **SCOPE)
    assert not audit.projection_changed
    assert compare(submitted, live, "ratio", "live") == "SQL_CHANGED"
    assert compare(submitted, live, "ratio", "ratio") == "UNVERIFIED"

    # The export may renumber IDs and reorder dependencies.
    db = live["data_layer"]["databases"][0]
    db["schemas"][0]["tables"][0]["columns"][0]["id"] = "new-id"
    saved.update(sql="  " + sql + "\n", sql_column_is=["orders.buyer", "new-id"])
    assert compare(submitted, live, "ratio", "live") == "MATCHED_TEXT_AND_COLUMNS"
    saved["sql_column_is"] = ["new-id", "orders.billing"]
    assert compare(submitted, live, "ratio", "live") == "COLUMNS_CHANGED"
    for refs in ([], ["unknown"], ["new-id", "new-id"]):
        saved["sql_column_is"] = refs
        assert compare(submitted, live, "ratio", "live") == "UNVERIFIED"
    saved["sql_column_is"] = ["new-id", "orders.buyer"]
    saved["sql"] = " "
    assert compare(submitted, live, "ratio", "live") == "UNVERIFIED"
    saved["sql"] = sql
    other = dict(saved, id="unrelated", sql="SELECT 2")
    analyses.append(other)
    assert compare(submitted, live, "ratio", "live") == "MATCHED_TEXT_AND_COLUMNS"
    live["data_layer"]["databases"].append(deepcopy(db))
    assert compare(submitted, live, "ratio", "live") == "UNVERIFIED"
    live["data_layer"]["databases"].pop()
    analyses.append(deepcopy(saved))
    assert compare(submitted, live, "ratio", "live") == "UNVERIFIED"


@pytest.mark.parametrize("flag", ["--converted", "--exported"])
def test_analysis_check_requires_both_snapshots(
    flag: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["audit", "model", "orders", "customers", "city", flag, "native"]
    monkeypatch.setattr("sys.argv", [*args, "--analysis-ids", "ratio", "live"])
    with pytest.raises(SystemExit) as exc:
        run_path(str(EXAMPLE), run_name="__main__")
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert "requires --converted and --exported" in captured.err
    assert not captured.out
