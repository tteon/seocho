//! Local RDF ontology read model. It deliberately owns no canonical writes.

use oxigraph::io::{RdfFormat, RdfParser};
use oxigraph::model::vocab::rdfs;
use oxigraph::model::{NamedNode, NamedNodeRef, NamedOrBlankNode, Term};
use oxigraph::store::Store;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fs::File;
use std::io::{BufRead, BufReader, Read, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::time::{Duration, Instant};

const MAX_REQUEST: usize = 16_384;
const MAX_RESPONSE: usize = 65_536;
/// Maximum label quads examined per term lookup.
const LOOKUP_BUDGET: usize = 100_000;
/// Per-subject quads examined when reading a label or definition.
const SUBJECT_PROBE_LIMIT: usize = 256;
/// Returned label/definition text is truncated to keep responses bounded.
const MAX_TEXT_BYTES: usize = 8_192;
const SKOS_PREF_LABEL: NamedNodeRef<'_> =
    NamedNodeRef::new_unchecked("http://www.w3.org/2004/02/skos/core#prefLabel");
const SKOS_ALT_LABEL: NamedNodeRef<'_> =
    NamedNodeRef::new_unchecked("http://www.w3.org/2004/02/skos/core#altLabel");
const SKOS_DEFINITION: NamedNodeRef<'_> =
    NamedNodeRef::new_unchecked("http://www.w3.org/2004/02/skos/core#definition");
const LABEL_PREDICATES: [NamedNodeRef<'_>; 3] = [rdfs::LABEL, SKOS_PREF_LABEL, SKOS_ALT_LABEL];
// Preference order: skos:definition before rdfs:comment.
const DEFINITION_PREDICATES: [NamedNodeRef<'_>; 2] = [SKOS_DEFINITION, rdfs::COMMENT];

#[derive(Deserialize)]
struct Config {
    socket: String,
    turtle: String,
    bundle_sha256: String,
    #[serde(default, deserialize_with = "present_string")]
    workspace_id: Option<String>,
    #[serde(default, deserialize_with = "present_string")]
    turtle_sha256: Option<String>,
}

// Only omitted fields select legacy mode. Explicit nulls are invalid.
fn present_string<'de, D: serde::Deserializer<'de>>(de: D) -> Result<Option<String>, D::Error> {
    String::deserialize(de).map(Some)
}

impl Config {
    fn validate(&self) -> Result<(), &'static str> {
        if self.bundle_sha256.len() > 128 {
            return Err("invalid_bundle_receipt");
        }
        let (workspace, digest) = match (&self.workspace_id, &self.turtle_sha256) {
            (None, None) => return Ok(()),
            (Some(workspace), Some(digest)) => (workspace, digest),
            _ => return Err("invalid_scope"),
        };
        if workspace.trim().is_empty()
            || self.bundle_sha256.trim().is_empty()
            || digest.len() != 64
            || !digest
                .bytes()
                .all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
        {
            return Err("invalid_scope");
        }
        Ok(())
    }
}

#[derive(Deserialize)]
struct Request {
    op: String,
    term: Option<String>,
    workspace_id: Option<String>,
    ontology_context_hash: Option<String>,
}

#[derive(Default, Serialize)]
struct Response {
    ok: bool,
    found: bool,
    uri: Option<String>,
    label: Option<String>,
    definition: Option<String>,
    bundle_sha256: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    workspace_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    turtle_sha256: Option<String>,
    error: Option<String>,
}

fn load_store(mut reader: impl Read, expected_digest: Option<&str>) -> Result<Store, String> {
    let store = Store::new().map_err(|e| e.to_string())?;
    let parser = RdfParser::from_format(RdfFormat::Turtle);
    if let Some(expected) = expected_digest {
        // Parse exactly the bytes we verified, even if the path changes at startup.
        let mut bytes = Vec::new();
        reader.read_to_end(&mut bytes).map_err(|e| e.to_string())?;
        if hex::encode(Sha256::digest(&bytes)) != expected {
            return Err("turtle_sha256_mismatch".into());
        }
        store.load_from_slice(parser, &bytes)
    } else {
        store.load_from_reader(parser, reader)
    }
    .map_err(|e| e.to_string())?;
    Ok(store)
}

fn handle(store: &Store, req: Request, config: &Config) -> Response {
    let bundle_sha256 = config.bundle_sha256.as_str();
    if req.op == "health" {
        return Response {
            ok: true,
            found: true,
            bundle_sha256: bundle_sha256.into(),
            ..Response::default()
        };
    }
    let term = match req.term.as_deref().map(str::trim) {
        Some(t) if req.op == "term" && !t.is_empty() && t.len() <= 512 => t,
        _ => return failure(bundle_sha256, "invalid_term"),
    };
    // Scope checks catch misrouted reads. Caller authorization remains in Python.
    if config.workspace_id.is_some() {
        if req.workspace_id != config.workspace_id {
            return failure(bundle_sha256, "workspace_mismatch");
        }
        if req.ontology_context_hash.as_deref() != Some(bundle_sha256) {
            return failure(bundle_sha256, "ontology_context_mismatch");
        }
    }
    let needle = term.to_lowercase();
    let mut candidates: BTreeMap<String, (NamedOrBlankNode, Option<String>)> = BTreeMap::new();
    // Exact-subject probe: one indexed lookup instead of comparing every subject.
    if let Ok(iri) = NamedNode::new(term.trim_matches(['<', '>'])) {
        let mut probe = store.quads_for_pattern(Some(iri.as_ref().into()), None, None, None);
        match probe.next() {
            Some(Ok(_)) => {
                candidates.insert(iri.to_string(), (iri.into(), None));
            }
            Some(Err(_)) => return failure(bundle_sha256, "store_read_failed"),
            None => {}
        }
    }
    // Label matches only examine label quads (POS index), so the budget bounds
    // vocabulary size rather than total store size.
    let mut examined = 0usize;
    for predicate in LABEL_PREDICATES {
        for quad in store.quads_for_pattern(None, Some(predicate), None, None) {
            examined += 1;
            if examined > LOOKUP_BUDGET {
                return failure(bundle_sha256, "lookup_budget_exhausted");
            }
            let Ok(quad) = quad else {
                return failure(bundle_sha256, "store_read_failed");
            };
            let Term::Literal(literal) = &quad.object else {
                continue;
            };
            if literal.value().to_lowercase() != needle {
                continue;
            }
            let label = bounded_text(literal.value());
            let entry = candidates
                .entry(quad.subject.to_string())
                .or_insert((quad.subject, None));
            entry.1.get_or_insert(label);
            if candidates.len() > 1 {
                return failure(bundle_sha256, "ambiguous_term");
            }
        }
    }
    let mut response = Response {
        ok: true,
        bundle_sha256: bundle_sha256.into(),
        workspace_id: config.workspace_id.clone(),
        turtle_sha256: config.turtle_sha256.clone(),
        ..Response::default()
    };
    if let Some((uri, (subject, label))) = candidates.into_iter().next() {
        // A URI-only match still reports the subject's first label, if any.
        response.found = true;
        response.uri = Some(uri);
        response.label = match label {
            Some(label) => Some(label),
            None => match first_literal(store, &subject, &LABEL_PREDICATES) {
                Ok(label) => label,
                Err(error) => return failure(bundle_sha256, error),
            },
        };
        response.definition = match first_literal(store, &subject, &DEFINITION_PREDICATES) {
            Ok(definition) => definition,
            Err(error) => return failure(bundle_sha256, error),
        };
    }
    response
}

/// First literal object of `subject` over `predicates`, in preference order and
/// store order within each predicate. Each predicate scan is bounded.
fn first_literal(
    store: &Store,
    subject: &NamedOrBlankNode,
    predicates: &[NamedNodeRef<'_>],
) -> Result<Option<String>, &'static str> {
    for predicate in predicates {
        let quads = store
            .quads_for_pattern(Some(subject.as_ref()), Some(*predicate), None, None)
            .take(SUBJECT_PROBE_LIMIT);
        for quad in quads {
            let quad = quad.map_err(|_| "store_read_failed")?;
            if let Term::Literal(literal) = &quad.object {
                return Ok(Some(bounded_text(literal.value())));
            }
        }
    }
    Ok(None)
}

fn bounded_text(value: &str) -> String {
    let mut end = value.len().min(MAX_TEXT_BYTES);
    while !value.is_char_boundary(end) {
        end -= 1;
    }
    value[..end].to_owned()
}

fn failure(digest: &str, error: &str) -> Response {
    Response {
        bundle_sha256: digest.into(),
        error: Some(error.into()),
        ..Response::default()
    }
}

fn decode_request(reader: impl Read) -> Result<Request, &'static str> {
    let mut bytes = Vec::new();
    BufReader::new(reader.take((MAX_REQUEST + 1) as u64))
        .read_until(b'\n', &mut bytes)
        .map_err(|_| "request_read_failed")?;
    if bytes.len() > MAX_REQUEST || bytes.last() != Some(&b'\n') {
        return Err("invalid_request_frame");
    }
    serde_json::from_slice(&bytes).map_err(|_| "invalid_json")
}

fn serve_connection(mut stream: UnixStream, store: &Store, config: &Config) {
    if stream
        .set_read_timeout(Some(Duration::from_millis(100)))
        .is_err()
        || stream
            .set_write_timeout(Some(Duration::from_millis(100)))
            .is_err()
    {
        return;
    }
    struct DeadlineReader<'a> {
        stream: &'a UnixStream,
        deadline: Instant,
    }
    impl Read for DeadlineReader<'_> {
        fn read(&mut self, bytes: &mut [u8]) -> std::io::Result<usize> {
            let remaining = self
                .deadline
                .checked_duration_since(Instant::now())
                .ok_or_else(|| std::io::Error::from(std::io::ErrorKind::TimedOut))?;
            self.stream.set_read_timeout(Some(remaining))?;
            self.stream.read(bytes)
        }
    }
    let response = match decode_request(DeadlineReader {
        stream: &stream,
        deadline: Instant::now() + Duration::from_millis(100),
    }) {
        Ok(request) => handle(store, request, config),
        Err(error) => failure(&config.bundle_sha256, error),
    };
    let Ok(mut encoded) = serde_json::to_vec(&response) else {
        return;
    };
    if encoded.len() + 1 > MAX_RESPONSE {
        let Ok(bounded) = serde_json::to_vec(&failure(&config.bundle_sha256, "response_too_large"))
        else {
            return;
        };
        encoded = bounded;
    }
    encoded.push(b'\n');
    if stream.write_all(&encoded).is_err() {
        eprintln!("ontology read-model response_write_failed");
    }
}

fn main() -> Result<(), String> {
    let config_path = std::env::args()
        .nth(1)
        .ok_or("usage: seocho-oxigraph-read-model <config.json>")?;
    let config: Config =
        serde_json::from_reader(File::open(config_path).map_err(|e| e.to_string())?)
            .map_err(|e| e.to_string())?;
    config.validate()?;
    let socket_path = Path::new(&config.socket);
    if socket_path.symlink_metadata().is_ok() {
        return Err("socket_path_exists".into());
    }
    let file = File::open(&config.turtle).map_err(|e| e.to_string())?;
    let store = load_store(file, config.turtle_sha256.as_deref())?;
    let listener = UnixListener::bind(socket_path).map_err(|e| e.to_string())?;
    for stream in listener.incoming().flatten() {
        serve_connection(stream, &store, &config);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    const TURTLE: &[u8] = b"<urn:a> <http://www.w3.org/2000/01/rdf-schema#label> \"Acme\" .\n";
    const DIGEST: &str = "572dc3ec1194d2f8d485c7bd14e962bc91d92b75137bf7ce284820103a899d96";

    fn legacy_config() -> Config {
        Config {
            socket: "test.sock".into(),
            turtle: "ontology.ttl".into(),
            bundle_sha256: "test".into(),
            workspace_id: None,
            turtle_sha256: None,
        }
    }

    fn strict_config() -> Config {
        Config {
            workspace_id: Some("library".into()),
            turtle_sha256: Some(DIGEST.into()),
            ..legacy_config()
        }
    }

    fn lookup(store: &Store, term: Option<&str>) -> Response {
        handle(
            store,
            Request {
                op: "term".into(),
                term: term.map(str::to_owned),
                workspace_id: None,
                ontology_context_hash: None,
            },
            &legacy_config(),
        )
    }

    #[test]
    fn scope_fields_are_required_together() {
        let mut strict = strict_config();
        assert_eq!(strict.validate(), Ok(()));
        for (workspace, digest) in [
            (None, Some(DIGEST)),
            (Some("library"), None),
            (Some("  "), Some(DIGEST)),
            (Some("library"), Some("")),
            (Some("library"), Some("malformed")),
        ] {
            strict.workspace_id = workspace.map(str::to_owned);
            strict.turtle_sha256 = digest.map(str::to_owned);
            assert_eq!(strict.validate(), Err("invalid_scope"));
        }
        assert!(serde_json::from_value::<Config>(json!({
            "socket": "test.sock", "turtle": "ontology.ttl", "bundle_sha256": "test",
            "workspace_id": null, "turtle_sha256": null
        }))
        .is_err());
    }

    #[test]
    fn changing_even_whitespace_invalidates_the_loaded_turtle() {
        let changed = &TURTLE[..TURTLE.len() - 1];
        assert_eq!(
            load_store(changed, Some(DIGEST)).err().as_deref(),
            Some("turtle_sha256_mismatch")
        );
    }

    #[test]
    fn scoped_hits_and_misses_include_evidence() -> Result<(), Box<dyn std::error::Error>> {
        let config: Config = serde_json::from_value(json!({
            "socket": "test.sock", "turtle": "ontology.ttl", "bundle_sha256": "test",
            "workspace_id": "library", "turtle_sha256": DIGEST
        }))?;
        config.validate()?;
        let store = load_store(TURTLE, config.turtle_sha256.as_deref())?;
        for (term, found) in [("Acme", true), ("missing", false)] {
            let request = serde_json::from_value(json!({
                "op": "term", "term": term, "workspace_id": "library", "ontology_context_hash": "test"
            }))?;
            let response = serde_json::to_value(handle(&store, request, &config))?;
            assert_eq!(response["ok"], true);
            assert_eq!(response["found"], found);
            assert_eq!(response["workspace_id"], "library");
            assert_eq!(response["bundle_sha256"], "test");
            assert_eq!(response["turtle_sha256"], DIGEST);
        }
        Ok(())
    }

    #[test]
    fn health_remains_unscoped() -> Result<(), Box<dyn std::error::Error>> {
        let store = Store::new()?;
        for config in [legacy_config(), strict_config()] {
            let request = serde_json::from_value(json!({"op": "health"}))?;
            let response = handle(&store, request, &config);
            assert!(response.ok);
            assert_eq!(response.workspace_id, None);
            assert_eq!(response.turtle_sha256, None);
        }
        Ok(())
    }

    #[test]
    fn scope_mismatch_withholds_term_evidence() -> Result<(), Box<dyn std::error::Error>> {
        let config = strict_config();
        let store = load_store(TURTLE, config.turtle_sha256.as_deref())?;
        for (workspace, context, error) in [
            (None, Some("test"), "workspace_mismatch"),
            (Some("other"), Some("test"), "workspace_mismatch"),
            (Some("library"), None, "ontology_context_mismatch"),
            (Some("library"), Some("other"), "ontology_context_mismatch"),
        ] {
            let request = Request {
                op: "term".into(),
                term: Some("Acme".into()),
                workspace_id: workspace.map(str::to_owned),
                ontology_context_hash: context.map(str::to_owned),
            };
            let response = handle(&store, request, &config);
            assert!(!response.ok && !response.found);
            assert_eq!(response.error.as_deref(), Some(error));
            assert_eq!(response.uri, None);
            assert_eq!(response.workspace_id, None);
            assert_eq!(response.turtle_sha256, None);
        }
        Ok(())
    }

    #[test]
    fn legacy_config_keeps_the_original_wire_format() -> Result<(), Box<dyn std::error::Error>> {
        let config: Config = serde_json::from_value(json!({
            "socket": "test.sock", "turtle": "ontology.ttl", "bundle_sha256": "test"
        }))?;
        config.validate()?;
        let store = load_store(TURTLE, config.turtle_sha256.as_deref())?;
        let request = serde_json::from_value(json!({
            "op": "term", "term": "Acme", "workspace_id": "elsewhere", "ontology_context_hash": "other"
        }))?;
        assert_eq!(
            serde_json::to_value(handle(&store, request, &config))?,
            json!({
                "ok": true, "found": true, "uri": "<urn:a>", "label": "Acme",
                "definition": null, "bundle_sha256": "test", "error": null
            })
        );
        Ok(())
    }

    #[test]
    fn invalid_terms_are_errors_not_panics() -> Result<(), Box<dyn std::error::Error>> {
        let store = Store::new()?;
        let long = "x".repeat(513);
        for term in [None, Some(""), Some("  "), Some(long.as_str())] {
            assert_eq!(lookup(&store, term).error.as_deref(), Some("invalid_term"));
        }
        Ok(())
    }
    #[test]
    fn bounded_frames_require_newline() {
        assert!(decode_request(&b"{\"op\":\"health\"}\n"[..]).is_ok());
        assert!(decode_request(&b"{\"op\":\"health\"}"[..]).is_err());
        assert!(decode_request(vec![b'x'; MAX_REQUEST + 1].as_slice()).is_err());
    }
    #[test]
    fn label_predicates_and_ambiguity() -> Result<(), Box<dyn std::error::Error>> {
        let store = Store::new()?;
        store.load_from_reader(
            RdfParser::from_format(RdfFormat::Turtle),
            &b"<urn:a> a <urn:Company>; <http://www.w3.org/2000/01/rdf-schema#label> \"Acme\" .\n<urn:b> <http://www.w3.org/2000/01/rdf-schema#label> \"Acme\" ."[..],
        )?;
        assert!(!lookup(&store, Some("Company")).found);
        assert_eq!(
            lookup(&store, Some("Acme")).error.as_deref(),
            Some("ambiguous_term")
        );
        assert!(lookup(&store, Some("urn:a")).found);
        Ok(())
    }
    #[test]
    fn definition_prefers_skos_then_comment() -> Result<(), Box<dyn std::error::Error>> {
        let store = Store::new()?;
        store.load_from_reader(
            RdfParser::from_format(RdfFormat::Turtle),
            &br#"@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
<urn:a> rdfs:label "Acme"; rdfs:comment "A comment"; skos:definition "A definition" .
<urn:b> skos:prefLabel "Beta"; rdfs:comment "Only comment" .
<urn:c> skos:altLabel "Gamma"; rdfs:comment <urn:not-a-literal> .
"#[..],
        )?;
        let acme = lookup(&store, Some("acme"));
        assert_eq!(acme.label.as_deref(), Some("Acme"));
        assert_eq!(acme.definition.as_deref(), Some("A definition"));
        let beta = lookup(&store, Some("BETA"));
        assert_eq!(beta.uri.as_deref(), Some("<urn:b>"));
        assert_eq!(beta.definition.as_deref(), Some("Only comment"));
        let gamma = lookup(&store, Some("Gamma"));
        assert!(gamma.found);
        assert_eq!(gamma.definition, None);
        // URI-only matches still report the subject's label and definition.
        let by_uri = lookup(&store, Some("<urn:a>"));
        assert_eq!(by_uri.label.as_deref(), Some("Acme"));
        assert_eq!(by_uri.definition.as_deref(), Some("A definition"));
        Ok(())
    }
    #[test]
    fn uri_and_label_on_same_subject_is_one_candidate() -> Result<(), Box<dyn std::error::Error>> {
        let store = Store::new()?;
        // The subject's IRI text is also its label, so both paths hit it.
        store.load_from_reader(
            RdfParser::from_format(RdfFormat::Turtle),
            &b"<urn:acme> <http://www.w3.org/2000/01/rdf-schema#label> \"urn:acme\" ."[..],
        )?;
        for term in ["urn:acme", "<urn:acme>"] {
            let found = lookup(&store, Some(term));
            assert_eq!(found.error, None);
            assert_eq!(found.uri.as_deref(), Some("<urn:acme>"));
            assert_eq!(found.label.as_deref(), Some("urn:acme"));
        }
        Ok(())
    }
    #[test]
    fn budget_counts_label_quads_only() -> Result<(), Box<dyn std::error::Error>> {
        let store = Store::new()?;
        let mut turtle = String::from(
            "<urn:target> <http://www.w3.org/2004/02/skos/core#prefLabel> \"Target\" .\n",
        );
        for i in 0..(LOOKUP_BUDGET + 10_000) {
            turtle.push_str(&format!("<urn:s{i}> <urn:p> \"v{i}\" .\n"));
        }
        store.load_from_reader(RdfParser::from_format(RdfFormat::Turtle), turtle.as_bytes())?;
        let found = lookup(&store, Some("target"));
        assert_eq!(found.error, None);
        assert_eq!(found.uri.as_deref(), Some("<urn:target>"));
        assert!(lookup(&store, Some("urn:s5")).found);
        assert!(!lookup(&store, Some("v5")).found);
        Ok(())
    }
    #[test]
    fn label_budget_exhaustion_is_an_error() -> Result<(), Box<dyn std::error::Error>> {
        let store = Store::new()?;
        let mut turtle = String::new();
        for i in 0..=LOOKUP_BUDGET {
            turtle.push_str(&format!(
                "<urn:s{i}> <http://www.w3.org/2000/01/rdf-schema#label> \"l{i}\" .\n"
            ));
        }
        store.load_from_reader(RdfParser::from_format(RdfFormat::Turtle), turtle.as_bytes())?;
        assert_eq!(
            lookup(&store, Some("missing")).error.as_deref(),
            Some("lookup_budget_exhausted")
        );
        Ok(())
    }
}
