# RFC Lineage Ledger

RFC Lineage Ledger is a standalone GenLayer Intelligent Contract for dependency inventories, standards reviews, and protocol migration workflows. It turns official RFC relationship metadata into a versioned on-chain graph. A consumer can ask which documents form the latest verified replacement frontier and which branches still need fresh evidence.

When an older RFC is replaced by several documents, a migration plan preserves the split. Amendments are attached to the RFC they update. They do not become replacement edges. For example, RFC 7230 was replaced in parts by RFCs 9110 and 9112, while RFC 8615 is listed separately as an update. [RFC Editor record for RFC 7230](https://www.rfc-editor.org/info/rfc7230/) · [IETF guide to RFC relationships](https://www.ietf.org/blog/how-read-rfc/)

## Consensus

1. `observe(number, expected_revision)` reads the RFC Editor's per-document JSON and the IETF Datatracker's incoming `obs` and `updates` relations. The contract checks the RFC number in the metadata, validates relation targets and rejects a partial or paginated response.
2. Each source's relationships are converted to sorted, deduplicated integer lists. The two sources must agree on replacements and amendments separately. Unrelated metadata, order and duplicate entries have no effect.
3. Each validator repeats the two HTTP reads and independently reconstructs the complete normalized evidence. It accepts the leader only when that evidence matches exactly. Recognized source or consistency errors may agree on a reverted transaction. Reverts preserve the previous revision and timestamp.
4. A successful observation stores one checkpoint per RFC with the GenVM transaction timestamp. Any caller can refresh a record by supplying its current revision. The first observation uses revision `0`.

The IETF indexes may share upstream metadata. The contract checks consistency between their public views and independently repeats the collection across validators. A timestamp describes when the observation was accepted using the transaction clock. RFC relevance, maturity and implementation compatibility require separate review.

[RFC Editor service](https://www.rfc-editor.org/) · [Datatracker API](https://datatracker.ietf.org/api/) · [GenLayer Equivalence Principle](https://docs.genlayer.com/developers/intelligent-contracts/equivalence-principle)

## Public methods

| Method | Result |
| --- | --- |
| `observe(number, expected_revision)` | Permissionless consensus refresh. Returns the new `u64` revision. |
| `get_rfc(number)` | Returns a JSON string. Decode it for `rfc`, `revision`, `checked_at`, `replaced_by`, and `updated_by`. An unseen RFC reports revision `0`. |
| `migration_plan(number, min_checked_at)` | Returns a JSON string with the graph, terminal candidates, splits, and blockers. It reads previously accepted observations and performs no external requests. |

RFC numbers between `1` and `99999` are accepted. `min_checked_at` is Unix time in seconds. Consumers choose a freshness threshold and should read finalized state when acting on the result. The graph includes each traversed fresh RFC’s revision, time, and both edge lists.

- `complete` means the checked component reaches terminal candidates without a recorded split or blocker. A terminal has no recorded replacement in its fresh observation. It may still have amendments.
- `review_split` records at least one split. Read all branches even if they converge on the same terminal.
- `incomplete` identifies missing or stale observations, a cycle entry, or the 32-node traversal bound. Any terminal candidates in this result represent partial evidence.

## Reproduce on GenLayer Studio

Deploy `contracts/rfc_lineage_ledger.py` without constructor parameters and use **Full Consensus**. Run each write on a fresh instance and wait for successful finalization before reading state.

| Scenario | Observations | Finalized read and expected result |
| --- | --- | --- |
| JSON standards lineage | `observe(4627, 0)` then `observe(7159, 0)` | `migration_plan(4627, 0)` returns `incomplete` with `missing: [8259]` |
| Close the JSON frontier | `observe(8259, 0)` | `migration_plan(4627, 0)` returns `complete` with `terminal_candidates: [8259]` |
| HTTP split | `observe(7230, 0)`, `observe(9110, 0)`, `observe(9112, 0)` | `migration_plan(7230, 0)` returns `review_split` with terminals `[9110, 9112]` and RFC 8615 listed as an amendment of RFC 7230 |
| Stale writer | Repeat `observe(4627, 0)` | Expected execution error. Revision remains `1` |

The public examples were checked with live RFC Editor and Datatracker payloads in Direct Mode on 2026-12-14. The example freshness threshold `0` allows observations of any age for reproduction. [RFC 4627](https://www.rfc-editor.org/info/rfc4627/) · [RFC 7159](https://www.rfc-editor.org/info/rfc7159/) · [RFC 8259](https://www.rfc-editor.org/info/rfc8259/)

## Verified Studio Dev deployment

The [contract](https://explorer-studio-next.genlayer.com/address/0x48723946846bbBbD06Cd0d174BdcC4ea2f4c70F4) runs on GenLayer Studio Dev (chain ID `61997`). The deployment and all three observations below reached `FINALIZED` with successful execution.

| Transaction | Sender |
| --- | --- |
| [Deploy contract](https://explorer-studio-next.genlayer.com/tx/0xd876bcf99843d58b4250c1a1c65edf188cab5b63ad94e958cb6aec6e003d7ed9) | Deployer |
| [Observe RFC 7230](https://explorer-studio-next.genlayer.com/tx/0x677893a4b4d078314f0a30486173f98cbee4c99641ec6df87b71758f8e84346c) | Test account |
| [Observe RFC 9110](https://explorer-studio-next.genlayer.com/tx/0x6762eeb607939b6e093b5ebaef2442ddefa3ec51d630ad6d9a2f8e354de65cb9) | Test account |
| [Observe RFC 9112](https://explorer-studio-next.genlayer.com/tx/0xba3f5994457eba1ca98dc8e47eefa702be0db0ea49f750300a4f0e04a2825f3a) | Deployer |

Before the RFC 9112 observation, the finalized plan reported `incomplete` and listed RFC 9112 as missing. After it finalized, the plan returned `review_split`, terminal candidates `[9110, 9112]`, and an empty `missing` list. RFC 8615 remained an amendment on RFC 7230. Requiring a timestamp one second newer than the RFC 7230 observation returned `incomplete` and `stale: [7230]`.

## Tests

Run from the repository root with Python 3.12.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
genvm-lint check contracts/rfc_lineage_ledger.py
```

Set `GENLAYER_LIVE_EXAMPLES=1` to include the live test. It fetches the official endpoints for the examples and re-fetches the validator inputs. Other tests cover fork convergence, stale intermediate RFCs, cycles and the traversal limit, duplicate and reordered evidence, plausible forged edges, out-of-sync indexes, invalid targets, truncation and upstream failure. The tests pin a Direct Mode SDK version. It may be downloaded on the first run.
