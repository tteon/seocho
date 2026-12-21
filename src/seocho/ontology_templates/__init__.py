"""Curated starter ontologies, shipped as package data.

``seocho ontology clone <template>`` hands the user a reviewed, working
schema instead of a blank page. Templates are ordinary native documents —
cloning returns a draft (never persists on its own), and the draft flows
into ``ontology check`` / ``create`` like any import.

"""

from __future__ import annotations

from importlib import resources
from typing import Any, Dict, List

from ..domains.catalog import CATALOG, DOMAINS

TEMPLATES: Dict[str, str] = {
    # name -> one-line description shown by `seocho ontology templates`
    "quickstart": "Minimal company/person/product schema (the seocho run quickstart).",
    **{name: CATALOG[keys[0]].title for name, keys in DOMAINS.items()},
}

# Preserve explicit requests for earlier adapters without featuring them as defaults.
_FILES = {
    "quickstart": "quickstart.yaml",
    "finance-aml": "finance_aml.yaml",
    "finance-compliance": "finance_compliance.yaml",
}


def list_templates() -> List[Dict[str, str]]:
    return [{"name": name, "description": description}
            for name, description in TEMPLATES.items()]


def load_template(name: str) -> Dict[str, Any]:
    """Return the template's native document. Raises KeyError on unknown names."""
    import yaml

    if name in DOMAINS:
        from ..domains import compose_domain

        return compose_domain(name).ontology.to_dict()

    filename = _FILES.get(name)
    if filename is None:
        raise KeyError(
            f"unknown template {name!r}; available: {', '.join(sorted(TEMPLATES))}")
    content = resources.files(__package__).joinpath(filename).read_text("utf-8")
    return yaml.safe_load(content)


__all__ = ["TEMPLATES", "list_templates", "load_template"]
