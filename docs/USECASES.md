# SEOCHO use cases

These small examples run locally from the repository root.

## A production engineer checks a reading

Run `uv run python examples/domain_ontologies.py`. The engineer needs to
know which sensor observed a value and how to interpret its unit.
The [module guide](ONTOLOGY_MODULES.md) shows which terms come from
each vocabulary and where a local relationship is needed.

## A curator corrects the catalog

Run `uv run python examples/library_memory.py`. A reader asks who curates
Maps. After a correction, compare the latest answer with the answer at
the original revision.

## A support team checks a rule

Run `uv run python examples/reviewed_inference.py`. Compare the office
assigned to a ticket with the office where the requester works. The
difference explains why the second path can give the wrong answer.

## Contributing a new usecase

A new usecase entry lands here only when the accompanying repo example
actually runs. The order of work is:

1. Open a draft PR that adds `examples/<your-usecase>/` with at minimum a
   starter ontology, 5–10 sample docs, and a `quickstart.py` that runs
   end-to-end on `uv pip install "seocho[local]"`.
2. Have one other contributor run the quickstart against a fresh clone.
3. Add the usecase section to this file.
4. (Optional but encouraged) Drop a narrative walk-through into the blog.

Usecases we would welcome contributions for:

- **Healthcare consent tracking** — patients, consents, studies, revocations.
- **Supplier risk** — suppliers, contracts, incidents, alternates.
- **Engineering team memory** — services, incidents, runbooks, owners.
- **Legal contract obligations** — parties, obligations, deadlines, breaches.
