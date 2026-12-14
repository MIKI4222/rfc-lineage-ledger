import json
import os
import re
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen

import pytest


SOURCE = str(Path(__file__).resolve().parents[1] / "contracts/rfc_lineage_ledger.py")
NOW = "2026-12-14T12:00:00+00:00"
STAMP = int(datetime.fromisoformat(NOW).timestamp())


@pytest.fixture
def ledger(direct_deploy, direct_vm):
    direct_vm.warp(NOW)
    return direct_deploy(SOURCE, sdk_version="v0.2.16")


def urls(number):
    name = f"rfc{number:04d}"
    return (
        f"https://www.rfc-editor.org/rfc/{name}.json",
        f"https://datatracker.ietf.org/api/v1/doc/relateddocument/?target__name={name}&relationship__slug__in=obs,updates&limit=64",
    )


def records(number, replaced=(), updated=()):
    def uri(rfc):
        return f"/api/v1/doc/document/rfc{rfc:04d}/"

    rows = [
        {"source": uri(item), "target": uri(number), "relationship": f"/api/v1/name/docrelationshipname/{slug}/"}
        for slug, entries in (("obs", replaced), ("updates", updated))
        for item in entries
    ]
    return (
        {"doc_id": f"RFC{number}", "obsoleted_by": [f"RFC{x}" for x in replaced], "updated_by": [f"RFC{x}" for x in updated]},
        {"meta": {"offset": 0, "next": None, "total_count": len(rows)}, "objects": rows},
    )


def mock(vm, number, payloads, statuses=(200, 200)):
    vm.clear_mocks()
    for url, body, status in zip(urls(number), payloads, statuses, strict=True):
        vm.mock_web("^" + re.escape(url) + "$", {
            "method": "GET", "status": status, "body": body if isinstance(body, str) else json.dumps(body),
        })


def observe(vm, ledger, number, replaced=(), updated=(), revision=0):
    mock(vm, number, records(number, replaced, updated))
    return ledger.observe(number, revision)


def plan(ledger, root, since=0):
    return json.loads(ledger.migration_plan(root, since))


def test_multihop_plan_exposes_missing_frontier_and_ignores_amendments(ledger, direct_vm):
    assert plan(ledger, 4627)["missing"] == [4627]
    assert observe(direct_vm, ledger, 4627, (7159,), (9999,)) == 1
    assert observe(direct_vm, ledger, 7159, (8259,)) == 1
    direct_vm.clear_mocks()
    partial = plan(ledger, 4627)
    assert partial["status"] == "incomplete" and partial["missing"] == [8259]
    assert partial["observed"]["4627"]["updated_by"] == [9999]
    assert observe(direct_vm, ledger, 8259) == 1
    direct_vm.clear_mocks()
    resolved = plan(ledger, 4627, STAMP)
    assert resolved["status"] == "complete"
    assert resolved["terminal_candidates"] == [8259]
    assert sorted(resolved["observed"]) == ["4627", "7159", "8259"]
    assert resolved["missing"] == resolved["stale"] == []


def test_split_is_retained_even_when_branches_merge(ledger, direct_vm):
    observe(direct_vm, ledger, 7230, (9112, 9110))
    observe(direct_vm, ledger, 9110, (9200,))
    observe(direct_vm, ledger, 9112, (9200,))
    observe(direct_vm, ledger, 9200, (), (9300,))
    result = plan(ledger, 7230)
    assert result["status"] == "review_split"
    assert result["splits"] == [7230]
    assert result["terminal_candidates"] == [9200]
    assert result["cycle_entries"] == []


def test_expired_intermediate_node_hides_its_unverified_subtree(ledger, direct_vm):
    observe(direct_vm, ledger, 7159, (8259,))
    direct_vm.warp("2026-12-14T12:00:05+00:00")
    observe(direct_vm, ledger, 4627, (7159,))
    result = plan(ledger, 4627, STAMP + 1)
    assert result["status"] == "incomplete"
    assert result["stale"] == [7159]
    assert result["missing"] == result["terminal_candidates"] == []


def test_cycle_is_reported_and_node_budget_bounds_the_plan(ledger, direct_vm):
    observe(direct_vm, ledger, 1, (2,))
    observe(direct_vm, ledger, 2, (1,))
    cycle = plan(ledger, 1)
    assert cycle["status"] == "incomplete"
    assert cycle["cycle_entries"] == [1]
    for number in range(100, 133):
        observe(direct_vm, ledger, number, (number + 1,))
    long = plan(ledger, 100)
    assert long["status"] == "incomplete"
    assert long["node_limit_reached"] is True
    assert len(long["observed"]) == 32


def test_validator_requires_correct_edges_not_just_valid_json(ledger, direct_vm):
    observe(direct_vm, ledger, 7230, (9112, 9110), (8615,))
    mock(direct_vm, 7230, records(7230, (9110, 9112, 9110), (8615, 8615)))
    assert direct_vm.run_validator() is True
    assert direct_vm.run_validator(leader_result='{"replaced_by":[9110],"updated_by":[8615]}') is False
    assert direct_vm.run_validator(leader_result='{"replaced_by":[8615,9110,9112],"updated_by":[]}') is False
    mock(direct_vm, 7230, records(7230, (9110,), (8615,)))
    assert direct_vm.run_validator() is False


@pytest.mark.parametrize("failure", ["conflict", "wrong-target", "pagination", "malformed", "outage"])
def test_invalid_sources_and_revision_guard_preserve_state(ledger, direct_vm, failure):
    observe(direct_vm, ledger, 7230, (9110, 9112), (8615,))
    before = ledger.get_rfc(7230)
    direct_vm.clear_mocks()
    with direct_vm.expect_revert("revision mismatch"):
        ledger.observe(7230, 0)
    editor, tracker = records(7230, (9110, 9112), (8615,))
    statuses = (200, 200)
    if failure == "conflict":
        editor["obsoleted_by"].pop()
    elif failure == "wrong-target":
        tracker["objects"][0]["target"] = "/api/v1/doc/document/rfc1234/"
    elif failure == "pagination":
        tracker["meta"]["next"] = "/another/page"
    elif failure == "malformed":
        editor = "{"
    elif failure == "outage":
        statuses = (200, 429)
    direct_vm.warp("2026-12-14T12:00:05+00:00")
    mock(direct_vm, 7230, (editor, tracker), statuses)
    with direct_vm.expect_revert():
        ledger.observe(7230, 1)
    assert ledger.get_rfc(7230) == before


def live(number):
    payloads = []
    for url in urls(number):
        req = Request(url, headers={"Accept": "application/json", "User-Agent": "RFCLineageLedgerExamples/1.0"})
        with urlopen(req, timeout=20) as response:
            payloads.append(json.load(response))
    return payloads


@pytest.mark.skipif(os.getenv("GENLAYER_LIVE_EXAMPLES") != "1", reason="opt-in API requests")
def test_live_json_and_http_lineages(ledger, direct_vm):
    for number in (4627, 7159, 8259, 7230, 9110, 9112):
        mock(direct_vm, number, live(number))
        assert ledger.observe(number, 0) == 1
    mock(direct_vm, 9112, live(9112))
    assert direct_vm.run_validator() is True
    assert plan(ledger, 4627)["terminal_candidates"] == [8259]
    http = plan(ledger, 7230)
    assert http["status"] == "review_split"
    assert http["terminal_candidates"] == [9110, 9112]
    assert http["observed"]["7230"]["updated_by"] == [8615]
