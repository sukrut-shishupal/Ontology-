from scms.ontology_db import OntologyDB


def test_exact_symbol_and_synonym_lookup(cfg):
    db = OntologyDB(cfg=cfg)
    assert db.search("µg/m3", ["unit"])[0].id == "unit:MicroGM-PER-M3"
    assert db.search("PM2.5", ["ENVO"])[0].id == "ENVO:01000415"
    assert db.search("ozone", ["CHEBI"])[0].id == "CHEBI:25812"


def test_validate_rejects_bad_ids_and_labels(cfg):
    db = OntologyDB(cfg=cfg)
    assert db.validate("ENVO:01000415", "fine respirable suspended particulate matter")[0]
    assert not db.validate("CHEBI:99999999")[0]
    ok, why = db.validate("CHEBI:25812", "nitrogen dioxide")
    assert not ok and "label mismatch" in why


def test_hierarchy(cfg):
    db = OntologyDB(cfg=cfg)
    assert db.is_a("ENVO:01000416", "ENVO:01000415")  # UFP is a kind of PM2.5 in ENVO
    assert db.is_a("ENVO:01000415", "ENVO:00010505")  # ... and an aerosol
