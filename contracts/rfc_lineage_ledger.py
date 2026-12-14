# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }

"""Consensus-backed RFC supersession edges and bounded migration plans."""

import datetime
import json
import re
from dataclasses import dataclass

from genlayer import TreeMap, allow_storage, gl, u64


RFC_EDITOR = "https://www.rfc-editor.org/rfc/"
DATATRACKER = "https://datatracker.ietf.org/api/v1/doc/relateddocument/"
DOCUMENT_URI = r"/api/v1/doc/document/rfc([0-9]{1,5})/"
OBS = "/api/v1/name/docrelationshipname/obs/"
UPDATE = "/api/v1/name/docrelationshipname/updates/"
MAX_RFC = 99_999
MAX_PLAN_NODES = 32
MAX_RELATIONS = 64
MAX_BODY = 256 * 1024
MAX_U64 = (1 << 64) - 1


@allow_storage
@dataclass
class Observation:
    revision: u64
    checked_at: u64
    edges: str


def _valid_rfc(number: int) -> int:
    if not 1 <= number <= MAX_RFC:
        raise gl.vm.UserError("RFC number must be between 1 and 99999")
    return number


def _object(value, error: str) -> dict:
    if not isinstance(value, dict):
        raise gl.vm.UserError(error)
    return value


def _json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _fetch(url: str, source: str) -> dict:
    response = gl.nondet.web.get(url, headers={"Accept": "application/json"})
    if response.status != 200 or response.body is None or len(response.body) > MAX_BODY:
        raise gl.vm.UserError(source + ": unavailable or oversized response")
    try:
        parsed = json.loads(response.body)
    except (ValueError, RecursionError):
        raise gl.vm.UserError(source + ": invalid JSON") from None
    return _object(parsed, source + ": unexpected response")


def _id(value, pattern: str, error: str) -> int:
    match = re.fullmatch(pattern, value, re.IGNORECASE) if isinstance(value, str) else None
    if not match or not 1 <= int(match[1]) <= MAX_RFC:
        raise gl.vm.UserError(error)
    return int(match[1])


def _editor_links(items, number: int) -> list[int]:
    error = "RFC Editor: invalid related RFC list"
    if not isinstance(items, list) or len(items) > MAX_RELATIONS:
        raise gl.vm.UserError(error)
    found = {_id(item, r"RFC([0-9]{1,5})", error) for item in items}
    if number in found:
        raise gl.vm.UserError(error)
    return sorted(found)


def _editor(number: int) -> tuple[list[int], list[int]]:
    data = _fetch(RFC_EDITOR + f"rfc{number:04d}.json", "RFC Editor")
    error = "RFC Editor: identity mismatch"
    if _id(data.get("doc_id"), r"RFC([0-9]{1,5})", error) != number:
        raise gl.vm.UserError(error)
    return _editor_links(data.get("obsoleted_by"), number), _editor_links(data.get("updated_by"), number)


def _datatracker(number: int) -> tuple[list[int], list[int]]:
    url = DATATRACKER + f"?target__name=rfc{number:04d}&relationship__slug__in=obs,updates&limit={MAX_RELATIONS}"
    document = _fetch(url, "Datatracker")
    error = "Datatracker: invalid or incomplete relationship result"
    meta = _object(document.get("meta"), error)
    rows = document.get("objects")
    if (
        not isinstance(rows, list) or len(rows) > MAX_RELATIONS
        or "next" not in meta or meta["next"] is not None
        or type(meta.get("offset")) is not int or meta["offset"] != 0
        or type(meta.get("total_count")) is not int or meta["total_count"] != len(rows)
    ):
        raise gl.vm.UserError(error)
    replaced = set()
    amended = set()
    for raw in rows:
        row = _object(raw, error)
        source = _id(row.get("source"), DOCUMENT_URI, error)
        target = _id(row.get("target"), DOCUMENT_URI, error)
        relation = row.get("relationship")
        if target != number or source == number or relation not in (OBS, UPDATE):
            raise gl.vm.UserError(error)
        (replaced if relation == OBS else amended).add(source)
    return sorted(replaced), sorted(amended)


def _observe_edges(number: int) -> str:
    editor = _editor(number)
    if editor != _datatracker(number):
        raise gl.vm.UserError("RFC Editor and Datatracker disagree on RFC relationships")
    return _json({"replaced_by": editor[0], "updated_by": editor[1]})


class RFCLineageLedger(gl.Contract):
    observations: TreeMap[str, Observation]

    def __init__(self):
        pass

    @gl.public.write
    def observe(self, number: u64, expected_revision: u64) -> u64:
        """Refresh one RFC's edges using both official indexes."""
        rfc = _valid_rfc(int(number))
        key = str(rfc)
        previous = self.observations.get(key)
        revision = int(previous.revision) if previous is not None else 0
        if revision != expected_revision or revision == MAX_U64:
            raise gl.vm.UserError("Observation revision mismatch or exhausted")
        checked_at = u64(int(datetime.datetime.now(datetime.timezone.utc).timestamp()))
        if previous is not None and checked_at < previous.checked_at:
            raise gl.vm.UserError("Observation predates the stored revision")

        def collect() -> str:
            return _observe_edges(rfc)

        def validate(proposal: gl.vm.Result) -> bool:
            try:
                independent = collect()
            except gl.vm.UserError as error:
                return isinstance(proposal, gl.vm.UserError) and proposal.message == error.message
            return isinstance(proposal, gl.vm.Return) and proposal.calldata == independent

        edges = gl.vm.run_nondet_unsafe(collect, validate)
        next_revision = u64(revision + 1)
        self.observations[key] = Observation(next_revision, checked_at, edges)
        return next_revision

    @gl.public.view
    def get_rfc(self, number: u64) -> str:
        """Return a canonical JSON document with exact integer and array fields."""
        rfc = _valid_rfc(int(number))
        item = self.observations.get(str(rfc))
        if item is None:
            return _json({"rfc": rfc, "revision": 0})
        return _json({
            "rfc": rfc, "revision": int(item.revision), "checked_at": int(item.checked_at),
            **json.loads(item.edges),
        })

    @gl.public.view
    def migration_plan(self, number: u64, min_checked_at: u64) -> str:
        """Resolve the checked graph with an explicit frontier for unfinished work."""
        root = _valid_rfc(int(number))
        seen = set()
        active = set()
        terminals = set()
        missing = set()
        stale = set()
        cycles = set()
        splits = set()
        graph = {}
        limited = False

        def visit(current: int) -> None:
            nonlocal limited
            if current in active:
                cycles.add(current)
                return
            if current in seen:
                return
            if len(seen) >= MAX_PLAN_NODES:
                limited = True
                return
            seen.add(current)
            item = self.observations.get(str(current))
            if item is None:
                missing.add(current)
                return
            if item.checked_at < min_checked_at:
                stale.add(current)
                return
            edges = json.loads(item.edges)
            graph[str(current)] = {"revision": int(item.revision), "checked_at": int(item.checked_at), **edges}
            successors = edges["replaced_by"]
            if not successors:
                terminals.add(current)
                return
            if len(successors) > 1:
                splits.add(current)
            active.add(current)
            for successor in successors:
                visit(successor)
            active.remove(current)

        visit(root)
        if missing or stale or cycles or limited:
            status = "incomplete"
        elif splits:
            status = "review_split"
        else:
            status = "complete"
        return _json({
            "rfc": root, "status": status, "terminal_candidates": sorted(terminals),
            "missing": sorted(missing), "stale": sorted(stale), "cycle_entries": sorted(cycles),
            "splits": sorted(splits), "node_limit_reached": limited, "observed": graph,
        })
