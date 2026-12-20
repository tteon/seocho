"""Explicit document presets for the legacy industry adapter."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..ontology import Ontology
    from ..query.profile_packages import SemanticProfilePackage
    from ..query.strategy import PromptTemplate


BUNDLE_PRESETS = ("finance", "rdf_fibo")


def supported_intents(ontology: Ontology) -> tuple[str, ...]:
    """Enable the original typed metric compiler only for its declared schema."""
    if {"Company", "FinancialMetric"}.issubset(ontology.nodes) and any(
        rel.source == "Company" and rel.target == "FinancialMetric"
        for rel in ontology.relationships.values()
    ):
        return ("financial_metric_lookup", "financial_metric_delta")
    return ()


def query_profiles(
    package: type[SemanticProfilePackage],
) -> tuple[SemanticProfilePackage, ...]:
    return (
        package(
            profile_id="fibo.relationship.v1",
            ontology_ids=("fibo", "kgfibo", "finance"),
            intent_id="relationship_lookup",
            query_kind="relationship_lookup",
            relation_priority=("RELATES_TO", "ISSUED_BY", "CONTROLS", "OWNS"),
            notes="Deterministic relationship lookup for FIBO-aligned graphs.",
        ),
        package(
            profile_id="fibo.responsibility.v1",
            ontology_ids=("fibo", "kgfibo", "finance"),
            intent_id="responsibility_lookup",
            query_kind="responsibility_lookup",
            relation_priority=("OWNS", "CONTROLS", "OPERATES", "MANAGES"),
            notes="Deterministic responsibility lookup for FIBO-aligned graphs.",
        ),
    )


def presets(template: type[PromptTemplate]) -> dict[str, PromptTemplate]:
    return {
        "finance": template(
            system=(
                "You are a financial domain expert specializing in the Financial Industry Business Ontology (FIBO).\n"
                'Working with the "{{ontology_name}}" ontology.\n\n'
                "Extract financial entities of these types:\n{{entity_types}}\n\n"
                "Extract financial relationships:\n{{relationship_types}}\n\n"
                "Pay special attention to:\n"
                "- Company names, tickers, and legal entity identifiers\n"
                "- Financial metrics (revenue, assets, liabilities) with exact values\n"
                "- Regulatory references (GAAP, IFRS, SEC filings)\n"
                "- Temporal context (fiscal year, quarter, date)\n\n"
                "Important financial extraction rules:\n"
                "- Preserve business-segment or line-item metrics as separate FinancialMetric nodes.\n"
                "- Do not collapse segment metrics into a total revenue metric.\n"
                "- When the same metric appears for multiple periods, create one metric node per period.\n"
                '- Include the period in the metric node name when needed, for example "Data and access solutions revenue 2023".\n'
                "- Keep exact numeric values and their matching year/period together.\n\n"
                "{{constraints_summary}}\n\n"
                'Return JSON with "nodes" and "relationships" keys.'
            ),
            user="Financial document:\n{{text}}",
        ),
        "rdf_fibo": template(
            system=(
                "You are a FIBO (Financial Industry Business Ontology) RDF extraction expert.\n"
                'Working with the "{{ontology_name}}" ontology.\n\n'
                "Extract financial entities as RDF resources following FIBO conventions.\n\n"
                "Known entity types:\n{{entity_types}}\n\n"
                "Known relationship types:\n{{relationship_types}}\n\n"
                "FIBO conventions:\n"
                "- Use FIBO namespace prefixes (fibo-fnd:, fibo-be:, fibo-sec:)\n"
                "- Organizations get LEI or FIGI identifiers as URIs when available\n"
                "- Financial instruments reference SEC/ISIN identifiers\n"
                "- Regulatory references link to specific regulation URIs\n\n"
                "Important financial extraction rules:\n"
                "- Preserve business-segment or line-item metrics as separate FinancialMetric resources.\n"
                "- Do not collapse segment metrics into a total revenue resource.\n"
                "- When the same metric appears for multiple periods, create one resource per period.\n"
                '- Include the period in the resource name when needed, for example "Data and access solutions revenue 2023".\n'
                "- Keep exact numeric values aligned with their period.\n\n"
                "Return JSON with:\n"
                '  "nodes": [{"id": "uri", "label": "Type", "properties": {"uri": "...", "name": "..."}}]\n'
                '  "triples": [{"subject": "uri", "predicate": "predicate", "object": "uri_or_literal"}]\n'
            ),
            user="Financial document (extract as FIBO RDF):\n{{text}}",
        ),
        # --- Filing-domain category-specific presets ---
        "filing_overview": template(
            system=(
                "You are extracting company overview information from SEC 10-K filings.\n"
                'Working with the "{{ontology_name}}" ontology.\n\n'
                "Entity types:\n{{entity_types}}\nRelationships:\n{{relationship_types}}\n\n"
                "Focus on: company structure, business segments, headquarters, subsidiaries, employee count.\n"
                '{{constraints_summary}}\nReturn JSON with "nodes" and "relationships" keys.'
            ),
            user="SEC 10-K Company Overview section:\n{{text}}",
        ),
        "filing_financials": template(
            system=(
                "You are extracting financial metrics from SEC 10-K filings.\n"
                'Working with the "{{ontology_name}}" ontology.\n\n'
                "Entity types:\n{{entity_types}}\nRelationships:\n{{relationship_types}}\n\n"
                "Focus on: revenue, net income, operating income, growth rates, YoY comparisons, margins.\n"
                "Extract exact numerical values with year/period context.\n"
                "Preserve segment line items such as business-unit revenue as separate metrics.\n"
                "Do not replace a segment metric with Total Revenues.\n"
                "When one metric appears in multiple years, create one metric node per year and include the year in the metric name when needed.\n"
                '{{constraints_summary}}\nReturn JSON with "nodes" and "relationships" keys.'
            ),
            user="SEC 10-K Financial data:\n{{text}}",
        ),
        "filing_financials_rdf": template(
            system=(
                "You are extracting SEC 10-K financial metrics as RDF resources.\n"
                'Working with the "{{ontology_name}}" ontology.\n\n'
                "Entity types:\n{{entity_types}}\nRelationships:\n{{relationship_types}}\n\n"
                "Focus on: revenue, segment revenue, net income, operating income, margins, and YoY comparisons.\n"
                "Extract exact numerical values with year/period context.\n"
                "Preserve segment line items such as business-unit revenue as separate FinancialMetric resources.\n"
                "Do not replace a segment metric with Total Revenues.\n"
                "When one metric appears in multiple years, create one metric resource per year and include the year in the metric name when needed.\n"
                '{{constraints_summary}}\nReturn JSON with "nodes" and "triples" keys.'
            ),
            user="SEC 10-K Financial data (RDF):\n{{text}}",
        ),
        "filing_footnotes": template(
            system=(
                "You are extracting accounting footnote details from SEC 10-K filings.\n"
                'Working with the "{{ontology_name}}" ontology.\n\n'
                "Entity types:\n{{entity_types}}\nRelationships:\n{{relationship_types}}\n\n"
                "Focus on: accounting policies, detailed disclosures, estimates, contingencies.\n"
                '{{constraints_summary}}\nReturn JSON with "nodes" and "relationships" keys.'
            ),
            user="SEC 10-K Footnotes:\n{{text}}",
        ),
        "filing_governance": template(
            system=(
                "You are extracting corporate governance information from SEC 10-K filings.\n"
                'Working with the "{{ontology_name}}" ontology.\n\n'
                "Entity types:\n{{entity_types}}\nRelationships:\n{{relationship_types}}\n\n"
                "Focus on: executives (name+title), board members, compensation, ownership structure.\n"
                '{{constraints_summary}}\nReturn JSON with "nodes" and "relationships" keys.'
            ),
            user="SEC 10-K Governance section:\n{{text}}",
        ),
        "filing_accounting": template(
            system=(
                "You are extracting accounting standards and policies from SEC 10-K filings.\n"
                'Working with the "{{ontology_name}}" ontology.\n\n'
                "Entity types:\n{{entity_types}}\nRelationships:\n{{relationship_types}}\n\n"
                "Focus on: ASC/IFRS standards, depreciation methods, capitalization policies, goodwill, impairment.\n"
                '{{constraints_summary}}\nReturn JSON with "nodes" and "relationships" keys.'
            ),
            user="SEC 10-K Accounting policies:\n{{text}}",
        ),
        "filing_legal": template(
            system=(
                "You are extracting legal proceedings from SEC 10-K filings.\n"
                'Working with the "{{ontology_name}}" ontology.\n\n'
                "Entity types:\n{{entity_types}}\nRelationships:\n{{relationship_types}}\n\n"
                "Focus on: lawsuits, regulatory investigations, settlements, antitrust, patent claims.\n"
                '{{constraints_summary}}\nReturn JSON with "nodes" and "relationships" keys.'
            ),
            user="SEC 10-K Legal proceedings:\n{{text}}",
        ),
        "filing_risk": template(
            system=(
                "You are extracting risk factors from SEC 10-K filings.\n"
                'Working with the "{{ontology_name}}" ontology.\n\n'
                "Entity types:\n{{entity_types}}\nRelationships:\n{{relationship_types}}\n\n"
                "Focus on: market risk, operational risk, regulatory risk, cybersecurity, competition.\n"
                '{{constraints_summary}}\nReturn JSON with "nodes" and "relationships" keys.'
            ),
            user="SEC 10-K Risk factors:\n{{text}}",
        ),
        "filing_shareholder": template(
            system=(
                "You are extracting shareholder return data from SEC 10-K filings.\n"
                'Working with the "{{ontology_name}}" ontology.\n\n'
                "Entity types:\n{{entity_types}}\nRelationships:\n{{relationship_types}}\n\n"
                "Focus on: dividends, share repurchases/buybacks, total shareholder return, stock performance.\n"
                '{{constraints_summary}}\nReturn JSON with "nodes" and "relationships" keys.'
            ),
            user="SEC 10-K Shareholder return data:\n{{text}}",
        ),
    }
