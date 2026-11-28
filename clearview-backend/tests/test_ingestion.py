from tests.conftest import csv_bytes


def _up(client, auth, cat, head, rows, name="f.csv"):
    return client.post("/api/imports", headers=auth, data={"category": cat}, files={"file": (name, csv_bytes(head, rows), "text/csv")})


def test_mapping_suggestion_and_commit(client, auth, load_demo):
    load_demo()
    s = client.get("/api/data/summary", headers=auth).json()["categories"]
    assert s["suppliers"]["records"] == 3 and s["bom"]["records"] == 4 and s["orders"]["records"] == 4


def test_rejects_bad_rows_and_requires_ack(client, auth, load_demo):
    load_demo(skip=("bom", "production", "orders", "purchase_orders", "supplier_materials"))
    head = ["Product", "Material", "Qty per Unit"]
    rows = [["P-JAR", "HDPE-01", 0.045], ["P-JAR", "NOPE-99", 0.1], ["P-BTL", "HDPE-01", -3], ["P-JAR", "HDPE-01", 0.2]]
    imp = _up(client, auth, "bom", head, rows).json()
    client.put(f"/api/imports/{imp['id']}/mapping", headers=auth, json={"mapping": imp["suggested_mapping"]["mapping"]})
    v = client.post(f"/api/imports/{imp['id']}/validate", headers=auth).json()
    assert v["accepted"] == 1 and v["rejected"] == 3
    assert client.post(f"/api/imports/{imp['id']}/commit", headers=auth, json={}).status_code == 422
    assert "NOPE-99" in client.get(f"/api/imports/{imp['id']}/error-report", headers=auth).text
    ok = client.post(f"/api/imports/{imp['id']}/commit", headers=auth, json={"acknowledge_rejects": True})
    assert ok.status_code == 200 and ok.json()["result"]["created"] == 1


def test_idempotent_reupload(client, auth, load_demo):
    load_demo()
    head, rows = ["Supplier Code", "Supplier Name"], [["S1", "Gujarat Polymers Ltd"]]
    for _ in range(2):
        imp = _up(client, auth, "suppliers", head, rows).json()
        client.put(f"/api/imports/{imp['id']}/mapping", headers=auth, json={"mapping": imp["suggested_mapping"]["mapping"], "mode": "upsert"})
        client.post(f"/api/imports/{imp['id']}/validate", headers=auth)
        last = client.post(f"/api/imports/{imp['id']}/commit", headers=auth, json={}).json()
    assert "duplicate_of" in last["result"]
    assert client.get("/api/data/summary", headers=auth).json()["categories"]["suppliers"]["records"] == 3


def test_upload_security(client, auth):
    assert _up(client, auth, "suppliers", ["a"], [["1"]], name="x.exe").status_code == 422
    fake = client.post("/api/imports", headers=auth, data={"category": "suppliers"}, files={"file": ("x.xlsx", b"not a zip", "application/octet-stream")})
    assert fake.status_code == 422
    assert client.post("/api/imports", headers=auth, data={"category": "bogus"}, files={"file": ("x.csv", b"a\n1", "text/csv")}).status_code == 422
    assert client.get("/api/imports").status_code == 401


def test_missing_required_mapping_blocked(client, auth):
    imp = _up(client, auth, "suppliers", ["foo", "bar"], [["1", "2"]]).json()
    r = client.put(f"/api/imports/{imp['id']}/mapping", headers=auth, json={"mapping": {"name": None}})
    assert r.status_code == 422 and "name" in r.text


def test_document_upload_text_extraction(client, auth):
    r = client.post("/api/imports", headers=auth, data={"category": "documents"}, files={"file": ("notes.txt", b"Supply contract with Gujarat Polymers.", "text/plain")})
    assert r.status_code == 201 and r.json()["status"] == "committed"
    doc = client.get("/api/documents", headers=auth).json()[0]
    assert doc["extraction_status"] == "text_extracted"
    assert client.get(f"/api/documents/{doc['id']}/chunks", headers=auth).json()["chunks"][0]["text"].startswith("Supply")
