"""Run in an Auto Ontology environment with SEOCHO on the Python path. No DB writes."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("start")
    parser.add_argument("end")
    parser.add_argument("attribute")
    parser.add_argument("--exported", type=Path, help="Matching AO native export")
    args = parser.parse_args()
    try:
        import yaml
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
        doc = AutoOntologyModelDocument.model_validate(yaml.safe_load(content))
        return doc.model_dump(mode="json")

    source = yaml.safe_load(args.source.read_text(encoding="utf-8"))
    model = source
    if "ontology_mappings" in source:
        (mapping,) = source["ontology_mappings"]
        model = mapping["semantic_model"]
    audit = ImportAudit(
        source,
        native(convert_ossie_to_auto_ontology(yaml.safe_dump(model, sort_keys=False))),
        exported=native(args.exported.read_text(encoding="utf-8"))
        if args.exported
        else None,
        workspace_id="offline",
        dataset_id="example",
        revision="local",
    )
    result = audit.inspect(Reference("group/0", args.start, args.end, args.attribute))
    print(
        json.dumps(
            {"projection_changed": audit.projection_changed, **asdict(result)}, indent=2
        )
    )


if __name__ == "__main__":
    main()
