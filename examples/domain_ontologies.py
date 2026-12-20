"""Verify a sensor reading with only the vocabularies this job needs."""

from seocho.domains import compose_domain


def main() -> None:
    reading = {
        "nodes": [
            {"id": "pump", "label": "PieceOfEquipment"},
            {"id": "probe", "label": "Sensor"},
            {"id": "reading", "label": "Observation"},
            {"id": "result", "label": "QuantityValue", "properties": {"value": 21.5}},
            {
                "id": "celsius",
                "label": "Unit",
                "properties": {"name": "degree Celsius"},
            },
        ],
        "relationships": [
            {"source": "pump", "type": "HAS_SENSOR", "target": "probe"},
            {"source": "probe", "type": "MADE_OBSERVATION", "target": "reading"},
            {"source": "reading", "type": "HAS_QUANTITY_VALUE", "target": "result"},
            {"source": "result", "type": "UNIT", "target": "celsius"},
        ],
    }
    for node in reading["nodes"]:
        node.setdefault("properties", {})["id"] = node["id"]
    for modules in ([], ["sosa"], ["sosa", "qudt"]):
        draft = compose_domain("manufacturing", include=modules)
        errors = draft.ontology.validate_extraction(reading, closed=True)
        print(f"{', '.join(draft.sources)}  {len(errors)} validation errors")
        if bool(errors) != ("qudt" not in modules):
            raise ValueError(f"Unexpected coverage for {modules}: {errors}")

    for rel in reading["relationships"]:
        edge = draft.ontology.relationships[rel["type"]]
        print(
            f"{edge.source} -[{rel['type']}]-> {edge.target}  {edge.same_as or 'local link'}"
        )


if __name__ == "__main__":
    main()
