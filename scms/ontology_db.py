"""Local ontology database.

Builds one SQLite file holding every term (ID, label, synonyms, definition, parents, obsolete flag) from
ECTO, ENVO, UO, OBI, QUDT (and ChEBI/PATO when available), with an FTS5 full-text index for retrieval,
plus an Oxigraph RDF store of the same terms for SPARQL. The pipeline uses it to:
  * retrieve candidate terms for an extracted value (search),
  * validate that an ID exists, is not obsolete and carries the expected label (validate),
  * walk the hierarchy (ancestors / is_a) to roll results up.
LLMs never supply IDs on their own: every ID that leaves the pipeline is checked here.
"""
from __future__ import annotations
import gzip, re, sqlite3, unicodedata, urllib.request
from dataclasses import dataclass
from pathlib import Path
from rapidfuzz import fuzz

from .config import load_config, resolve

SCHEMA = """
CREATE TABLE IF NOT EXISTS terms(id TEXT PRIMARY KEY, prefix TEXT, label TEXT, definition TEXT,
                                 source TEXT, obsolete INTEGER DEFAULT 0, kind TEXT);
CREATE TABLE IF NOT EXISTS synonyms(id TEXT, synonym TEXT, scope TEXT);
CREATE TABLE IF NOT EXISTS parents(id TEXT, parent TEXT);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS keys(id TEXT, key TEXT, name TEXT);
CREATE INDEX IF NOT EXISTS key_key ON keys(key);
CREATE INDEX IF NOT EXISTS syn_id ON synonyms(id);
CREATE INDEX IF NOT EXISTS par_id ON parents(id);
CREATE VIRTUAL TABLE IF NOT EXISTS term_fts USING fts5(id UNINDEXED, label, synonyms, definition, tokenize='porter unicode61');
"""

IRI = {
    "unit": "http://qudt.org/vocab/unit/",
    "quantitykind": "http://qudt.org/vocab/quantitykind/",
}


def term_iri(tid: str) -> str:
    pre, _, local = tid.partition(":")
    if pre in IRI:
        return IRI[pre] + local
    return f"http://purl.obolibrary.org/obo/{pre}_{local}"


def term_link(tid: str) -> str:
    pre = tid.split(":")[0]
    if pre == "CHEBI":
        return "https://www.ebi.ac.uk/chebi/" + tid
    if pre == "unit":
        return "https://qudt.org/vocab/unit/" + tid.split(":")[1]
    if pre == "quantitykind":
        return "https://qudt.org/vocab/quantitykind/" + tid.split(":")[1]
    return term_iri(tid)


# ---------------------------------------------------------------- parsers
def parse_obo(path: Path, source: str):
    opener = gzip.open if str(path).endswith(".gz") else open
    cur = None
    with opener(path, "rt", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.rstrip("\n")
            if line == "[Term]":
                if cur and "id" in cur and "label" in cur:
                    yield cur
                cur = {"syn": [], "parents": [], "obsolete": 0, "definition": "", "source": source}
                continue
            if line.startswith("["):
                if cur and "id" in cur and "label" in cur:
                    yield cur
                cur = None
                continue
            if cur is None or not line:
                continue
            k, _, v = line.partition(": ")
            if k == "id":
                cur["id"] = v.strip()
            elif k == "name":
                cur["label"] = v.strip()
            elif k == "def":
                m = re.match(r'"(.*?)(?<!\\)"', v)
                cur["definition"] = (m.group(1) if m else v).replace('\\"', '"')
            elif k == "synonym":
                m = re.match(r'"(.*?)(?<!\\)"\s+(\w+)', v)
                if m:
                    cur["syn"].append((m.group(1), m.group(2)))
            elif k == "is_a":
                cur["parents"].append(v.split("!")[0].split("{")[0].strip())
            elif k == "is_obsolete" and v.strip() == "true":
                cur["obsolete"] = 1
    if cur and "id" in cur and "label" in cur:
        yield cur


def parse_qudt(path: Path, source: str):
    """QUDT vocab files: read with pyoxigraph so labels, symbols, definitions and broader links are exact."""
    import pyoxigraph as ox
    store = ox.Store()
    with open(path, "rb") as f:
        store.load(f, format=ox.RdfFormat.TURTLE)
    q = """
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    PREFIX qudt: <http://qudt.org/schema/qudt/>
    PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
    PREFIX dcterms: <http://purl.org/dc/terms/>
    SELECT ?s ?p ?o WHERE {
      ?s ?p ?o .
      FILTER(?p IN (rdfs:label, qudt:symbol, qudt:ucumCode, skos:altLabel, dcterms:description, qudt:plainTextDescription, skos:broader, qudt:deprecated))
    }"""
    terms = {}
    for s, p, o in store.query(q):
        iri = s.value
        for pre, base in IRI.items():
            if iri.startswith(base):
                tid = f"{pre}:{iri[len(base):]}"
                break
        else:
            continue
        t = terms.setdefault(tid, {"id": tid, "syn": [], "parents": [], "obsolete": 0, "definition": "",
                                   "source": source, "labels": []})
        pn = p.value.rsplit("/", 1)[-1].rsplit("#", 1)[-1]
        val = o.value
        lang = getattr(o, "language", None)
        if pn == "label":
            t["labels"].append((val, lang))
        elif pn in ("symbol", "ucumCode", "altLabel"):
            t["syn"].append((val, "EXACT"))
        elif pn in ("plainTextDescription", "description") and not t["definition"]:
            t["definition"] = re.sub(r"<[^>]+>", "", val)[:600]
        elif pn == "broader":
            for pre, base in IRI.items():
                if val.startswith(base):
                    t["parents"].append(f"{pre}:{val[len(base):]}")
        elif pn == "deprecated" and val.lower() == "true":
            t["obsolete"] = 1
    for t in terms.values():
        en = [v for v, lang in t["labels"] if lang in (None, "en", "en-us", "en-US")]
        allv = [v for v, _ in t["labels"]]
        if not (en or allv):
            continue
        t["label"] = (en or allv)[0]
        t["syn"] += [(v, "EXACT") for v in en[1:]]
        yield t


# ---------------------------------------------------------------- build
def build(cfg: dict | None = None, download: bool = True, log=print, strict: bool = True) -> Path:
    """Index the ontology releases. Bundled files are checked against data/ontologies/MANIFEST.json first,
    so every build of the database holds exactly the same terms (strict=False only warns)."""
    from .provenance import verify_manifest, sha256_file, MANIFEST
    cfg = cfg or load_config()
    verify_manifest(log=log, strict=strict)
    db_path = resolve(cfg, cfg["ontology_db"]["path"])
    if db_path.exists():
        db_path.unlink()
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)
    local_dir = Path(cfg["_root"]) / "data" / "ontologies"
    work_dir = db_path.parent / "ontologies"
    work_dir.mkdir(parents=True, exist_ok=True)
    loaded = []
    for src in cfg["ontology_db"]["sources"]:
        path = local_dir / src["file"]
        if not path.exists():
            path = work_dir / src["file"]
            if not path.exists() and download:
                try:
                    log(f"downloading {src['name']} (not bundled, so not pinned by MANIFEST.json) ...")
                    urllib.request.urlretrieve(src["url"], path)
                except Exception as e:  # optional sources may be unreachable from some networks
                    log(f"  skipped {src['name']}: {e}")
                    path.unlink(missing_ok=True)
                    continue
        if not path.exists():
            log(f"  missing {src['name']} (not downloaded)")
            continue
        parser = parse_obo if src["format"] == "obo" else parse_qudt
        n = 0
        for t in parser(path, src["name"]):
            pre = t["id"].split(":")[0]
            exists = con.execute("SELECT 1 FROM terms WHERE id=?", (t["id"],)).fetchone()
            if exists:  # first source wins (ECTO bundles CHEBI/ENVO copies; native sources listed later add only new IDs)
                continue
            kind = "unit" if pre == "unit" else "quantitykind" if pre == "quantitykind" else "class"
            con.execute("INSERT INTO terms VALUES(?,?,?,?,?,?,?)",
                        (t["id"], pre, t["label"], t["definition"], t["source"], t["obsolete"], kind))
            con.executemany("INSERT INTO synonyms VALUES(?,?,?)", [(t["id"], s, sc) for s, sc in t["syn"]])
            con.executemany("INSERT INTO parents VALUES(?,?)", [(t["id"], p) for p in t["parents"]])
            con.executemany("INSERT INTO keys VALUES(?,?,?)", [(t["id"], _key(nm), nm) for nm in [t["label"]] + [x for x, _ in t["syn"]]])
            con.execute("INSERT INTO term_fts VALUES(?,?,?,?)",
                        (t["id"], t["label"], " | ".join(s for s, _ in t["syn"]), t["definition"]))
            n += 1
        loaded.append(f"{src['name']}={n}")
        log(f"  {src['name']}: {n} terms")
    con.execute("INSERT OR REPLACE INTO meta VALUES('sources', ?)", (", ".join(loaded),))
    if MANIFEST.exists():
        con.execute("INSERT OR REPLACE INTO meta VALUES('manifest_sha256', ?)", (sha256_file(MANIFEST),))
    con.commit()
    con.close()
    return db_path


def build_rdf(cfg: dict | None = None, log=print) -> Path:
    """Mirror the SQLite terms into an Oxigraph store (rdfs:label, skos:altLabel, IAO definition, rdfs:subClassOf)."""
    import pyoxigraph as ox
    cfg = cfg or load_config()
    con = sqlite3.connect(resolve(cfg, cfg["ontology_db"]["path"]))
    store_path = resolve(cfg, cfg["ontology_db"]["rdf_store"])
    store = ox.Store(str(store_path))
    store.clear()
    RDFS = "http://www.w3.org/2000/01/rdf-schema#"
    SKOS = "http://www.w3.org/2004/02/skos/core#"
    OWL = "http://www.w3.org/2002/07/owl#"
    DEF = "http://purl.obolibrary.org/obo/IAO_0000115"
    quads = []
    for tid, label, definition, obsolete in con.execute("SELECT id,label,definition,obsolete FROM terms"):
        s = ox.NamedNode(term_iri(tid))
        quads.append(ox.Quad(s, ox.NamedNode(RDFS + "label"), ox.Literal(label)))
        if definition:
            quads.append(ox.Quad(s, ox.NamedNode(DEF), ox.Literal(definition)))
        if obsolete:
            quads.append(ox.Quad(s, ox.NamedNode(OWL + "deprecated"), ox.Literal("true")))
    for tid, syn in con.execute("SELECT id,synonym FROM synonyms"):
        quads.append(ox.Quad(ox.NamedNode(term_iri(tid)), ox.NamedNode(SKOS + "altLabel"), ox.Literal(syn)))
    for tid, par in con.execute("SELECT id,parent FROM parents"):
        if ":" in par:
            quads.append(ox.Quad(ox.NamedNode(term_iri(tid)), ox.NamedNode(RDFS + "subClassOf"), ox.NamedNode(term_iri(par))))
    store.bulk_extend(quads)
    store.flush()
    log(f"RDF store: {len(quads)} triples at {store_path}")
    return store_path


# ---------------------------------------------------------------- query API
@dataclass
class Candidate:
    id: str
    label: str
    definition: str
    score: float
    matched: str
    source: str
    obsolete: bool

    @property
    def link(self) -> str:
        return term_link(self.id)


def _key(s: str) -> str:
    """Exact-match key: Unicode-normalized (µ→μ, ³→3), lower case, no spaces."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s).lower())


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9.]+", " ", s.lower()).strip()


class OntologyDB:
    def __init__(self, path: str | Path | None = None, cfg: dict | None = None):
        cfg = cfg or load_config()
        self.path = Path(path) if path else resolve(cfg, cfg["ontology_db"]["path"])
        if not self.path.exists():
            raise FileNotFoundError(f"{self.path} not found: run `python -m scms build-ontology-db` first")
        self.con = sqlite3.connect(self.path, check_same_thread=False)

    # -- lookups
    def get(self, tid: str) -> dict | None:
        r = self.con.execute("SELECT id,label,definition,source,obsolete,kind FROM terms WHERE id=?", (tid,)).fetchone()
        if not r:
            return None
        syn = [s for (s,) in self.con.execute("SELECT synonym FROM synonyms WHERE id=?", (tid,))]
        par = [p for (p,) in self.con.execute("SELECT parent FROM parents WHERE id=?", (tid,))]
        return dict(id=r[0], label=r[1], definition=r[2], source=r[3], obsolete=bool(r[4]), kind=r[5],
                    synonyms=syn, parents=par, link=term_link(r[0]))

    def validate(self, tid: str, label: str | None = None) -> tuple[bool, str]:
        t = self.get(tid)
        if not t:
            return False, "ID not found in the ontology releases"
        if t["obsolete"]:
            return False, "term is obsolete"
        if label is not None and _norm(label) != _norm(t["label"]) and _norm(label) not in map(_norm, t["synonyms"]):
            return False, f"label mismatch: ontology says '{t['label']}'"
        return True, "ok"

    def ancestors(self, tid: str, max_depth: int = 30) -> list[str]:
        seen, frontier = [], [tid]
        for _ in range(max_depth):
            nxt = []
            for t in frontier:
                for (p,) in self.con.execute("SELECT parent FROM parents WHERE id=?", (t,)):
                    if p not in seen:
                        seen.append(p)
                        nxt.append(p)
            if not nxt:
                break
            frontier = nxt
        return seen

    def is_a(self, child: str, ancestor: str) -> bool:
        return ancestor in self.ancestors(child)

    # -- retrieval
    def search(self, text: str, prefixes: list[str] | None = None, k: int = 8, include_obsolete: bool = False) -> list[Candidate]:
        """Lexical retrieval: exact label/synonym hits first, then FTS5 BM25, re-ranked by fuzzy similarity."""
        q = _norm(text)
        if not q:
            return []
        pref_sql, pref_args = "", []
        if prefixes:
            pref_sql = " AND t.prefix IN (%s)" % ",".join("?" * len(prefixes))
            pref_args = list(prefixes)
        obs_sql = "" if include_obsolete else " AND t.obsolete=0"
        rows = {}
        # 1. exact label / synonym / symbol (Unicode-normalized, case- and space-insensitive)
        for tid, label, definition, src, obs, matched in self.con.execute(
            f"""SELECT t.id,t.label,t.definition,t.source,t.obsolete,k.name FROM keys k JOIN terms t ON t.id=k.id
                WHERE k.key=?{pref_sql}{obs_sql}""", [_key(text), *pref_args]):
            score = 100.0 if matched == label else 99.0
            if tid not in rows or rows[tid].score < score:
                rows[tid] = Candidate(tid, label, definition or "", score, matched, src, bool(obs))
        # 2. full-text
        tokens = [w for w in q.split() if len(w) > 1]
        if tokens:
            fts_q = " OR ".join('"%s"' % w.replace('"', "") for w in tokens)
            try:
                hits = self.con.execute(
                    f"""SELECT t.id,t.label,t.definition,t.source,t.obsolete,f.synonyms FROM term_fts f JOIN terms t ON t.id=f.id
                        WHERE term_fts MATCH ?{pref_sql}{obs_sql} ORDER BY bm25(term_fts, 0, 10.0, 5.0, 1.0) LIMIT 200""",
                    [fts_q, *pref_args]).fetchall()
            except sqlite3.OperationalError:
                hits = []
            for tid, label, definition, src, obs, syns in hits:
                if tid in rows:
                    continue
                names = [label] + [s for s in (syns or "").split(" | ") if s]
                best = max(names, key=lambda n: fuzz.token_set_ratio(q, _norm(n)))
                score = min(95.0, 0.5 * fuzz.token_set_ratio(q, _norm(best)) + 0.5 * fuzz.ratio(q, _norm(best)))
                rows[tid] = Candidate(tid, label, definition or "", round(score, 1), best, src, bool(obs))
        return sorted(rows.values(), key=lambda c: (-c.score, len(c.label)))[:k]

    def stats(self) -> dict:
        n = dict(self.con.execute("SELECT prefix, count(*) FROM terms GROUP BY prefix ORDER BY 2 DESC").fetchall())
        src = self.con.execute("SELECT value FROM meta WHERE key='sources'").fetchone()
        return {"terms": sum(n.values()), "by_prefix": n, "sources": src[0] if src else ""}
