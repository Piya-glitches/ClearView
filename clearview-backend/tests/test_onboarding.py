def test_flow_and_dependencies(client, auth):
    q = client.get("/api/onboarding/next", headers=auth).json()["question"]
    assert q["key"] == "owner_name" and "Namaste" in q["prompt"]
    r = client.post("/api/onboarding/answers", headers=auth, json={"key": "owner_name", "value": "Asha"}).json()
    assert r["next"]["key"] == "business_name"
    r = client.post("/api/onboarding/answers", headers=auth, json={"key": "business_name", "value": "Utkal Packaging"}).json()
    assert "Utkal Packaging" not in r["next"]["prompt"] or r["next"]["key"] == "sector"
    assert r["next"]["key"] == "sector" and "Utkal Packaging" in r["next"]["prompt"]
    client.post("/api/onboarding/answers", headers=auth, json={"key": "sector", "value": "Manufacturing", "source": "option"})
    assert client.get("/api/onboarding/next", headers=auth).json()["question"]["key"] == "manufacturing_subtype"
    client.post("/api/onboarding/answers", headers=auth, json={"key": "sector", "value": "retail_trade", "source": "option"})
    keys = [i["key"] for i in client.get("/api/onboarding/state", headers=auth).json()["items"]]
    assert "manufacturing_subtype" not in keys


def test_validation_and_confirmation(client, auth):
    assert client.post("/api/onboarding/answers", headers=auth, json={"key": "risk_appetite", "value": "reckless"}).status_code == 422
    r = client.post("/api/onboarding/answers", headers=auth, json={"key": "cash_available", "value": "15 lakh"}).json()
    assert r["fact"]["value"] == 1_500_000 and r["needs_confirmation"]
    c = client.post("/api/onboarding/confirm", headers=auth, json={"key": "cash_available"}).json()
    assert c["fact"]["status"] == "confirmed" and c["fact"]["version"] == 2
    assert client.post("/api/onboarding/answers", headers=auth, json={"key": "cash_available", "value": "lots"}).status_code == 422
    assert client.post("/api/onboarding/answers", headers=auth, json={"key": "nope", "value": "x"}).status_code == 404


def test_other_option_skip_bulk_and_hindi(client, auth):
    r = client.post("/api/onboarding/answers", headers=auth, json={"key": "sector", "value": "Handicrafts"}).json()
    assert r["fact"]["value"] == {"value": "other", "other_text": "Handicrafts"} and r["warnings"]
    client.post("/api/onboarding/skip", headers=auth, json={"key": "location_city"})
    assert [i for i in client.get("/api/onboarding/state", headers=auth).json()["items"] if i["key"] == "location_city"][0]["state"] == "skipped"
    b = client.post("/api/onboarding/facts/bulk", headers=auth, json=[{"key": "business_name", "value": "ABC Plastics", "confidence": 0.5}, {"key": "zzz", "value": 1}]).json()
    assert b["results"][0]["stored"] and not b["results"][1]["stored"]
    assert client.get("/api/onboarding/profile", headers=auth).json()["business_name"]["status"] == "unconfirmed"
    client.patch("/api/workspaces/me", headers=auth, json={"language": "hi"})
    prompt = client.get("/api/onboarding/next", headers=auth).json()["question"]["prompt"]
    assert any("\u0900" <= ch <= "\u097f" for ch in prompt)
