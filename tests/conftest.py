import pytest
from scms.config import load_config, resolve


@pytest.fixture(scope="session")
def cfg(tmp_path_factory):
    c = load_config()
    if not resolve(c, c["ontology_db"]["path"]).exists():
        from scms import ontology_db
        ontology_db.build(c, download=False, log=lambda *a: None)
    tmp = tmp_path_factory.mktemp("run")
    c["pipeline"]["results_dir"] = str(tmp / "results")
    c["pipeline"]["checkpoint_db"] = str(tmp / "ckpt.sqlite")
    return c
