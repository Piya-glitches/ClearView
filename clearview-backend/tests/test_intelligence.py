from datetime import date, timedelta

H = {"X-Feed-Secret": "test-secret"}


def _ev(**kw):
    base = {"event_id": "evt-1", "title": "Petrochemical feedstock prices rise", "event_type": "price_change", "verification_status": "corroborated",
            "confidence": 0.9, "affected_materials": ["HDPE"], "effects": {"price_change_pct": 8}, "effective_date": (date.today() + timedelta(days=10)).isoformat(),
            "sources": [{"url": "https://a.example/1", "publisher": "A News"}, {"url": "https://b.example/2", "publisher": "B Times"}]}
    return base | kw


def _push(client, events, version="v1"):
    return client.post("/api/feed/snapshots", headers=H, json={"version": version, "generated_at": "2026-11-28T06:00:00Z", "source_coverage": ["A News", "B Times"], "events": events})


def test_operations_overview_and_graph(client, auth, load_demo):
    load_demo()
    o = client.get("/api/operations", headers=auth).json()
    assert set(o["sections"]) == {"supply_chain", "warehouse", "production", "orders"} and o["has_data"]
    wh = client.get("/api/operations/warehouse", headers=auth).json()
    hdpe = next(m for m in wh["materials"] if m["code"] == "HDPE-01")
    # demand 500k*0.045*1.02 + 300k*0.03*1.02 = 32,130 kg vs 18,000 on hand -> stockout inside plan window
    assert hdpe["stockout_date"] and hdpe["status"] in ("risk", "watch")
    pp = next(m for m in wh["materials"] if m["code"] == "PP-01")
    assert pp["incoming"] == 10000
    g = client.get("/api/operations/graph", headers=auth).json()
    assert {"supplier", "material", "product", "order"} <= {n["type"] for n in g["nodes"]}
    assert client.get("/api/operations/bogus", headers=auth).status_code == 404


def test_feed_security_and_validation(client, auth):
    assert client.post("/api/feed/snapshots", json={}).status_code == 401
    bad = _ev(event_id="bad", verification_status="corroborated", sources=[{"url": "https://a.example", "publisher": "A"}])
    r = _push(client, [_ev(), bad]).json()
    assert r["accepted"] == 1 and "2 independent sources" in r["rejected"][0]["errors"][0]
    assert _push(client, [_ev()]).json()["duplicate"] is True
    assert client.get("/api/feed/status", headers=auth).json()["latest_snapshot"]["event_count"] == 1


def test_price_event_to_alert_to_decision_to_outcome(client, auth, load_demo):
    load_demo()
    client.post("/api/onboarding/answers", headers=auth, json={"key": "cash_available", "value": "10 lakh"})
    _push(client, [_ev()])
    alerts = client.get("/api/alerts", headers=auth).json()["items"]
    a = next(x for x in alerts if x["material_code"] == "HDPE-01")
    assert a["severity"] in ("critical", "high", "medium") and a["basis"] == "verified"
    d = client.get(f"/api/alerts/{a['id']}", headers=auth).json()
    assert d["analysis"]["cost_impact"] > 0 and d["scenarios"][0]["rank"] == 1
    types = {s["type"] for s in d["scenarios"]}
    assert {"do_nothing", "accelerated_purchase", "alternate_supplier"} <= types
    best = next(s for s in d["scenarios"] if s["feasible"] and s["type"] != "do_nothing")
    # decision validation
    assert client.post(f"/api/alerts/{a['id']}/decision", headers=auth, json={"action": "reject"}).status_code == 422
    r = client.post(f"/api/alerts/{a['id']}/decision", headers=auth, json={"action": "accept", "scenario_key": best["key"], "reason": "fastest"})
    assert r.status_code == 201
    out = client.post(f"/api/decisions/{r.json()['id']}/outcome", headers=auth, json={"actual_cost": best["cash_required"] + 500, "stockout_occurred": False}).json()
    assert out["outcome"]["cost_variance"] == 500
    prefs = client.get("/api/preferences", headers=auth).json()
    assert prefs["accept_rate"][best["type"]] == 1.0
    assert client.get("/api/dashboard", headers=auth).json()["alerts"]["open"] >= 0


def test_unverified_and_withdrawn_events_do_not_alert(client, auth, load_demo):
    load_demo()
    _push(client, [_ev(verification_status="unverified", sources=[])], "v1")
    assert not [a for a in client.get("/api/alerts", headers=auth).json()["items"]]
    ev = client.get("/api/events?relevant_only=true", headers=auth).json()["items"]
    assert ev and ev[0]["relevant"]
    _push(client, [_ev()], "v2")
    assert client.get("/api/alerts", headers=auth).json()["items"]
    _push(client, [_ev(verification_status="withdrawn", sources=[])], "v3")
    assert not client.get("/api/alerts", headers=auth).json()["items"]
    hist = client.get(f"/api/events/{ev[0]['id']}", headers=auth).json()["status_history"]
    assert [h["status"] for h in hist] == ["unverified", "corroborated", "withdrawn"]


def test_supplier_shutdown_statement_is_scenario(client, auth, load_demo):
    load_demo()
    r = client.post("/api/events/statement", headers=auth, json={"text": "Gujarat Polymers is shutting down in six months", "event_type": "supplier_shutdown",
                    "suppliers": ["Gujarat Polymers", "Ghost Supplier"], "supplier_shutdown": True, "effective_date": (date.today() + timedelta(days=5)).isoformat()}).json()
    assert r["checks"]["suppliers_found"] == ["S1"] and r["checks"]["suppliers_not_found"] == ["Ghost Supplier"]
    alerts = client.get("/api/alerts?min_severity=low", headers=auth).json()["items"]
    mine = [a for a in alerts if a["basis"] == "scenario_assumption"]
    assert mine and "unverified" in mine[0]["event"]["label"]
    detail = client.get(f"/api/alerts/{mine[0]['id']}", headers=auth).json()
    s1 = [s for s in detail["scenarios"] if s["key"] == "accelerated_purchase:S1"]
    assert s1 and not s1[0]["feasible"]


def test_regional_disruption_and_targeted_search_privacy(client, auth, load_demo):
    load_demo()
    _push(client, [_ev(event_id="rain", title="Cyclone disrupts Gujarat ports", event_type="supply_disruption", affected_materials=[],
                       affected_regions=["Gujarat"], effects={"disruption_days": 14}, effective_date=date.today().isoformat())])
    items = client.get("/api/alerts?min_severity=low", headers=auth).json()["items"]
    assert any(i["material_code"] == "HDPE-01" for i in items)
    p = client.post("/api/targeted-search/proposals", headers=auth, json={"query": "HDPE tariff", "fields": {"sector": "manufacturing", "business_name": "Utkal", "region": "India"}}).json()
    assert p["blocked_fields"] == ["business_name"] and set(p["will_leave_device"]) == {"sector", "region"}
    before = client.get("/api/privacy/outbound-log", headers=auth).json()
    client.post(f"/api/targeted-search/proposals/{p['id']}/approve", headers=auth)
    assert len(client.get("/api/privacy/outbound-log", headers=auth).json()) == len(before) + 1
    assert client.post(f"/api/targeted-search/proposals/{p['id']}/approve", headers=auth).status_code == 409


def test_erase_workspace(client, auth, load_demo):
    load_demo()
    assert client.delete("/api/workspaces/me", headers=auth).status_code == 204
    assert client.get("/api/workspaces/me", headers=auth).status_code == 401
