"""Knowledge graph of the results (RDF, Oxigraph).

Papers, instruments, measured species, units, micro-environments and places become nodes; every extracted value
is also kept as an Assertion node with its evidence quote (provenance). Local terms link to ontology classes with
SKOS match predicates, and the ontology hierarchy (rdfs:subClassOf with labels) for every mapped class is copied
in, so SPARQL can roll results up the hierarchy (e.g., everything under 'particulate environmental material').
"""
from __future__ import annotations
import hashlib, json, re
from pathlib import Path
import pyoxigraph as ox

from .config import load_config, resolve
from .ontology_db import OntologyDB, term_iri

SCMS = "https://w3id.org/scms/kg#"
NS = {
    "scms": SCMS, "sosa": "http://www.w3.org/ns/sosa/", "ssn": "http://www.w3.org/ns/ssn/", "schema": "https://schema.org/",
    "skos": "http://www.w3.org/2004/02/skos/core#", "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#", "prov": "http://www.w3.org/ns/prov#", "dcterms": "http://purl.org/dc/terms/",
}
PREFIXES = "\n".join(f"PREFIX {k}: <{v}>" for k, v in NS.items()) + "\n"
MATCH = {"exact": "exactMatch", "close": "closeMatch", "broad": "broadMatch", "narrow": "narrowMatch", "related": "relatedMatch"}
FIELD_PRED = {"measured_species": "measuredSpecies", "units": "unit", "micro_environment": "microEnvironment",
              "indoor_outdoor": "indoorOutdoor", "data_collection_resolution": "dataCollectionResolution",
              "averaging_period": "averagingPeriod", "instruments_or_data_sources": "usesInstrument"}
ROLE_CLASS = {"Sensor": "sosa:Sensor", "Sampler": "sosa:Sampler", "Platform": "sosa:Platform", "Procedure": "sosa:Procedure",
              "Dataset": "schema:Dataset"}


def N(curie: str) -> ox.NamedNode:
    if curie.startswith("http"):
        return ox.NamedNode(curie)
    p, _, l = curie.partition(":")
    return ox.NamedNode(NS[p] + l)


def slug(s: str) -> str:
    base = re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-")[:60] or "x"
    return f"{base}-{hashlib.md5(s.encode()).hexdigest()[:6]}"


def L(v) -> ox.Literal:
    return ox.Literal(str(v))


def build(results_dir: str | Path, cfg: dict | None = None, store_path: str | Path | None = None, log=print):
    cfg = cfg or load_config()
    db = OntologyDB(cfg=cfg)
    store_path = Path(store_path) if store_path else resolve(cfg, "work/kg_store")
    store = ox.Store(str(store_path))
    store.clear()
    quads, mapped_classes = [], set()
    add = lambda s, p, o: quads.append(ox.Quad(s, p, o))
    files = sorted(Path(results_dir).glob("*.json"))
    for f in files:
        r = json.loads(f.read_text(encoding="utf-8"))
        paper = N(f"scms:paper/{slug(r['paper_id'])}")
        add(paper, N("rdf:type"), N("schema:ScholarlyArticle"))
        add(paper, N("schema:name"), L(r.get("title") or r["paper_id"]))
        add(paper, N("scms:paperId"), L(r["paper_id"]))
        if r.get("study_type"):
            add(paper, N("scms:studyType"), L(r["study_type"]))
        add(paper, N("scms:reviewStatus"), L(r.get("status", "")))
        maps = r.get("mappings", {})
        for field, values in (r.get("extraction") or {}).items():
            for v in values:
                val = v["value"]
                a = N(f"scms:assertion/{slug(r['paper_id'] + field + val)}")
                add(a, N("rdf:type"), N("scms:Assertion"))
                add(a, N("prov:wasDerivedFrom"), paper)
                add(a, N("scms:field"), L(field))
                add(a, N("scms:value"), L(val))
                if v.get("evidence"):
                    add(a, N("scms:evidence"), L(v["evidence"]))
                if field in ("country", "state_region", "city"):
                    place = N(f"scms:place/{slug(field + val)}")
                    add(place, N("rdf:type"), N("schema:Place"))
                    add(place, N({"country": "schema:addressCountry", "state_region": "schema:addressRegion", "city": "schema:addressLocality"}[field]), L(val))
                    add(place, N("schema:name"), L(val))
                    add(paper, N("schema:contentLocation"), place)
                    continue
                m = maps.get(field, {}).get(val, {})
                key = m.get("normalized") or val
                if field == "instruments_or_data_sources":
                    node = N(f"scms:instrument/{slug(key)}")
                    add(node, N("rdf:type"), N(ROLE_CLASS.get(m.get("sosa_role"), "sosa:Sensor")))
                    add(node, N("schema:model"), L(key))
                    if m.get("manufacturer"):
                        add(node, N("schema:manufacturer"), L(m["manufacturer"]))
                    if m.get("type"):
                        add(node, N("scms:instrumentType"), L(m["type"]))
                else:
                    node = N(f"scms:term/{field}/{slug(str(key))}")
                    add(node, N("rdf:type"), N("skos:Concept"))
                    add(node, N("skos:prefLabel"), L(key))
                    add(node, N("scms:element"), L(field))
                    for e in m.get("mappings", []):
                        pre = e["id"].split(":")[0] if ":" in e["id"] else ""
                        if pre in ("sosa", "ssn", "schema", "saref", "geo"):
                            continue
                        iri = term_iri(e["id"]) if pre else (e.get("link") or "")
                        if not iri.startswith("http"):
                            continue
                        add(node, N("skos:" + MATCH.get(e["match"].split()[0], "relatedMatch")), ox.NamedNode(iri))
                        if pre:
                            mapped_classes.add(e["id"])
                add(paper, N("scms:" + FIELD_PRED.get(field, field)), node)
                add(a, N("scms:about"), node)
    # copy the hierarchy of mapped classes (labels + subClassOf chain) from the ontology DB
    for cid in list(mapped_classes):
        chain = [cid] + db.ancestors(cid)
        for c in chain:
            t = db.get(c)
            if not t:
                continue
            add(ox.NamedNode(term_iri(c)), N("rdfs:label"), L(t["label"]))
            for p in t["parents"]:
                if ":" in p:
                    add(ox.NamedNode(term_iri(c)), N("rdfs:subClassOf"), ox.NamedNode(term_iri(p)))
    store.bulk_extend(quads)
    store.flush()
    log(f"knowledge graph: {len(files)} papers, {len(quads)} triples at {store_path}")
    return store


def open_store(cfg: dict | None = None, store_path: str | Path | None = None) -> ox.Store:
    cfg = cfg or load_config()
    return ox.Store(str(Path(store_path) if store_path else resolve(cfg, "work/kg_store")))


def query(store: ox.Store, sparql: str) -> list[dict]:
    res = store.query(sparql if sparql.lstrip().upper().startswith("PREFIX") else PREFIXES + sparql)
    names = [v.value for v in res.variables]
    return [{n: (row[n].value if row[n] is not None else None) for n in names} for row in res]


def export_turtle(store: ox.Store, path: str | Path):
    with open(path, "wb") as f:
        store.dump(f, format=ox.RdfFormat.TURTLE, from_graph=ox.DefaultGraph())
