"""powerscan -> database: run powerscan offline on its own fixture, then import the result."""
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, make_engine
from app.models import Listing, Site
from app.power import powerscan_import

POWERSCAN = Path(__file__).resolve().parents[2] / "powerscan"
pytest.importorskip("yaml")


@pytest.fixture(scope="module")
def scan(tmp_path_factory):
    """powerscan's demo: the Objektvision export fixture, no network."""
    out = tmp_path_factory.mktemp("powerscan")
    r = subprocess.run(
        [sys.executable, "-m", "src.run", "--sources", "objektvision",
         "--objektvision-export", "tests/fixtures/objektvision_export.csv",
         "--out", str(out / "output"), "--state", str(out / "state" / "seen.json"), "--no-spot-check"],
        cwd=POWERSCAN, capture_output=True, text=True, timeout=120)
    (POWERSCAN / "DISCOVERY.md").unlink(missing_ok=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return out


@pytest.fixture()
def session():
    engine = make_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as s:
        yield s


def test_import_loads_full_text_and_classifies(scan, session):
    report = powerscan_import.load(session, scan, geocode=False)
    assert report.rows >= 10 and report.full_text == report.rows and report.new == report.rows
    esbo = session.query(Listing).filter(Listing.full_text.contains("Esbogatan")).first() or \
        session.query(Site).filter(Site.address.contains("Esbogatan")).one().listings[0]
    assert len(esbo.full_text) > 250 or "MW" in esbo.full_text  # the description, not the excerpt
    assert esbo.sheet_kw is not None
    assert all(s.todo is not None for s in session.query(Site))


def test_second_import_changes_nothing(scan, session):
    powerscan_import.load(session, scan, geocode=False)
    report = powerscan_import.load(session, scan, geocode=False)
    assert report.new == 0 and report.updated == 0


def test_missing_run_says_so(tmp_path, session):
    with pytest.raises(FileNotFoundError, match="run powerscan first"):
        powerscan_import.load(session, tmp_path)
