import csv
import io
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_TMP = tempfile.mkdtemp(prefix="clearview-test-")
os.environ["CLEARVIEW_DATA_DIR"] = _TMP
os.environ["CLEARVIEW_FEED_SECRET"] = "test-secret"

from fastapi.testclient import TestClient  # noqa: E402

from app import db as dbmod  # noqa: E402
from app.main import create_app  # noqa: E402
from scripts.demo_data import generate  # noqa: E402


@pytest.fixture()
def client(tmp_path):
    dbmod.init_engine(f"sqlite:///{tmp_path / 'test.db'}")
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture()
def auth(client):
    r = client.post("/api/workspaces", json={"email": "owner@example.com", "owner_name": "Asha", "language": "en"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def csv_bytes(head, rows) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(head)
    w.writerows(rows)
    return buf.getvalue().encode()


@pytest.fixture()
def load_demo(client, auth):
    """Import the synthetic dataset through the real upload -> map -> validate -> commit flow."""
    def _load(skip=()):
        for cat, (head, rows) in generate().items():
            if cat in skip:
                continue
            r = client.post("/api/imports", headers=auth, data={"category": cat}, files={"file": (f"{cat}.csv", csv_bytes(head, rows), "text/csv")})
            assert r.status_code == 201, r.text
            imp = r.json()
            m = client.put(f"/api/imports/{imp['id']}/mapping", headers=auth, json={"mapping": imp["suggested_mapping"]["mapping"]})
            assert m.status_code == 200, (cat, m.text)
            v = client.post(f"/api/imports/{imp['id']}/validate", headers=auth).json()
            assert v["rejected"] == 0, (cat, v["rejected_sample"])
            c = client.post(f"/api/imports/{imp['id']}/commit", headers=auth, json={})
            assert c.status_code == 200, (cat, c.text)
    return _load
