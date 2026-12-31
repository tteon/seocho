"""Run in an Auto Ontology environment with SEOCHO on the Python path. No DB writes."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any


def _analysis(
    doc: dict[str, Any], analysis_id: str
) -> tuple[str, set[tuple[str, str, str, str]]]:
    """Read one native statement and its declared physical column set."""
    (db,) = doc["data_layer"]["databases"]
    (row,) = (
        a for a in doc["semantic_layer"]["custom_analyses"] if a["id"] == analysis_id
    )
    sql = row["sql"].strip()
    refs = set(row["sql_column_is"])
    if (
        not analysis_id.strip()
        or not sql
        or not refs
        or len(refs) != len(row["sql_column_is"])
    ):
        raise ValueError("Incomplete analysis")
    columns = {}
    for schema in db["schemas"]:
        for table in schema["tables"]:
            for col in table["columns"]:
                key = col["id"]
                if key not in refs:
                    continue
                if not key.strip() or key in columns:
                    raise ValueError("Ambiguous column")
                columns[key] = (
                    schema["database_name"],
                    schema["name"],
                    table["name"],
                    col["name"],
                )
    paths = {columns[key] for key in refs}
    if len(paths) != len(refs) or not all(
        part.strip() for path in paths for part in path
    ):
        raise ValueError("Incomplete column paths")
    return sql, paths


def compare_analysis(
    converted: dict[str, Any],
    exported: dict[str, Any],
    converted_id: str,
    exported_id: str,
) -> str:
    """Use the operator's ID pair. Never select an analysis by name or return SQL."""
    try:
        expected, before = _analysis(converted, converted_id)
        actual, after = _analysis(exported, exported_id)
    except (KeyError, TypeError, ValueError):
        return "UNVERIFIED"
    if expected != actual:
        return "SQL_CHANGED"
    if before != after:
        return "COLUMNS_CHANGED"
    return "MATCHED_TEXT_AND_COLUMNS"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("start")
    parser.add_argument("end")
    parser.add_argument("attribute")
    parser.add_argument("--exported", type=Path, help="Matching AO native export")
    parser.add_argument("--converted", type=Path, help="Native YAML sent to AO")
    parser.add_argument(
        "--analysis-ids",
        nargs=2,
        metavar=("CONVERTED_ID", "EXPORTED_ID"),
        help="Check one reviewed ID pair before showing a path",
    )
    args = parser.parse_args()
    if args.analysis_ids and not (args.converted and args.exported):
        parser.error("--analysis-ids requires --converted and --exported")
    try:
        import yaml

        if not args.converted:
            from ossie_nvidia_auto_ontology import convert_ossie_to_auto_ontology

        from seocho.semantic_layer.ossie_import import ImportAudit, Reference
        from auto_ontology.server.model_interchange.schemas import (
            AutoOntologyModelDocument,
        )
    except ModuleNotFoundError as exc:
        parser.error(
            f"Missing {exc.name}. Use the Auto Ontology server environment with "
            "its NVIDIA Ossie converter and the SEOCHO source checkout. "
            "See examples/auto_ontology/README.md."
        )

    def native(content: str) -> dict[str, Any]:
        # Apply AO defaults, including use_in_join_paths, through its own schema.
        try:
            doc = AutoOntologyModelDocument.model_validate(yaml.safe_load(content))
        except (ValueError, yaml.YAMLError):
            parser.error("Invalid native Auto Ontology document")
        return doc.model_dump(mode="json")

    source = yaml.safe_load(args.source.read_text(encoding="utf-8"))
    if args.converted:
        converted = native(args.converted.read_text(encoding="utf-8"))
    else:
        model = source
        if "ontology_mappings" in source:
            (mapping,) = source["ontology_mappings"]
            model = mapping["semantic_model"]
        converted = native(
            convert_ossie_to_auto_ontology(yaml.safe_dump(model, sort_keys=False))
        )
    exported = (
        native(args.exported.read_text(encoding="utf-8")) if args.exported else None
    )
    extra = {}
    if args.analysis_ids and exported is not None:
        check = compare_analysis(converted, exported, *args.analysis_ids)
        if check != "MATCHED_TEXT_AND_COLUMNS":
            print(json.dumps({"analysis_check": check}))
            raise SystemExit(1)
        extra["analysis_check"] = check

    audit = ImportAudit(
        source,
        converted,
        exported=exported,
        workspace_id="offline",
        dataset_id="example",
        revision="local",
    )
    result = audit.inspect(Reference("group/0", args.start, args.end, args.attribute))
    print(
        json.dumps(
            {"projection_changed": audit.projection_changed, **asdict(result), **extra},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
