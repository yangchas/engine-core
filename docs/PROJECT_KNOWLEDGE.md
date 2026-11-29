# Project Knowledge

- `[VERIFIED 2026-11-30 — symbiotic resonance retrospective smoke]` The isolated retrospective reconstruction selected 600410 for both variants on 2026-11-18 and none on 2026-11-20; supplied cache records were fetched after those dates and are excluded by runtime availability filtering. This does not establish historical live availability or execution. Details: `docs/evidence/symbiotic-resonance-20261130.md`.

- `[VERIFIED 2026-11-28 — Shadow EOD temperature]` The daily-kline-only six-component temperature uses strictly prior 60-session midranks; TDengine had no daily-kline rows before 2026-05-12, so the 137-record seed contains 39 warmup nulls. Two isolated retrospective TDengine shadow runs confirmed the requested November 23 ICE and November 25 auction decisions. Evidence and limits: `docs/evidence/shadow-phase26-20261128.md`.

- `[VERIFIED 2026-11-12 — C988 isolated Guardian check]` The candidate default
  Kaipan handler reused a 93-row isolated Redis pool for 2026-11-10. The
  limit-reasons postcondition's second date rollback also occurs at baseline
  ba47943; it is not introduced by the pool migration. Evidence:
  `/home/exedev/fw/evidence/C988/real_check_final.log`. This is not deployment.

- `[VERIFIED 2026-11-11 — C984 isolated pool producer]` For 2026-11-10,
  the candidate producer published 93 real Kaipan rows and 27 fields to an
  isolated Redis key despite an injected TD recovery failure. Shared, slice and
  prep readers matched the source; a repeat made no source, TD, catalog or Redis
  write calls. Existing TD recovery preserved the original source digest,
  version and visibility time and marked the result degraded. This is isolated
  candidate evidence, not deployment. Evidence: `/home/exedev/fw/evidence/C984/`.
  A later isolated retry preserved the TD-recovered degraded view without a
  source, TD, catalog or Redis write; dry-run skipped writes with a fault-injected
  TTL. Recorded Wencai and TD-derived fixtures cover same-rank retries and upgrades.

- `[VERIFIED 2026-11-11 — C982 isolated pool view]` The candidate Redis pool
  view for 2026-11-10 retained 93 real rows with zero source-field differences,
  original version and visibility time. The isolated key expires at Shanghai
  midnight on the fifth subsequent trading day; a missing key falls back to TD
  with degraded status. Consumer pool reads used no TD or catalog on the hot
  path. This is an isolated candidate, not evidence of deployment or live
  visibility. Evidence: `/home/exedev/fw/evidence/C982/`.

- `[VERIFIED 2026-11-11 — C978 candidate consumer]` The isolated C977 C++
  producer's TD-derived Redis strings were read through Core's auction input
  chain: 0920/0924/0925 had 4,885/5,076/5,215 candidates, respectively. A
  0924 missing-key injection used TD and marked the product degraded while
  retaining the Redis 0925 candidates. This is a derived test view, not raw
  historical capture or proof of online deployment or live visibility.
  Evidence: `/home/exedev/fw/evidence/C978/` and
  `tests/fixtures/redis_views/PROVENANCE_c977_2026-11-11.md`.

- `[VERIFIED 2026-10-29 — C607 local-universe fallback]` Daily K-line gapfill
  resolves each affected date against the latest cataloged `symbol_universe`
  partition on or before that date. If the target uses an earlier partition,
  `universe_fallback_from` is returned and persisted in its daily-kline metadata.
  Verified with captured C540/C594 rows; this records implementation behavior,
  not a market-wide rule. Evidence: `/home/exedev/fw/reports/C607.md`.

- `[VERIFIED 2026-10-27 — C564 WenCai daily-kline guard]` WenCai numeric
  column suffixes (`[YYYYMMDD]`) are checked against the requested date. After
  local active-universe completeness passes, the prior-session close and
  `pct_chg` consistency must also meet the configured threshold; missing
  reference data or either date conflict is rejected. Partial/low-coverage
  responses retry within the WenCai tier and leave a checkpoint, not a daily
  partition; same-day WenCai artifacts remain provisional and do not advance
  `latest`. The two real 2026-10-26 attempts returned 177 rows (3.39%) and
  correctly exited 30 as partial, with no partition; 2026-10-27 was not queried
  within the two-request budget. Evidence: `/home/exedev/validation/s1/C564/`.

- `[VERIFIED 2026-10-26 — C551 heavy attempt admission]` Native Guardian now
  owns the global heavy slot only during a handler attempt. Gate polling, load
  deferral, retry backoff, and dependency waits do not reserve it; heavy waiters
  are FIFO and deadline handling continues while queued. Go vet/test passed,
  guardian self-tests passed 3× fast and 1× minutes (including S15 full load and
  S29–S32), and the full pytest result matches its two known prep failures.
  Evidence: `/home/exedev/validation/s1/C551/`.

- `[VERIFIED 2026-10-26 — C548 target-date resolution]` Native Guardian keeps
  `trade_date` as the event day and resolves `target=prev_trade_day` (including
  legacy `data_date_offset=-1`) from the configured trading calendar. Missing,
  malformed, or out-of-coverage calendar data is `TARGET_DATE_UNRESOLVED` with
  exit code 30 and retry semantics; it never substitutes the prior calendar
  day. The 2026 BaoStock fixture resolves 2026-10-08→2026-09-30 and
  2026-09-28→2026-09-24.

- `[VERIFIED 2026-10-26 — C549 Baostock postmarket adapter]` The default
  `DailyKlineBaostockAdapter` implements both the callable `JobRunner` contract
  and the `.fetch(day, context)` provider-chain contract. Offline regressions
  verify postmarket `daily_kline` persistence, all phase-job adapters, and the
  `core_data_daily.py` injected-adapter path. The single live 2026-10-26 run
  reached the Baostock query but timed out after 30 minutes with a receive-data
  error; no live daily-kline result was produced, so live acquisition remains
  unverified.

- `[VERIFIED 2026-10-25 — C536/C537 calendar refresh]` Guardian's `calendar_refresh_0005`
  forces a Baostock + SZSE refresh; `calendar_refresh_0800` still refreshes only
  when needed. A live forced refresh on a temporary copy grew coverage from 323
  dates / 212 trading days to 328 / 215, added five future dates through
  2026-11-24, changed no prior `t` marks, and found zero source conflicts.
  Single-source failure, source conflict, and total-source failure preserve
  existing day marks and `last_ok_at`; total-source failure now persists
  `last_refresh_at` and `last_error` through the atomic matrix writer. Calendar
  status remains `CONFIRMED` when coverage is current and `last_ok_at` is at most
  seven days old, while exposing `last_error`; age or insufficient forward
  coverage yields `STALE`. C536 evidence: `/home/exedev/validation/s1/C536/`;
  C537 evidence: `/home/exedev/validation/s1/C537/`.

- `[VERIFIED 2026-10-25 — C534/C535 data access]` `data_pipeline.get()` selects immutable
  catalog versions by gate status, business status, and coverage, followed by the
  dataset's source preference when configured, availability time, then manifest
  path. `quote_slice` prefers `redis_q2`, then TD, then Wencai; `get(...,
  source=...)` can filter to one source. Canonical reads use registered adapters
  without network access. A PARTIAL quality label now warns when coverage meets the threshold;
  low or missing coverage still fails. Real catalog comparison covered 80
  `daily_kline` dates, found two metadata-driven selection changes, and matched
  legacy rows exactly for 2026-10-22 and 2026-10-23.

- `[VERIFIED 2026-10-25 — C535 quote slices]` Redis Q2 and TD auction captures
  commit independently as immutable `quote_slice` versions. Real read-only
  capture for 2026-10-23 09:25 returned 5,226 Redis rows in 2.582s and 5,224 TD
  rows in 1.135s, both `gate_status=OK`, coverage 1.0; the existing
  `~/core-data/catalog.json` SHA-256 did not change. V0 replay reproduced those
  counts for 09:20/09:24/09:25, but its Redis hashes are after-close terminal
  state, not checkpoint-time values. TD coverage is relative to rows returned
  by the same-date/tag query, not an independently verified universe.

- `[VERIFIED BY REAL FROZEN Q2FRAME REPEAT REPLAY 2026-10-12]` The hash-pinned
  2026-10-09 t1-v2 Q2Frame (`7474de28…483467`) replayed through Core in ordered
  and repeat passes: 1,190 frames / 1,146,352 updates, ending at 09:39:26.
  Both passes produced final state hash
  `61316993dfb529dc900debd25ea79dd52eebe7e917178b5e7e68809d21e5960a` and
  matching 0920/0924/0925 revision counts of 18/11/1. This proves repeat
  determinism for this captured Q2Frame, not Rabbit arrival or fresh
  TD/Redis/Rabbit equivalence. No distinct later 0925 content revision was
  observed, so late 0925 correction remains unproven. TASK-008 remains
  `PARTIAL_EVIDENCE`; normal-opening acceptance remains `UNPROVEN`. The Core
  suite passed 1008 tests. Evidence:
  `docs/evidence/task008-q2frame-core-repeat-20261012.md` and
  `docs/evidence/task008-q2frame-core-repeat-20261012.json`.

- `[VERIFIED BY REAL FROZEN Q2FRAME REPLAY 2026-10-11 — auction revisions]`
  The hash-pinned 2026-10-09 Q2Frame (SHA-256
  `6cfc969ce408ab859eab91a5a12f6fd5c37c565cd0be6ae2f646b1114d5e8934`)
  completed ordered/repeat through the 09:25:06 barrier: 603 frames, 195,421
  updates, and 5,224 observed symbols; all emitted determinism fields matched.
  Core recorded 18 0920 revisions and 11 0924 revisions. Available symbols
  grew 1,192→3,360 and 3,229→4,094 respectively; no availability regression
  occurred in this input. 0925 recorded one revision at 4,872 AVAILABLE / 352
  MISSING; the source ends at 09:25:02, so later 0925 corrections were not
  tested. Per-revision symbol transition lists and event-path attribution were
  added as diagnostics; the real run used only rolling Q2Frame, while the
  sidecar path is covered by a focused fixture. These source-layer labels do
  not establish producer-build, Rabbit arrival, historical `available_at`, or
  full-market completeness. Execution used only the frozen local file and an
  in-memory Core Engine; no production side effects. TASK-008 remains
  `PARTIAL_EVIDENCE`, NORMAL acceptance `UNPROVEN`. Audit:
  `/home/exedev/validation/task008-auction-revision-attribution-20261011T222144+0800/revision_attribution_audit.md`.

- `[VERIFIED BY REAL Q2FRAME CHECK 2026-10-11 — 0925 anchor without prior timeline anchors]`
  The frozen 2026-10-09 t1-v2 Q2Frame (603 frames, 195,421 updates) yielded
  5,224 Core standalone 0925 facts: 4,872 AVAILABLE and 352 MISSING/null.
  When only 0925 was observed by `AuctionTimeline`, every per-symbol content
  and evidence hash and the 0925 revision content hash matched the complete
  Core replay; 0920/0924 prior deltas were UNKNOWN, and PARTIAL analysis plus
  recovery plan continued. Removing only `a20/a24` from the captured
  in-memory Q2 state left every 0925 fact and revision hash unchanged as
  designed. The paths share Core calculation code and frozen input; hash
  equality confirms no dependency on the earlier anchors for this input, not
  independent value correctness or multi-day generalization. This is
  feature-scoped development evidence, not live 09:25:06 arrival parity. The
  same-day Q2Frame/live capture matched
  comparable `a25` values but has separate `mk`, `mx`, `mn`, and `ts` field
  differences; those fields need consumer-specific checks. Evidence:
  `/home/exedev/validation/task008-anchor-only-20261011/REPORT.md`.

- `[VERIFIED BY EXECUTION-SIDE CHECKS 2026-10-11 — 2026-09-23 opening-node offline composition parity]`
  Against the retained 2026-10-07 `Task008Q2FrameSessionEngineShadowV14`
  report and sealed t1-v2 Q2Frame, the current-worktree live-shadow composition
  matched all nine opening-fact fields and four compared field-quality
  statuses for 5,222 cohort symbols. An independent-process repeat matched the
  planned 312-symbol sample. Both paths share Core calculation code, so this
  is not independent formula verification. The projection is `PARTIAL` (12
  stale/partial); its last consumed `Q2FrameV1.logical_ts_ms` is 09:32:08
  versus the 09:32:10 evaluation anchor, a frame-label cutoff difference, not
  a failure gate. The Q2Frame SHA matches the 500-frame/1,209,672-update
  artifact used by the 2026-10-08 full-window replay; this node pass consumed
  its 343-frame/436,327-update prefix. The producer build is `UNKNOWN`. This
  does not rerun t1-v2 or prove producer/Redis/Rabbit/NORMAL equivalence,
  historical availability, or full-market completeness. CC reviewed the
  documentation but could not read the validation artifacts; JSON and hash
  verification were performed execution-side. See
  `docs/evidence/task008-live-node-parity-20260923-20261011.md` and
  `/home/exedev/validation/task008-live-node-parity-20260923-20261011T020642+0800/`.

- `[CORRECTION 2026-10-09 — repository ownership and release provenance]`
  `engine_core` is an independent Python kernel; selected behavior has only the
  bounded comparisons named by individual evidence records. Source references
  to an `engine_next` release do not prove byte identity with the deployed
  executable: the recorded deployed t1-v2 binary SHA-256 is
  `363685f830c62aa3a2a8321eb93f91c5c7babccbd74c5e67b1e5b4c2dad1ab56`, while
  the available release source rebuilt to `bb0ff933…`; the original producer
  build identity/toolchain was not preserved. Do not describe Core as a
  complete extraction/mirror or the available source as the exact deployed
  binary. Historical dated records below retain their original scope and
  evidence; this note corrects their interpretation, not their contents.
  The producing build for the captured 2026-09-23 Q2Frame, and its relationship
  to Runtime development commits including `98f65f4`, are UNKNOWN; do not equate
  that artifact with the current Runtime branch or a deployed binary.

- `[VERIFIED 2026-10-09 — Runtime repository ownership boundary]`
  `/home/exedev/repos/stock-situation-runtime` is a separate runtime-source
  repository, initially captured from the Linux runtime on 2026-08-22 and later
  updated by development commits. Its current HEAD does not prove the deployed
  source or binary. Runtime owns service integration, Rabbit consumption/ACK,
  and Redis/TDengine I/O; `engine_core` remains an independent computation and
  replay kernel. Core may adopt selected Runtime semantics only through
  versioned contracts, hash-pinned real-derived evidence, and parity tests; do
  not wholesale merge, copy, or import Runtime production modules. This is a
  migration-phase boundary, not a claim of live or Rabbit equivalence.

- `[VERIFIED 2026-10-08 — current-source complete 09:15–09:40 Core replay]`
  Current Core source replayed the hash-pinned 2026-09-23 producer artifact
  from the real TD→t1-v2 replay path: 500 three-second frames (422 non-empty,
  78 empty), 5,222 symbols, and 1,209,672 Q2 updates. Ordered and repeat passes
  were deterministic across every report check; both consumed all 500 frames,
  reached 09:39:59, and produced the same final state hash as the prior
  full-window report. Opening facts remain 5,210 READY / 12 PARTIAL; 09:25
  anchors remain 5,068 AVAILABLE / 154 MISSING. This verifies current Core
  consumption of captured t1-v2 output, not a fresh TD/Rabbit read or upstream
  t1-v2 rerun. A separate Phase L record reports 1,204,178 TD rows, while this
  Q2Frame artifact contains 1,209,672 updates. Its upstream build identity and
  linkage to that Phase L run were not preserved, so the 5,494 arithmetic
  difference is not established as a same-run discrepancy, dropped rows, or
  extra rows; it is not a stop gate. No 09:32/09:40
  producer snapshots were supplied, so NORMAL producer parity remains
  unproven. Runtime was about 26.5 minutes, not a gate. TASK-008 remains
  `PARTIAL_EVIDENCE`; evidence:
  `/home/exedev/validation/task008-current-source-full-window-20261008T181726+0800/core_full_window_report.json`
  (SHA-256 `accf5d294809dcfb1b246c914bcf80fe0b39656b843b4c494e1d06533347c65d`).

- `[VERIFIED 2026-10-08 — current-source real Q2Frame replay after robustness fixes]`
  The current Core worktree was rerun on the same hash-pinned 2026-09-30
  t1-v2 Q2Frame and same-date TD-derived pressure/field-delta contexts. The
  new report is byte-identical to the prior same-input report
  (`5330060220fb47998d78030725698289befe3ba36072911febf73c11831c7d0e`). Both
  passes processed 754 frames / 428,586 updates through 09:32:10; all 12
  determinism checks are true, final state hash is unchanged, and opening facts
  remain 5,213 READY / 7 PARTIAL. This confirms no replay regression for these
  captured inputs; it does not exercise the malformed recovery/universe cases
  or establish live Wencai/Redis/TD/Rabbit integration. TASK-008 remains
  `PARTIAL_EVIDENCE`; NORMAL acceptance remains `UNPROVEN`. Full rerun evidence:
  `/home/exedev/validation/task008-current-source-replay-20261008T173904+0800/core_q2frame_report.json`.

- `[VERIFIED 2026-10-08 — malformed expected auction universe member]` A
  malformed identifier in `expected_symbols` no longer discards valid observed
  anchor rows. The bad member is quarantined as `INVALID_EXPECTED_SYMBOL`;
  coverage remains unknown and the revision stays `PARTIAL` because the
  universe denominator is not trustworthy. Tests use a hash-pinned real
  2026-09-30 Q2Frame row plus an injected malformed universe member; this is
  fixture-backed contract verification, not a live-source rerun. Full suite:
  933 passed; compileall and diff-check pass. No live source or production
  effect. TASK-008 remains `PARTIAL_EVIDENCE`; NORMAL acceptance remains
  `UNPROVEN`. Details: `docs/work/handoffs/TASK-008-COHORT-SOFT-FAILURE-20261008.md`.

- `[VERIFIED 2026-10-08 — malformed recovery member quarantine]` A malformed
  member token in `filled_symbols` or `invalid_symbols` no longer aborts a
  recovery result that may contain valid siblings. Invalid declarations are
  omitted from canonical member sets and recorded with stable anomaly codes.
  If no usable fill survives, a diagnosed `APPLIED` response may reach the
  timeline, which records `recovery_state=ERROR`, preserves `PARTIAL` facts,
  and keeps recovery required; a clean empty `APPLIED` response is still
  rejected. Regression uses pinned real 2026-09-30 Q2Frame rows only as the
  primary baseline; recovery results are contract inputs, not captured
  Wencai output. Full suite: 931 passed; compileall and diff-check pass. No
  live Wencai/Redis/TD/Rabbit access, production service action, or write was
  performed. TASK-008 remains `PARTIAL_EVIDENCE`; NORMAL acceptance remains
  `UNPROVEN`.

- `[VERIFIED 2026-10-08 — sparse recovery cohort completion]` Recovery
  application now fills omitted previously observed symbols/fields from the
  exact saved primary cohort and records restoration anomalies. A row that
  conflicts with an observed fact is quarantined by symbol, preserving the
  old fact while valid sibling fills continue. A follow-up contract repair
  quarantines out-of-plan symbols/fields and unreported fills at member/field
  scope. Invalid plan identity, trade date, and base revision remain hard
  errors; an embedded symbol/key mismatch is quarantined at member scope,
  preserving its primary row when known and allowing valid siblings through.
  If no usable requested fill survives, the timeline records
  `recovery_state=ERROR` and leaves recovery required.
  An idempotent retry returns the timeline's latest revision if a newer
  observation already exists, while the original recovery revision remains in
  history.
  Tests use the hash-pinned real 2026-09-30 Q2Frame fixture for primary rows;
  recovery responses are contract inputs, not captured Wencai output. Current
  full suite: 927 passed; compileall and diff-check pass. No live source,
  production service, or write path was exercised. TASK-008 remains
  `PARTIAL_EVIDENCE`; NORMAL acceptance remains `UNPROVEN`.

- `[VERIFIED 2026-10-08 — recovery default-zero soft failure]`
  `normalize_q2` maps auction-anchor wire value `0` to `None/MISSING`. Recovery
  application now preserves that primary missing value if one returned member
  again carries `0`, and continues valid sibling fills; a zero-only new member
  with no primary row is omitted rather than blocking the cohort. Regression
  uses the hash-pinned real 2026-09-30 Q2Frame fixture for the primary missing
  anchor and covers first application plus idempotent retry. Focused
  recovery/timeline/opening tests: 103 passed; full suite: 920 passed;
  compileall and diff-check pass. The default-zero recovery response is a
  contract edge test, not a real Wencai response; no live source or production
  path was exercised.

- `[VERIFIED 2026-10-08 — plate field-delta sidecar integrated with Q2Frame]`
  Added a separate fact-only summary for amount, resting bid, resting ask, and
  book pressure by frozen plate mapping, plus an optional Q2Frame report
  sidecar. A sealed real 2026-09-29 source replay independently recomputed all
  selected-plate aggregates with zero mismatches; ordered/repeat field-summary
  hashes matched. For the selected 10-plate context, 1,321/1,321 context
  members had
  each field in the captured input. The sidecar left Engine final state, per-
  symbol facts, transition, price, and legacy pressure summaries unchanged.
  This remains selected-cohort evidence: full-market coverage, historical
  availability, producer attestation, Rabbit order, and NORMAL equivalence are
  unproven. Full tests: 854 passed; compileall and diff-check pass. No live
  Redis/TD/Rabbit/service access or production effects. TASK-008 remains
  `PARTIAL_EVIDENCE`; M3-1 remains blocked. Evidence:
  `docs/work/handoffs/TASK-008-PLATE-FIELD-DELTA-Q2FRAME-INTEGRATION-20261008.md`.

  Same-date follow-up used sealed 2026-09-30 TD rows and all 450 frozen plates:
  5,151 map/TD overlap, 813 mapping-only, 69 capture-only, and 5,146 symbols
  with both anchors. Independent raw-row field recomputation had zero
  mismatches; each field had 5,146 available values, five missing anchor
  values, and 813 members without a TD row. Plate statuses were 373 available,
  67 partial, and 10 unavailable; full-market coverage remains unproven. A
  second full Core replay with both pressure and field-delta sidecars matched
  the prior same-date Engine, opening, and pressure results. Same-date 09:32:10
  producer metadata records 5,213 accepted rows, matching Core's aggregate
  READY count, but payload rows are absent so this is not per-symbol parity.
  Core's seven PARTIAL facts are exactly the seven symbols older than its
  60-second freshness policy at that cutoff. The count agreement is consistent
  with excluding the stale tail but does not prove identical producer
  membership.
  No retained same-date 09:40 producer snapshot was found.

  A follow-up same-date anchor timing audit compared sealed TD rows with the
  same t1-v2 Q2Frame at whole-second precision. At 09:20, 925/936 positive TD
  prices matched the candidate at the TD row's whole second; at 09:24,
  3,163/3,229 matched. All positive TD prices appeared somewhere in their
  candidate windows, while the 09:20/09:24 candidates continued changing.
  At 09:25, all 5,030 positive TD prices matched and the 190 NULL rows stayed
  missing. The 09:25:06 timeline snapshot used source data through 09:25:02;
  by the first frame after the 09:25:30 soft deadline (09:26:00), unrelated
  Q2 state had changed but anchor content/revision remained unchanged.
  These are event-time observations, not Rabbit arrival or historical
  availability proof, and no seconds-level failure gate was added. Evidence:
  `docs/work/handoffs/TASK-008-ANCHOR-TIMING-REAL-DATA-20260930-20261008.md`.

- `[VERIFIED 2026-10-08 — auction timing policy input validation]`
  `AuctionTimingPolicyV1` now validates that each configured clock value is a
  real, zero-padded `HH:MM:SS` time before applying the existing monotonic
  ordering check. Regression cases first reproduced acceptance of invalid
  characters and out-of-range minute/hour values; the default 09:20/09:24/09:25
  policy behavior is unchanged. Full Core suite: 837 passed; compileall and
  diff-check pass. This validates policy syntax only and adds no market-data
  availability or completeness gate.

- `[VERIFIED 2026-10-08 — current-code full 09:29 opening replay]` The current
  Core working tree replayed the hash-pinned real t1-v2 Q2Frame through
  09:32:10, with same-date captured TD-derived amount, price, and pressure
  contexts. Two one-Engine passes matched: 734 frames / 418,759 updates were
  consumed through the opening cutoff; one post-cutoff frame was excluded.
  Opening facts were 5,211 READY / 12 PARTIAL over the observed 5,223-symbol
  cohort. The 09:20/09:24/09:25 anchor facts and ten PARTIAL plate-pressure
  outputs remain explicitly incomplete; full-market coverage is unproven.
  This run took about 33 minutes, recorded as a runtime observation rather
  than a failure gate. It used frozen files only, not live Redis/TD/Rabbit; it
  does not prove Rabbit order, historical availability, or NORMAL acceptance.
  TASK-008 remains partial. Details and hashes:
  `docs/work/handoffs/TASK-008-CURRENT-CODE-FULL-REPLAY-20261008.md`.

- `[VERIFIED 2026-10-08 — current-code opening price/pressure audit]` The
  current Core working tree was re-run twice on hash-pinned real 2026-09-29
  TD auction rows, plate mapping, and t1-v2 Q2Frame inputs. Core's
  `OpeningPlatePriceSummaryV3` produced identical reports; 657/657 selected
  opening samples had a valid limit state. Raw TD `chg_bp` was independently
  checked against Q2 previous close for 3,350 symbols with zero arithmetic
  mismatches (1,235 rows had no usable previous close). Core and the pinned
  engine-next pure helper matched all 5,223 observed per-symbol pressure
  formulas and all 10 plate pressure values/statuses, but 8 plate quality
  denominators differed: the frozen selected-plate map had 1,412 members and
  91 were absent from the captured TD cohort. The same-date Redis auction
  anchor/effective-TD universe is not in the evidence, so the production
  assembler gate and final report status were not replayed. Result is
  `VALUE_PARITY_WITH_DENOMINATOR_DIFFERENCE`, not strict or production parity.
  Legacy opening report is `replay_fixture_only` with unavailable observation
  time; its comparison is not live truth. Full evidence:
  `docs/work/handoffs/TASK-008-OPENING-PRICE-PRESSURE-CURRENT-CODE-20261008.md`.
  This is feature-scoped development evidence; TASK-008 remains partial and
  M3-1/TD health states are unchanged.

- `[VERIFIED 2026-10-08 — 09:26 passive Core/T1 checkpoint follow-up]` On
  the pinned real 2026-09-23 Q2Frame stream, the current Core runner passively
  compared reducer state after the 09:26 event second with the T1-v2
  `tick_batch_barrier` sidecar. All 5,222 symbols matched under the current
  `Q2Quote.to_mapping` comparison; no duplicates or value/quality mismatches.
  Core's 149 observer-time `stale` diagnostics were reported separately, not
  treated as producer-value differences. Ordered and repeated full-window
  runs remained deterministic across 500 frames / 1,209,672 updates. This
  supersedes only the 2026-10-07 statement that the 09:26 sidecar had not yet
  been compared; it does not prove Rabbit arrival or historical
  `available_at`. No same-date 09:32/09:40 producer barrier records were found
  in the retained barrier artifacts. TASK-008 remains
  `PARTIAL_EVIDENCE`, normal opening remains `UNPROVEN`, and M3-1 / TD health
  remain blocked/unproven. Evidence:
  `docs/work/handoffs/TASK-008-0926-CORE-PASSIVE-CHECKPOINT-20261008.md`.

- `[VERIFIED 2026-10-07 — real Core full-window Q2Frame continuation]` The
  current working-tree runner processed the pinned 2026-09-23 T1 Q2Frame
  artifact through all 500 frames / 1,209,672 updates in ordered and repeat
  runs, with one Engine per pass and identical final hashes. The 09:32:10
  opening business-fact and summary hashes match the prior 343-frame run;
  Engine snapshot/strategy-result hashes differ because the replay horizon is
  part of the snapshot envelope. Auction anchors remain partial (09:20
  1,319/5,222; 09:24 3,422/5,222; 09:25 5,068/5,222, with 154 recovery
  targets requested). In that 2026-10-07 run, the 09:26 producer sidecar was
  not applied; the passive comparison was completed later on 2026-10-08 as
  recorded above. 09:32/09:40 producer snapshots and the upstream per-frame
  acquisition manifest were not present. Full evidence:
  `docs/work/handoffs/TASK-008-CORE-FULL-WINDOW-CONTINUATION-20261007.md`.
  This does not close TASK-008 or prove NORMAL/Rabbit-order equivalence;
  `M3_1_NORMAL=BLOCKED` and `TD_WRITE_HEALTH=UNPROVEN` remain unchanged.

- `[VERIFIED 2026-09-28 afternoon trend — 14:28 +08:00]` At 14:27:59, t1
  progress had `batches=47075`, `source_in=36811996`, `source_reject=1592701`
  (~4.327% cumulative), `ack=47075`, `ack_fail=0`, `reject=806`, source time
  14:26:41, and `wall_lag_ms=78337`. Since 14:17:22, event time advanced
  10m20 over 10m37 wall time; source reject delta was 79,107 / 1,808,035
  inputs (~4.375%). At 14:28:02.843, read-only m2/Q2 source time was
  14:26:44.000 / 14:26:44.287 (`delay_ms=287`), last batch 1000/1000/0,
  sampled Q2 times 14:26:42/43, active set 5,226. This indicates data continues
  to flow with modestly rising host/event age over this short sample; it does
  not prove Rabbit residence time or classify drops. Keep observing; no timing
  gate. The exact-release diagnostic candidate now has a complete progress
  field-order regression, passed full self-test at 14:28, and remains isolated.
  Detailed evidence is in the TASK-008 handoff.

- `[VERIFIED 2026-09-28 post-lunch live flow — 14:17 +08:00]` Progress resumed
  after lunch without a service restart. From 14:14:25 to 14:17:22, t1
  advanced `batches` 44,245→44,859, `source_in` 34,501,853→35,003,961,
  `source_reject` 1,492,577→1,513,594, ACK 44,245→44,859 (`ack_fail=0`),
  and source time 14:13:41→14:16:21; `wall_lag_ms` was ~45–62s. Read-only
  `m2`/Q2 samples at 14:16:46 and 14:17:30 also advanced from source 14:15:49
  to 14:16:27, with Q2 sample timestamps advancing correspondingly; header-
  minus-source `delay_ms` was 500ms and 167ms. Thus the consumer and sampled
  Redis projection are progressing after lunch; this does not identify Rabbit
  queue residence, prove full-universe coverage, or classify rejected ticks.
  `td_sql=5809` remains expected under the deployed post-09:45 TD cutoff. The
  exact-release diagnostic candidate remains undeployed; do not infer reject
  causes or add a timing gate. At 14:18, the isolated candidate's new log
  fields were moved to the end of the progress line and a regression test
  confirmed the legacy field sequence; its exact-release full-dependency
  self-test passed again. No local parser was found, but external log
  consumers remain UNKNOWN. Detailed samples are in
  `docs/work/handoffs/TASK-008-POST-REBOOT-Q2-AUDIT-20260928.md`.

- `[VERIFIED 2026-09-28 live-session recheck — 11:59 +08:00]` Both services
  remained active (`t1-v2-live` PID 318, `engine-next` PID 203417; each
  `NRestarts=0`); root disk was 45% used / 21G free. No new t1 progress appeared
  after the 11:45:23 row, whose source timestamp was 11:30:02. Read-only Redis
  PING succeeded; `q2:active:20260928` remained 5,226, `m2:runtime:20260928`
  remained at source 11:30:02.000 / header 11:30:02.055 with 1000 accepted,
  zero rejected, and sampled Q2 timestamps 11:30:00 / 11:30:01. This is
  consistent with the lunch pause, not a fresh 11:59 market-data sample or a
  proof of full-universe coverage. The exact-release-source diagnostics
  candidate's full-dependency self-test passed again in isolation; deployed
  executable SHA-256 still matches the unmodified release. No deploy, restart,
  Redis/TD write, or Rabbit access occurred. Live reject causes remain
  `UNKNOWN`; keep TASK-008 partial and M3-1 / TD health gates unchanged. Details
  in `docs/work/handoffs/TASK-008-POST-REBOOT-Q2-AUDIT-20260928.md`.

- `[VERIFIED 2026-09-28 live timestamp cross-check — 11:52 +08:00]` At
  11:45:23, t1's last progress had `last_ts_ms=11:30:02`, cumulative
  `source_in=22560860`, `source_reject=927365` (4.1105%), `ack=29064`,
  `reject=43`, and `wall_lag_ms` about 15m21. At 11:52:40, t1 PID 318 and
  engine-next PID 203417 remained active with `NRestarts=0`. Read-only
  `m2:runtime:20260928` showed `source_ts=11:30:02.000`, AMQP header
  `wall_ts=11:30:02.055` (`delay_ms=55`); sampled Q2 timestamps were 11:30:00
  and 11:30:01, active-set cardinality 5,226. Their alignment with 11:30 is
  consistent with the Shanghai lunch break; no later progress in that window
  is not by itself a service failure. The final batch was processed/logged
  about 15m21 after its event timestamp, but the delay cannot be assigned
  specifically to Rabbit queue residence. t1 uses `DataRecord.tss` as tick
  event time and the outer message-header timestamp as `wall_ts`; local source
  search found no producer assignment site, so header/publisher semantics
  remain `UNKNOWN` and must not drive late-tick gates. Rejection ratios and
  single-batch counts vary; causes remain unknown. Exact-release-source
  instrumentation candidate and full self-test evidence are at
  `/home/exedev/validation/t1-v2-reject-diagnostics-release-copy.xPGtnm/`;
  it is not deployed or visible in live logs. No production state changed.
  Keep
  `TASK-008=PARTIAL_EVIDENCE`, `NORMAL_OPENING_ACCEPTANCE=UNPROVEN`,
  `M3_1_NORMAL=BLOCKED`, and `TD_WRITE_HEALTH=UNPROVEN`. Details:
  `docs/work/handoffs/TASK-008-POST-REBOOT-Q2-AUDIT-20260928.md`.

- `[VERIFIED 2026-09-28 live Redis/source alignment — 11:04 +08:00]` At
  11:04:38, t1 reported `source_in=16013873`, `source_reject=617820` (3.858%),
  `ticks=15396053`, `td_sql=5809`, `redis_committed=15193108`,
  `last_ts_ms=1790563761000` (=10:49:21), and `wall_lag_ms=917629` (~15m18).
  Read-only Redis at 11:04:47 returned PONG, 5,226 members in
  `q2:active:20260928`, and `q2:000001.ts=1790563767000` (=10:49:27), six
  seconds ahead of that progress sample. This supports continued Q2/source
  advancement but does not prove universe completeness, timestamp freshness,
  or exclusive writer. Active release source shows record rejection for
  nonpositive timestamp/bad six-digit symbol, disallowed market-symbol pair,
  or the SZ index-price heuristic; the metric does not split these reasons.
  If all records in a delivery reject, code rejects that delivery without
  requeue; partial conversion accepts are processed and the whole delivery is
  ACKed. `reject=42` does not identify the path. Raw rejected messages are not
  available in the inspected evidence. No runtime state was changed. See
  `docs/work/handoffs/TASK-008-POST-REBOOT-Q2-AUDIT-20260928.md`.

- `[VERIFIED 2026-09-28 live progress refresh — 10:53 +08:00]` At 10:53:23,
  t1-v2 reported `batches=18328`, `source_in=14090324`,
  `source_reject=537025` (~3.81%), `ack=18328`, `ack_fail=0`, `reject=42`,
  `ticks=13553299`, `td_sql=5809`, `redis_committed=13353836`,
  `last_reject=0`, `last_ts_ms=1790563121000` (=10:38:41), and
  `wall_lag_ms=882374` (~14m42). In the prior 15 minutes, 86 progress-line
  samples had `last_reject` values 0:38, 1:2, 18:20, 177:6, 178:11, 179:7,
  40:1, 67:1. These are sampled last-batch values, not the complete batch
  distribution; recurring counts suggest a stable rejection cohort but do
  not prove its cause. Host boot time remained 2026-09-27 09:06:54; t1 PID
  318 and engine-next PID 203417 were active with `NRestarts=0`, but process
  status does not prove uninterrupted health. Disk was 45% used with 21G free.
  No Redis keys or TD rows were reread in this refresh. Keep
  `TASK-008=PARTIAL_EVIDENCE`, opening acceptance unproven, M3-1 blocked, and
  `TD_WRITE_HEALTH=UNPROVEN`; do not add a timing gate or infer Rabbit latency.
  Details: `docs/work/handoffs/TASK-008-POST-REBOOT-Q2-AUDIT-20260928.md`.

- `[VERIFIED 2026-09-28 live progress refresh — 10:42 +08:00]` A new t1-v2
  progress line at 10:42:23 reported `batches=16025`,
  `source_in=12192358`, `source_reject=456000` (about 3.74%), `ack=16025`,
  `ack_fail=0`, `reject=42`, `ticks=11736358`, `td_sql=5809`,
  `redis_committed=11539986`, `last_reject=0`,
  `last_ts_ms=1790562491000` (= 10:28:11), and `wall_lag_ms=852004`
  (about 14m12). Read-only Redis returned `PING=true`,
  `q2:active:20260928=5226`, and `q2:000001.ts=1790562489000` (= 10:28:09),
  consistent within two seconds of the reported progress time. At 10:43:15
  both services were active with `NRestarts=0`; `/` was 45% used / 21G free.
  Between the 10:33:49 and 10:42:23 progress observations, reported source
  time advanced 8m while wall time advanced 8m34; measured age grew by about
  33 seconds and remains substantial. This refines the prior snapshot: the
  source-time age is not rapidly diverging at that interval, but its cause is
  still unknown and it is not direct Rabbit arrival latency. No hard lateness
  gate follows from this observation.

- `[VERIFIED 2026-09-28 live runtime/TD cutoff readback — 10:33 +08:00]`
  The exact active t1-v2 binary (PID 318, SHA-256
  `363685f830c62aa3a2a8321eb93f91c5c7babccbd74c5e67b1e5b4c2dad1ab56`)
  remained active with `NRestarts=0`; engine-next was active (PID 203417,
  `NRestarts=0`) and root disk was 44% used / 22G available. At 10:33:49 the
  t1 progress line had `batches=14233`, `source_in=10728372`,
  `source_reject=394997` (about 3.68%), `ack=14233`, `ack_fail=0`,
  `reject=42`, `ticks=10333375`, `td_sql=5809`,
  `redis_committed=10139710`, `last_reject=0`,
  `last_ts_ms=1790562011000` (= 10:20:11 +08:00), and
  `wall_lag_ms=818708`. Redis `q2:active:20260928` had 5,226 members and
  `q2:000001.ts=1790562018000` (= 10:20:18). This confirms continued
  processing and Redis progress, while the age of the latest reported source
  timestamp was about 13m39; it is not a Rabbit residence-time measurement.
  Host NTP was synchronized at the preceding check. The source-time origin and
  delay cause remain `UNKNOWN`.

  The apparent `td_sql` plateau is explained by the active release's explicit
  TD cutoff, not by a demonstrated TD failure: `td_past_store_cutoff()` gates
  on batch logical/tick time converted to local `HHMM` and suppresses TD
  statements when it is later than `0945`. Read-only real TD checks found
  97,621 rows in `[09:45:00,09:46:00)`, last row 09:45:59, and zero rows in
  `[09:46:00,09:47:00)`, consistent with that release contract; Redis commits
  continued. This does not make the M3-1 health gate pass: `CLEANUP_BASELINE`
  and its required controlled-window proof remain absent. `source_reject` is
  an aggregate record-conversion filter count with no reason breakdown;
  partial successful Rabbit batches are ACKed, so the disposition is material
  but its causes are unknown. The active local engine-next unit is Python, and
  the local Node receiver file is not its service entry point. No active
  producer assigning `DataRecord.tss` was found; `DataBatch.sent_at` is
  present in the schema but not consumed by the active t1 decoder. Producer
  timestamp origin, Rabbit arrival time, and reject-reason distribution remain
  `UNKNOWN`. Do not infer queue lag, discard late ticks, change ACK, or add a
  strict time gate from these observations. Full evidence:
  `docs/work/handoffs/TASK-008-POST-REBOOT-Q2-AUDIT-20260928.md`.

- `[VERIFIED 2026-09-28 active-release vs date-guard candidate differential]`
  Using actual `market_data1.stock_tick_v2` 3-second slices, the exact active
  release (SHA-256 `363685f830c62aa3a2a8321eb93f91c5c7babccbd74c5e67b1e5b4c2dad1ab56`)
  overwrote 3,884 shared 2026-09-24 Q2 hashes with 2026-09-23 values in
  isolated DB15, as recorded in the preceding evidence. Development candidate
  `b2aa169` (binary SHA-256
  `7f7523d3d60ff8dd1bfb7244149634bd1f8bdb71dc88ca8a4bd67057cdf9555e`) on
  the same narrow source slices skipped 3,884 older-date writes and committed
  458 symbols lacking a hash in that narrow baseline; after a separate full
  09-24 day replay, the same 4,342 older-date slice was fully skipped. In a
  same-day reversed-slice tests on both candidate and active release, zero
  date-guard skips occurred and 4,455/5,064 common Q2 timestamps moved
  backward. This demonstrates the guard is cross-date only, not same-day
  event-time monotonicity, and reproduces the same-day behavior in the exact
  active release. The post-reboot record's source date and inspected Q2 active-set date are both
  2026-09-24, so this cross-date guard is not proven to address that
  same-day observation. Raw Rabbit batch identity/arrival order and per-key
  pre-write Q2 values are missing; production causality remains `UNPROVEN`.
  Candidate was not deployed. DB15 namespaces remain; DB0 matches=0,
  `td_sql=0`, `ack=0`; services remained active without restart. Do not add a
  same-day hard rejection gate based on reverse TD order. Evidence:
  `/home/exedev/validation/task008-q2-date-guard-differential-20260928T0815+0800/`.

- `[VERIFIED 2026-09-28 exact active-release functional replay mechanism]`
  The exact `t1-v2-live` release executable (SHA-256
  `363685f830c62aa3a2a8321eb93f91c5c7babccbd74c5e67b1e5b4c2dad1ab56`)
  replayed real `market_data1.stock_tick_v2` three-second slices into an
  isolated Redis DB15 namespace: 2026-09-24 `[09:30:00,09:30:03)` first, then
  the older 2026-09-23 equivalent. Starting from 4,580 Q2 hashes all dated
  2026-09-24, the 4,342-tick older slice committed 4,342 Q2 states. Of 3,884
  symbols in both active sets, all 3,884 now had 2026-09-23 Q2 `ts`, and none
  retained the newer-date `ts`; `000001` likewise changed from 09-24 to
  09-23. This functionally reproduces a cross-date overwrite in the exact
  release's replay writer using real TD rows. Redis writes were DB15-only
  under unique prefixes; DB0 prefix matches=0; `td_sql=0`, `ack=0`; the service
  stayed active with PID 318 and `NRestarts=0`. Test keys remain in DB15.
  This is not a Rabbit/live-arrival test and does not prove the specific
  post-reboot batch caused a production overwrite: raw Rabbit identity/order
  and a pre-write production snapshot remain unavailable. Do not add a
  same-day event-time rejection gate from this evidence; late auction ticks
  can be legitimate. `TASK-008=PARTIAL_EVIDENCE`, M3-1 remains `BLOCKED`, and
  `TD_WRITE_HEALTH=UNPROVEN`. Evidence:
  `/home/exedev/validation/task008-live-q2-crossday-replay-20260928T0757+0800/`.

- `[VERIFIED BY RELEASE PROVENANCE 2026-09-28 active t1-v2 binary audit]`
  `t1-v2-live` PID 318 resolves to release `20260923_tdstop0945b`; SHA-256 of
  `/proc/318/exe`, its release artifact, and the `current` target all match
  `363685f830c62aa3a2a8321eb93f91c5c7babccbd74c5e67b1e5b4c2dad1ab56`.
  The release's `redis_v2_writer.cpp` hash matches its source manifest, and
  that source uses ordinary Q2 `HSET` without the development branch's
  `Q2DateAwareHSet` cross-date guard. Thus the guard tested on development
  commit `b2aa169` is not in the active release. This establishes the
  release-code mechanism, not that the post-reboot batch actually overwrote a
  newer pre-write Q2 value; Rabbit batch identity/order and a pre-write
  snapshot remain unavailable. The t1-v2 log file and journal had no entry
  newer than the single `2026-09-27 20:15:30` progress line at audit time;
  lack of logging does not prove an idle queue or no unlogged activity. No
  production state was changed. TASK-008 remains `PARTIAL_EVIDENCE`. Evidence:
  `/home/exedev/validation/task008-live-q2-date-guard-audit-20260928T074236+0800/`.

- `[VERIFIED 2026-09-28 post-reboot Redis persistence and timestamp semantics]`
  A read-only check at 08:32:18 +08:00 still found 800 members in
  `q2:active:20260924`, zero in the inspected 09-27/09-28 sets, and
  `q2:600000` at `ts=2026-09-24 15:29:06` with `a20/a24/a25=0`; TTL was
  42,193 seconds. Given the configured 86,400-second TTL, this is consistent
  with a 20:15:30 refresh, but cannot establish the key's pre-write value.
  Exact release source maps `DataRecord.tss` to tick `ts_ms` and batch logical
  time to the max accepted tick timestamp; `DataBatch.sent_at` is not read,
  while the inner JSON header timestamp in the length-prefixed wire body is
  stored as `wall_ts_ms`; AMQP `BasicProperties.timestamp` is not read.
  Logged `wall_lag_ms` is host wall-clock minus logical tick time, not Rabbit
  delivery latency. The archived disabled HTTP gateway copies request bodies
  unchanged and sets only the separate AMQP property to `int(time.time())`
  (seconds); this is not proof of the current publisher's inner timestamp or
  tick-time semantics. Producer-side timestamp origin remains `UNKNOWN`; no
  producer assignment/publish path was found in checked source (including
  `/home/exedev/t1v2work`) or local branches (`git log --all
  -S'amqp_basic_publish'` had no matches; historical `set_tss` hits were
  test/generated code), and no raw envelope was available.
  At 08:54, PID 318 had an established non-loopback TCP connection to port
  5672; local Docker contained Redis/TDengine only and systemd had no Rabbit
  publisher unit. The Rabbit broker is outside the inspected local service
  set; the publisher host/source remains unidentified. An earlier log check
  had not located progress newer than 20:15:30; a later journal read found the
  08:41:04 line recorded below, so the earlier absence was a limited
  observation, not evidence that the consumer was idle.
  Details: `docs/work/handoffs/TASK-008-POST-REBOOT-Q2-AUDIT-20260928.md`.

- `[VERIFIED 2026-09-28 post-reboot runtime/logging recheck]` At 09:09 +08:00,
  the host boot time was 2026-09-27 09:06:54; `t1-v2-live` PID 318 started
  three seconds later and remained active with `NRestarts=0`. `engine-next`
  was active as PID 203417, but its journal records a successful stop/start
  at 2026-09-28 00:30:01; the available unit log does not show why or who
  initiated it. Thus `NRestarts=0` is not proof that it had no intentional
  service restart. Root filesystem use was 45%, with 21G available.
  The latest `t1_v2 progress` remained 08:41:04: counters such as `batches`,
  `source_in`, `ticks`, and `td_sql` are cumulative process counters, while
  `last_*` and `last_ts_ms` describe the latest processed batch. The same PID's
  counter rose from `batches=1` at 20:15:30 to `batches=108` at 08:41:04, so
  107 additional batches were processed despite the wall-clock log gap. The
  deployed logger emits based on source logical-timestamp advancement, not a
  wall-clock timer. `td_sql=4` is a nonzero cumulative service counter, not a
  count attributable to that final batch. It records four TD statements in
  the runtime path since process start, but no TD readback was performed, so
  persisted row state/health remains unverified. At 09:03 Redis had
  `q2:active:20260928=5226`; only 24 members were sampled, so the observed
  zero `amt`/`vol` values do not establish cause or whole-market completeness.
  `TASK-008=PARTIAL_EVIDENCE`, `NORMAL_OPENING_ACCEPTANCE=UNPROVEN`,
  `M3_1_NORMAL=BLOCKED`, and `TD_WRITE_HEALTH=UNPROVEN` remain unchanged.
  Evidence and limits: `docs/work/handoffs/TASK-008-POST-REBOOT-Q2-AUDIT-20260928.md`.

- `[VERIFIED 2026-09-28 latest t1-v2 progress — 09:18:20 +08:00]` A fresh
  journal read found consecutive progress records from 09:17:40 through
  09:18:20 on the same PID 318. Between the 08:41:04 record (`batches=108`,
  `td_sql=4`) and 09:18:20 (`batches=538`, `source_in=224997`,
  `source_reject=5578`, `ack=538`, `ack_fail=0`, `ticks=219419`,
  `redis_cmds=134668`, `td_sql=434`, `redis_committed=66476`), process
  counters advanced substantially. Latest batch fields were
  `last_in=162`, `last_reject=0`, `last_ticks=162`; `last_ts_ms=1790558300000`
  converts to 09:18:20 +08:00 and `wall_lag_ms=888`. This is evidence that the
  service was processing batches with near-wall-clock source timestamps at
  that check, not proof of Rabbit arrival latency or producer timestamp origin.
  `td_sql` remains a cumulative statement counter; no TD readback was made, so
  persisted-data health remains unverified. At that check both services were
  active, t1-v2 PID 318 had `NRestarts=0`, engine-next PID 203417 had
  `NRestarts=0`, and `/` was 45% used with 21G free. This does not erase the
  separately observed engine-next stop/start at 00:30:01 or establish its
  cause. No production service or data was changed by this read-only check.
  `TASK-008=PARTIAL_EVIDENCE`, `NORMAL_OPENING_ACCEPTANCE=UNPROVEN`,
  `M3_1_NORMAL=BLOCKED`, and `TD_WRITE_HEALTH=UNPROVEN` remain unchanged.
  Details: `docs/work/handoffs/TASK-008-POST-REBOOT-Q2-AUDIT-20260928.md`.

- `[VERIFIED 2026-09-28 latest live progress — 09:23:00 +08:00]` A final
  read-only journal check found progress every 10 seconds through 09:23:00 on
  PID 318. The latest cumulative counters were `batches=1104`,
  `source_in=386713`, `source_reject=5612`, `ack=1104`, `ack_fail=0`,
  `reject=9`, `ticks=381101`, `redis_cmds=393140`, `td_sql=1002`,
  `redis_committed=194527`; latest batch was `last_in=196`, `last_reject=0`,
  `last_ticks=196`, `last_ts_ms=1790558580000` (= 09:23:00 +08:00),
  `wall_lag_ms=318`. `source_reject=5612` out of `source_in=386713` (about
  1.45%) counts records rejected by `SourceTickBatchBuilder` when
  `RawTickConverter` returns false; the counter has no reason breakdown. The
  inspected converter rejects nonpositive `tss`, non-six-digit symbols,
  non-equity market/symbol pairs, or its SZ index-price heuristic. This is not
  the same as `reject=9`, which counts successful Rabbit `basic.reject` calls;
  `ack_fail=0`, and the latest batch had `last_reject=0`. The cumulative
  rejected-record causes remain unknown; do not call them harmless or corrupt
  without classification. `td_sql` is cumulative, not an independent TD SELECT
  or proof of persisted rows. The counter advanced from 434 at 09:18:20 to 1002
  at 09:23:00, while current-source timestamps and other counters advanced.
  A journal filter from midnight found no `No enough disk space`,
  `stage=commit.tdengine`, or `t1_v2 fatal` matches; this is log evidence,
  not a TD data readback. At 09:23:26 both services remained active with
  `NRestarts=0`, `/` remained 45% used with 21G free. These observations
  improve operational confidence but do not provide the missing human-confirmed
  cleanup baseline or establish `TD_WRITE_HEALTH=PROVEN`; do not promote
  `M3_1_NORMAL`. Details: `docs/work/handoffs/TASK-008-POST-REBOOT-Q2-AUDIT-20260928.md`.

- `[VERIFIED 2026-09-28 full-day cross-day Q2 date-guard check]` With t1-v2
  development commit `b2aa169` and actual `market_data1.stock_tick_v2`, a
  full 2026-09-24 `[09:15,09:40)` replay of 500 sequential three-second
  slices established 5,222 Q2 hashes in an isolated Redis DB15 namespace.
  Applying the real 2026-09-23 `[09:30:00,09:30:03)` slice then skipped all
  4,342 Q2 writes; all 5,222 hash contents and the current-date active set
  were unchanged. This reconciles the earlier 458 writes after a one-frame
  baseline: those symbols were absent from that narrow frame. This verifies
  one cross-day date-guard case in the development build only; it does not
  establish production Rabbit order, live-binary behavior, or causal
  production overwrite. `td_sql=0`, `ack=0`, baseline `clocks=0`, DB0 had no
  matching namespace keys, and services remained active with `NRestarts=0`.
  TASK-008 remains `PARTIAL_EVIDENCE`, M3-1 remains `BLOCKED`, and TD write
  health remains `UNPROVEN`. Evidence:
  `/home/exedev/validation/task008-crossday-full-baseline-20260928T070100+0800/`.

- `[VERIFIED 2026-09-28 same-day Q2 chronological control]` With the exact
  current t1-v2 development binary and real `market_data1.stock_tick_v2`,
  isolated DB15 replay of `[09:30:00,09:30:03)` then
  `[09:30:03,09:30:06)` produced 4,580 then 5,189 Q2 symbols. Among 4,580
  shared symbols, 4,455 timestamps advanced, 125 were unchanged, and zero
  regressed. This pairs with a separate deliberately reversed-order test that
  reproduced same-day Q2 timestamp regression, establishing order sensitivity
  in the isolated t1-v2 mechanism. The tests do not reveal actual Rabbit
  arrival order or prove production overwrite; no strict older-event-time
  rejection follows, since late auction ticks may be valid. Redis writes were
  isolated to DB15 TTL namespaces; `td_sql=0`, `ack=0`, DB0 prefix hits=0, and
  both services remained active with no restarts. TASK-008 remains
  `PARTIAL_EVIDENCE`, M3-1 remains `BLOCKED`, and TD write health remains
  `UNPROVEN`. Evidence:
  `/home/exedev/validation/task008-same-day-order-control-20260928T064800+0800/`.

- `[OBSERVED 2026-09-27/28 post-reboot Q2 audit]` After host boot at
  09:06:54 on 09-27, `t1-v2-live` processed one recovered batch at 20:15:30:
  1,000 source records, 200 rejects, 800 ticks, one ACK, 800 Q2 commits,
  `td_sql=0`, source time 09-24 15:29:39 CST. A read-only Redis check found
  `q2:active:20260924` with 800 members and refreshed Q2 hashes spanning
  15:00–15:29:39. The exact running release starts with an empty quote store,
  applies base fields even for non-increasing event times, and HSETs Q2 without
  comparing Redis's stored `ts`; this proves a stale-overwrite mechanism but
  not that newer values existed before this write. No pre-write snapshot or
  raw Rabbit envelope/batch identity is available. Its local release patch
  skips TD writes after 09:45, consistent with `td_sql=0`; Redis/ACK remain
  active. Audit actions were read-only; the service's normal Redis write and
  ACK were observed, not initiated by the audit. `TASK-008` remains
  `PARTIAL_EVIDENCE`, M3-1 remains `BLOCKED`, and `TD_WRITE_HEALTH` remains
  `UNPROVEN`; no strict gate or repair was introduced. Details:
  `docs/work/handoffs/TASK-008-POST-REBOOT-Q2-AUDIT-20260928.md`.

- `[OBSERVED 2026-09-27 post-reboot TASK-008 09:25 cohort comparison]` A
  read-only TD comparison matched all 5,221 real `auction_snapshot_v2` 0925
  symbol tuples `(match_amt_yuan, rest_bid_amt_yuan, rest_ask_amt_yuan)` to
  one or more of real-TD-derived t1-v2 Q2Frame replay states seq 200–202:
  813 matched seq 200 (09:24:59), 4,537 seq 201 (09:25:02), and 3,588 seq
  202 (09:25:04). Per-symbol matches span multiple frame states, consistent
  with a mixed point-in-time cohort; this does not prove Rabbit delivery
  membership, arrival order, or historical availability, and equality of
  three fields is not a unique event identity. The comparator was rerun after
  the server reboot with the same counts and input hash. At that check both
  services were active, both repositories were clean, and root disk use was
  48%; those observations do not prove TD write health. TASK-008 remains
  `PARTIAL_EVIDENCE`, M3-1 remains blocked, and `TD_WRITE_HEALTH` remains
  unproven. Evidence:
  `/home/exedev/validation/task008-0925-snapshot-cohort-audit-20260927/`.

- [VERIFIED 2026-09-25 Rabbit outer-header parsing hardening] ECC
  production-audit and contract-first review found the t1-v2 metadata
  sidecar's prior substring extractor could mistake a nested timestamp or a
  quoted batch_id mention for a top-level header member. A regression test
  failed before the fix (RED). t1-v2 local commit
  8a27370b6750aa9f4173b004fd5cf60f9688f5b6 now parses the JSON object
  structurally, decodes JSON strings, rejects duplicate top-level keys, uses
  checked integer conversion, and reports wrong-typed/out-of-range optional
  fields as Invalid. Full-dependency build and self-test pass at
  /tmp/t1v2-rabbit-header-decoys-overflow-green; diff-check passes. This is
  fixture-level parser verification, not validation against a production
  Rabbit payload. The inspected offline contract inventory directory contains
  only inventory/checksum artifacts; the 2026-09-15 ground-truth capture has
  Redis Q2 snapshots and mapping/security artifacts, but no raw Rabbit
  envelope. Rabbit delivery membership/order remains UNKNOWN. No live Rabbit,
  Redis, TD, or production service action occurred; the commit is local only.
  A subsequent audit found 32-bit overflow in the 4-byte-prefix plus
  `header_len` bounds check. t1-v2 local commit
  `16beee67cf778cebaa20fb442ca178d01b301979` now validates by subtraction
  before pointer arithmetic and rejects the `0xFFFFFFFC` length case. The
  full-dependency self-test and an ASan/UBSan full-dependency self-test both
  pass; the build retains only existing hiredis/TAOS address-of-array
  warnings. This remains fixture-level evidence, not real Rabbit payload
  validation; no external data source or production service was accessed.
  See docs/work/handoffs/TD_RABBIT_RUNTIME_RELEASE_AUDIT_20260925.md.

- `[VERIFIED 2026-09-25 t1-v2 Rabbit metadata sidecar]` On the local
  `stock-situation-runtime` development branch
  `codex/task-q2-pure-function`, commit
  `9a52e8af5f8c8adcc79151abf8dcd35c474c35ff` retains Rabbit outer-envelope
  metadata and parsed inner `DataBatch` metadata on `TickBatch` as an
  audit-only sidecar. The outer JSON parser distinguishes absent keys from
  explicit empty/zero values; proto3 default-valued inner `batch_id`/`sent_at`
  remain `Proto3DefaultAmbiguous`. Process-local `seq_no` is not presented as
  producer sequence or arrival evidence. Full-dependency build and
  serialization-path self-test pass (`/tmp/t1v2-rabbit-batch-metadata-final4`);
  `git diff --check` passes. No schema, consumer, ACK, live service, or
  calculation behavior changed; no live Rabbit/Redis/TD access or write was
  performed. This closes development-side metadata propagation only. Actual
  Rabbit delivery membership/order, outer-vs-inner ID meaning, `sent_at`
  semantics/units, per-tick arrival/availability, and `p` semantics remain
  UNKNOWN. The commit is local only, not pushed/merged/deployed. Phase P and
  TASK-008 remain partial; M3-1 remains blocked and TD write health unproven.
  See `docs/work/handoffs/TD_RABBIT_RUNTIME_RELEASE_AUDIT_20260925.md`.

- `[OBSERVED 2026-09-25 Phase P auction-close empty-slice fix]` Real TD for
  2026-09-23 had zero rows in `[09:25:57,09:26:00)` and five rows at exactly
  `09:26:00.000` in the next 3-second slice. The old empty-frame logical time
  equaled the excluded right edge, so it emitted `latest` before those rows;
  the one-second throttle then suppressed the corrected summary. t1-v2 commit
  `9472f4c` moves empty frames inside their half-open interval, adds the
  09:26:00 auction-close barrier, and forces the final latest summary. A real
  bounded `[09:15:00,09:26:03)` replay now yields `latest.total_auction_amount`
  equal to the Q2 `am` sum (`13,621,401,036`); 5,222 Q2 hashes and the frozen
  0920/0924/0925 projections are unchanged. Redis writes were isolated to
  unique DB15 prefixes; TD writes and Rabbit ACKs were zero. This closes only
  the observed auction-close replay defect. Phase P remains `PARTIAL`,
  TASK-008 remains partial, and M3-1 remains blocked. Evidence:
  `docs/work/handoffs/TD_RABBIT_PHASE_P_AUCTION_CLOSE_EMPTY_SLICE_20260925.md`
  and `/home/exedev/validation/t1v2-latest-boundary-repro-20260925/`.

- `[OBSERVED 2026-09-25 replay development source parity]` t1-v2 commit
  `ca5ece0` aligns auction calculation, limit-state reference price, and
  anchor-specific A2/legacy projection semantics with the deployed release.
  A full-dependency validation binary replayed real TD
  `2026-09-23 [09:15:00,09:25:09)` one 3-second SELECT at a time into isolated
  Redis DB15. All 5,222 Q2 hashes and active symbols matched both DB5 baseline
  and the release-source control; A2/legacy 0920/0924/0925, latest, and the
  0925 anchor also matched exactly. The run processed 212,022 rows with
  `td_sql=0`, `ack=0`, and no DB0 prefix keys. This is bounded pre-open
  semantic parity, not binary identity, Rabbit arrival/delivery proof,
  historical `available_at`, continuous-session validation, or NORMAL
  acceptance. Phase P remains partial; M3-1 remains blocked and TD health
  unproven. Evidence: `docs/work/handoffs/TD_T1V2_AUCTION_SEMANTIC_PARITY_20260925.md`.

- `[OBSERVED 2026-09-25 controlled source-alignment replay]` A validation-only
  hybrid build used the deployed release calculation files plus the current
  3-second TD reader/barrier on real 2026-09-23 `[09:15:00,09:25:09)` input,
  writing only to an isolated Redis DB15 prefix. Its 5,222 Q2 hashes and Q2
  active set matched DB5/`task009k:` exactly (aggregate SHA-256
  `308a928e...5b9ff04f`). Auction parity is mixed: the 0925 A2 and legacy
  projection hashes match, while 0920/0924 each contain one fewer snapshot
  member (4872 vs 4873; 5099 vs 5100) and their ranked/summary fields differ.
  The 0925 anchor matches; `latest` run timestamps differ as expected. This
  supports release-calculation source alignment for Q2, but does not close
  barrier-time auction parity. TD writes, Rabbit consume/ACK, and service
  changes were absent; both services remained active with zero restarts.
  Phase P remains `PARTIAL`. Evidence:
  `docs/work/handoffs/TD_T1V2_SOURCE_ALIGNED_HYBRID_REPLAY_20260925.md`.

- `[OBSERVED 2026-09-25 source-alignment audit]` t1-v2 development HEAD
  `e91a20a` is not calculation-source equivalent to deployed release
  `20260923_tdstop0945b`. Verified differences include auction matching/rest
  amount formulas, pre-09:25 limit-state reference price, and Engine logical
  clock/session handling. Release metadata declares base commit `9fd4a42`, but
  that object is absent from the local t1-v2 Git repo, which has no remote
  configured. The controlled hybrid run above demonstrates exact Q2 output
  against the release baseline when release calculation files are used; it
  does not explain the remaining 0920/0924 auction membership/ranking delta.
  See `docs/work/handoffs/TD_T1V2_SOURCE_ALIGNMENT_AUDIT_20260925.md` and
  `docs/work/handoffs/TD_T1V2_SOURCE_ALIGNED_HYBRID_REPLAY_20260925.md`.

- `[OBSERVED 2026-09-24 Phase P]` A real same-day `09:15:00–09:40:00` replay
  through exact t1-v2 with isolated Redis DB10/`task009p:` processed
  `1,194,572` TD rows (`td_sql=0`, `ack=0`) and produced 5222 Q2 symbols.
  The semantic Q2 hash and 0920/0924/0925 stable auction projections matched
  Phase O exactly; Core ordered/shuffled replay was deterministic. The exact
  release still emits 1224 `tss` timestamp-group batches even when
  `REPLAY_BATCH_SIZE=1000000`, so this is Q2 repeatability evidence, not proof
  that one 3-second read slice has Rabbit-equivalent delivery shape. Evidence:
  `docs/work/handoffs/TD_RABBIT_PHASE_P_AUDIT_20260924.md` and
  `/home/exedev/validation/td-rabbit-phase-p-single-slice-20260924T232137629+0800/`.

- `[OBSERVED 2026-09-25 Phase P barrier experiment]` A validation-only binary
  replayed real 2026-09-24 TD `[09:15:00,09:25:09)` one SELECT per 3-second
  slice, with processing boundaries only at the business barriers. Isolated
  Redis DB13/`task009pbarrier:` received 210730 ticks in 204 batches plus one
  Clock (`td_sql=0`, `ack=0`, DB0 prefix hits `0`). Q2 normalized SHA and
  0920/0924/0925/latest/0925-anchor semantics matched Phase M exactly. Core
  readback was deterministic, coverage `1.0`, with 549 stale quotes and
  `FACT_ONLY`; this is a real barrier-aware validation, not proof of Rabbit
  delivery/arrival or historical `available_at`. Evidence:
  `docs/work/handoffs/TD_RABBIT_PHASE_P_BARRIER_EXPERIMENT_20260925.md`.

- `[OBSERVED 2026-09-25 Phase P second real-date barrier experiment]` The same
  validation-only binary replayed real 2026-09-23 TD `[09:15:00,09:25:09)` with
  one SELECT per 3-second slice into isolated Redis DB14/`task009pbarrier23:`.
  It covered 203 slices/212022 rows (one empty slice), 24 slices with multiple
  event times for a symbol, and produced 204 batches plus one Clock with
  `td_sql=0` and `ack=0`. Q2, legacy auction, anchor and A2 semantic content
  matched the exact DB5/`task009k:` baseline; Core readback was deterministic,
  coverage `1.0`, missing `0`, stale `154`, `FACT_ONLY`. This validates the
  barrier hypothesis on a second real date, but not Rabbit delivery/arrival or
  historical `available_at`. Evidence:
  `docs/work/handoffs/TD_RABBIT_PHASE_P_BARRIER23_EXPERIMENT_20260925.md`.

- [OBSERVED] 2026-09-24 Phase O completed a real same-day full-window replay
  (`09:15:00–09:40:00`) from TD through the exact current t1-v2 release into
  isolated Redis DB9/`task009o:` and then Core readback. Independent TD count
  and t1-v2 `source_in/ticks` were both 1,194,572; the run produced 1,224
  batches, 78 clocks, 2,408,279 Redis commands, `td_sql=0`, and `ack=0`.
  Core read 5,222 Q2 hashes with coverage 1.0 and deterministic
  ordered/shuffled plus sampled Engine hashes. 116 quotes were stale under the
  explicit 10-second policy, so this is `PHASE_O_PARTIAL`/`REPLAY_PARTIAL`, not
  NORMAL acceptance. Stable 0920/0924/0925 legacy auction projections matched
  prior isolated runs; production DB0 had zero `task009o:*` keys. Rabbit
  arrival/delivery membership, historical `available_at`, and live 09:25:06
  visibility remain UNKNOWN. Evidence:
  `docs/work/handoffs/TD_RABBIT_PHASE_O_AUDIT_20260924.md`.

- [VERIFIED] 2026-09-19 commit `3889df4` adds a thin read-only Redis auction
  projection path to the bounded continuous-session shadow. It accepts the
  already-read `0920/0924/0925` Redis projections, rejects duplicate or missing
  anchor tags, preserves a missing `0924` as `MISSING`, and feeds the existing
  single `DeterministicEngine` without rereading or repairing Redis. Local and
  Cobra-ion Python 3.12.3 isolated suites both pass `576`; compileall passes;
  changed-file SHA-256 values match. This does not prove full-market coverage,
  normal-origin timing, Rabbit batch membership, or Core replacement.
- [OBSERVED] 2026-09-19 00:07 CST the exact `3889df4` archive ran a real
  read-only Redis continuous shadow for trade date `2026-09-18`, symbol
  `000338`: Redis auction projection tags `0920/0924/0925` were all `READY`,
  Q2 was `5224/5224` with coverage `1.0` but `STALE`, the single Engine
  processed 8 signals and produced 4 `FACT_ONLY` results, and no pending
  evaluation remained. Opening stayed `PARTIAL`; no Redis/TD write, Rabbit
  action, notification, or effect occurred. Artifact SHA-256 is
  `d317dbe60ce5a0019c8007bc8211775eb4c5cf9f5bf7e60cf65b45c35776bedc`.
- [VERIFIED] 2026-09-18 commit `d5b4bcf` extracts the legacy snapshot-to-theme
  weight transform into the pure `resolve_legacy_theme_weights` wheel. It
  preserves the verified `plate`/`real_plate_names` ordering, generic-theme
  swap, `1.0`/`0.6` weights and `0.18` generic discount, and is covered by
  local legacy differential cases. Commit `17b4e7b` records the bounded
  parity evidence. Local and cobra-ion Python 3.12.3 isolated suites both
  pass `550`; compileall passes. This does not make Redis theme mapping
  authoritative, does not fetch providers, and does not migrate theme
  strategy labels or reports.
- [OBSERVED] 2026-09-18 the exact Core theme-weight wheel was run against
  bounded real Cobra-ion Redis reads for `000001`, `000002`, `000338`, and
  `600519`. Existing `market:stock_plate`, `market:stock_reason`, and
  `config:plate_mapping:s2p` values produced the expected legacy two-level
  weights without writes. This confirms dialect and bounded transform parity
  only; mapping authority, historical availability, and theme strategy parity
  remain UNKNOWN. Evidence: `docs/evidence/real_theme_weight_probe_20260918.md`.
- [OBSERVED] 2026-09-18 audit found that legacy theme aggregation does not use
  one uniform weighting rule: `change_pct_delta` is divided by symbol count
  after weighted accumulation, while `amount_ratio` ignores theme weights;
  Core `ThemeAuctionDeltaFactV1` currently uses explicit weighted averages and
  conservative missing propagation. Theme numeric/strategy parity is therefore
  not claimed. Evidence:
  `docs/evidence/theme_auction_delta_legacy_aggregation_audit_20260918.md`.
- [OBSERVED] 2026-09-18 the exact Core read-only theme shadow consumed real
  Redis 0924/0925 projections and existing plate mappings on cobra-ion. The
  TopN intersection yielded one mapped symbol (`000338`) and two fact-only
  themes with deterministic lineage; no write, repair, TD/network fallback,
  Rabbit action, or effect occurred. This proves the real Redis-to-fact seam
  only, not full-universe coverage or legacy theme numeric/strategy parity.
  Evidence: `docs/evidence/real_theme_auction_delta_shadow_20260918.md`.
- [VERIFIED] 2026-09-18 a same-input Cobra-ion Redis differential for `000338`
  compared Core `ThemeAuctionDeltaFactV1` with the deployed legacy pure theme
  aggregator. Weighted amount/bid/change facts matched for both mapped themes;
  the legacy-only ratio rounding and `温和放量` signal remain outside Core.
  This is bounded numeric parity, not full-universe or strategy parity.
  Evidence: `docs/evidence/real_theme_auction_delta_legacy_diff_20260918.md`.
- [VERIFIED] 2026-09-18 the bounded full TopN Redis differential (175 common
  symbols, 119 themes) quantified the theme aggregation gap: `amount_yuan`
  matched 119/119, `amount_delta_yuan` 118/119, `bid_amount_delta_yuan`
  117/119, `change_pct_delta_avg` 37/82 with 37 Core-missing, and
  `amount_ratio_avg` only 2/119. This is real-source evidence that the Core
  theme fact is not yet a drop-in legacy strategy replacement. Artifact
  SHA-256=`5567ed707f455d88e3a3db5290e3363ffec6ab835e9c4d2732bcc8ba40d852be`.

- [OBSERVED] 当前 Windows 工作区默认 Python 为 `3.9.13`，而
  `pyproject.toml` 的正式要求是 `>=3.12`；`cobra-ion` 隔离验证使用
  Python `3.12.3`。因此本地 `525 passed` 只能作为开发兼容性参考，不能冒充
  与正式 Linux 运行时同环境；正式验收必须继续以 Cobra-ion 3.12.3 的结果为准。

- [VERIFIED] 2026-09-18 temporal guard contract clarification: `HISTORICAL`
  and `REPLAY` require a known `available_at_ms <= knowledge_as_of_ms`; an
  unknown availability is fail-closed and cannot be promoted by `observed_at`
  or `fetch_completed_at_ms`. `LIVE` has one explicit acquisition exception:
  when the provider declares a live fetch, `fetch_completed_at_ms <=
  knowledge_as_of_ms`, the trade-date/session is valid, and the result remains
  marked as live acquisition (never historical availability), the result may
  pass. This exception does not change replay or historical semantics.

- [VERIFIED] 2026-09-18 M3-1 adds the smallest 09:20 preflight composition:
  one real Redis Q2 prefetch, calendar/session identity validation,
  `SessionRuntimeCoordinator` timer identity and a single in-memory Engine
  dispatch only when the cutoff is safe. Local/Cobra-ion Python 3.12.3 suites
  both pass `525`; compileall passes. A real post-market recovery run for
  `000338` correctly returned `BLOCKED` because the current Q2 observation was
  after the historical 09:20 anchor, with `node_dispatched=false` and no
  fallback. Artifact SHA-256=`a6d0ab5d5948c664e7d0148326b848b1386780d42c097b18c4e5003fc207e570`.
  Normal-origin 09:20 acceptance and 09:24/09:25 remain open. Evidence:
  `docs/evidence/m3_0920_preflight_shadow_20260918.md`.

- [VERIFIED] 2026-09-18 the bounded Core Redis auction projection is now
  consumed through the existing public `DeterministicEngine` queue by a
  separate read-only shadow runner. A real Cobra-ion run for TopN symbol
  `000338` processed 6 signals and 3 strategy results, preserved source times
  for 0920/0924/0925, and emitted `PARTIAL/FACT_ONLY` with no price guessing.
  Local and Cobra-ion Python 3.12.3 suites both pass `521`; compileall passes.
  Latest artifact SHA-256=`686dff98811a9f0f3e207e31883fad2f31765201323c9fb646f73dfeb3efce28`.
  This closes only the bounded Redis-projection-to-Core-Engine seam; full
  universe, freeze ownership and engine-next replacement remain open. Evidence:
  `docs/evidence/m2_redis_projection_adapter_20260918.md`.

- [VERIFIED] 2026-09-18 M2 Redis auction projection adapter: Core now reads
  only the legacy `market:auction:{date}:{tag}` `summary/top_amount` hash
  fields through a thin source-specific adapter. It preserves `TOP_AMOUNT`
  scope, missing tags and missing fields; no fallback, recovery, write,
  network, TD, Rabbit or effect path is included. Real Cobra-ion Redis
  returned 200 rows for each of 0920/0924/0925, while requested
  `600519/000001/000002` were absent from each TopN projection. Legacy/Core
  shared amount and bid values matched; Core intentionally retained missing
  ask/price/change instead of legacy zero-fill. Local/Cobra suites both passed
  `517`. Evidence: `docs/evidence/m2_redis_projection_adapter_20260918.md`.
- [OPEN] This closes only the bounded Redis TopN read path. Full-universe
  auction authority, 0920→0924 adjacency, AuctionState/freeze ownership and
  engine-next replacement remain open.
- [VERIFIED] The existing Core Redis↔TD read-only comparison tool consumes the
  new adapter. On real Cobra-ion data, common TopN symbol `000338` matched
  amount and bid at 0920/0924/0925; Redis ask stayed `NOT_COMPARABLE` because
  that source field is absent. Bounded symbols outside TopN remain explicitly
  `NOT_COMPARABLE`. This closes only the source-consumption seam; it does not
  make the Engine a production auction owner.

- [OBSERVED] 2026-09-18 M2 real legacy/Core differential: deployed legacy auction loader returned 200 rows per 0920/0924/0925 but none of the three bounded symbols (TopN projection); legacy context returned the symbols and clamped future Q2 source age to zero. Core TD auction Engine shadow processed all three symbols with direct/Engine semantic equality and `PARTIAL/FACT_ONLY`. Authority/as-of differs, so numeric legacy/Core differences are `NOT_COMPARABLE`, not automatic mismatches. Evidence: `docs/evidence/m2_legacy_core_differential_20260918.md`.

- [OBSERVED] 2026-09-18 17:35 CST real Cobra-ion recovery shadow for `600519` ran the existing bounded morning shell with real Redis Q2 and TD read-only inputs. It produced startup, `AUCTION_0926`, and `OPENING_0932`; startup checkpoint traces were `STARTUP_0830/0900=RECOVERY_CATCHUP/PARTIAL/STALE`, opening preserved the stale-Q2 gate, and all safety counters were zero. Source-tree identity matched local. This is post-market recovery evidence, not normal-origin opening acceptance or Core replacement. Evidence: `docs/evidence/m1_live_recovery_shadow_20260918_1735.md`.

- [OBSERVED] 2026-09-18 real reference shadow on Cobra-ion read TD `daily_kline` for `2026-09-17`, Redis yesterday-limit pool (47 rows) and hot plates (50 rows). Redis HLEN/HSCAN was consistent and source connections worked, but all three `DataResult`s remained `UNAVAILABLE` because historical `available_at_ms` is unknown and the fixed probe cutoff preceded fetch completion; Q2 was `STALE` with 5224/5224 coverage. This confirms fail-closed prefetch timing, not provider failure. Evidence SHA-256=`7852f547d22c054d525fa56f10a5df7f32e1b1e04c277dc15857be3088bcd5d0`; next real test must prefetch before 09:20.

- [OBSERVED] 2026-09-18 real Cobra-ion Redis startup probe through the new read-only shadow path returned `5224/5224` Q2 symbols with coverage `1.0`, but source data was `STALE/BEST_EFFORT_STALE`; readiness correctly remained `PARTIAL` and the probe ran in `POSTMARKET` at 17:29 CST. Artifact SHA-256 is `a60b45b06488db67f5938285907f8b71eb9d172408a417583ab6b5b13e21dded`. This is real connectivity evidence, not opening-time acceptance. No production write, Rabbit action, restart, or effect occurred. Evidence: `docs/evidence/m1_startup_shadow_real_probe_20260918.md`.

- [VERIFIED] 2026-09-18 commit `b4c2bc4` wires `StartupCheckpointTraceV1` into the existing read-only morning-shadow startup evidence. `startup.json` now records due 08:30/09:00 business anchors and actual observation times; the existing 09:26/09:32 shadow path is unchanged. Local and Cobra-ion Python 3.12.3 isolated suites both pass `511`; compileall passes and changed-file SHA-256 values match. No production service, Rabbit ACK/publish, Redis/TD write, notification, or effect changed. Evidence: `docs/evidence/m1_startup_shadow_trace_20260918.md`.

- [VERIFIED] 2026-09-18 commit `b7c1c25` adds the pure `StartupCheckpointTraceV1` wheel for 08:30/09:00. It preserves business anchor time separately from readiness observation time, includes readiness/Q2 and timer-firing identity in the trace hash, and has no provider, repair, persistence, Rabbit, Redis/TD write, notification, or effect behavior. Local and Cobra-ion Python 3.12.3 isolated suites both pass `511`; compileall passes and changed-file SHA-256 values match. This is not production startup ownership; `engine-next` remains the owner. Evidence: `docs/evidence/m1_startup_checkpoint_trace_20260918.md`.

- [OBSERVED] 2026-09-18 M0 startup parity audit against deployed `engine-next@20260903_e272842` confirms Core `StartupReadiness`/`SessionRuntimeCoordinator` are pure evaluation wheels, not a replacement startup owner. Legacy still covers 08:30/09:00 checkpoints, daily kline/factor/chip/DDE gap classification, dated limit/hot/mapping readiness and bounded repair actions, while Core currently covers already-observed Q2/references and read-only 0926/0932 shadow dispatch. 0920/0924/0925 source freeze remains external to t1-v2. Evidence: `docs/evidence/m0_startup_parity_audit_20260918.md`.

- [VERIFIED] 2026-09-18 bounded real-source parity closes only the Redis Q2 raw `am` mapping: `am → auction_amount_yuan` is exact for 000001 (`4,333,500`) and 000002 (`696,600`) against the deployed legacy context probe. 600519 deliberately records `SOURCE_PRIORITY_DIVERGENCE` (`Redis Q2 am=14,312,200` vs legacy auction projection `14,271,787`), proving the old consumer can prefer a frozen auction projection over the current Q2 state. No plate/strategy or full projection parity is claimed. The test uses a frozen real probe extraction, no writes, and preserves source-time semantics. Evidence: `docs/evidence/legacy_q2_amount_mapping_20260918.md`.

- [OBSERVED] 2026-09-18 16:45 CST the exact deployed `engine-next` context probe read real Redis Q2 for bounded `000001/000002/600519` and executed the legacy pure plate-bucket consumer under `GuardRedis` with `guard_writes=[]`. With a simulated 09:26 cutoff, returned source timestamps were in the future; the old path reported `latest_quote_age_seconds=0` by clamping the future age. Core must retain fail-closed future-time rejection. Plate strings were mojibake and the legacy labels remain observation-only; no plate strategy parity is proven. Evidence: `docs/evidence/legacy_active_consumer_probe_20260918_1645.md`.

- [VERIFIED] 2026-09-18 Gate B numeric auction parity closed for the real 600519 `0920→0924` fixture: Core `AuctionFactShadow` matches the verified legacy pure helper for price delta `-2060`, amount delta `4407516`, resting bid delta `648770`, resting ask delta `-129960`, and pressure delta `778730`. Legacy direction/labels remain intentionally outside the fact-only migration. Local/Cobra suites remain `508` with compileall PASS. Evidence: `docs/evidence/gate_b_legacy_numeric_parity_20260918.md`.

- [VERIFIED] 2026-09-18 16:38 CST commit `bcb7f68` added the capability-local legacy report status parity test for every Core `FactStatus`: `READY→COMPLETE`, `PARTIAL→PARTIAL`, and `MISSING/INVALID/UNAVAILABLE→DATA_UNAVAILABLE`. Local and cobra-ion isolated suites both pass `507`; compileall passes; the exact real TD auction shadow for 600519 remains deterministic. This closes only the deterministic report-status boundary; full legacy email/plate/locked-order/delivery/strategy parity remains open. No production source, storage, Rabbit, or effect path changed. Evidence: `docs/evidence/legacy_report_status_parity_20260918.md`.

- [VERIFIED] 2026-09-18 16:29 CST commit `a78e5a9` extended the real TD Auction Engine shadow with the build-only `AuctionFactReportArtifact`. Cobra-ion read `auction_snapshot_v2` for `600519`, processed 6 signals and 3 strategy results, preserved `PARTIAL/FACT_ONLY`, and produced direct/Engine semantic equality plus report `PARTIAL` status. Report text contains objective amount/pressure/price facts only; no strategy conclusion or effect path is connected. Artifact SHA-256=`8d9bed2f4860ff211540031e43619ba0be6bb4d4979fc8fadef9988e0c10df7f`. Local/Cobra suites after the code change both pass `502`; compileall passes. Evidence: `docs/evidence/auction_engine_report_shadow_20260918_1629.md`.

- [VERIFIED] 2026-09-18 16:21 CST bounded real TD auction shadow on cobra-ion read `auction_snapshot_v2` for `600519` through the public Core Engine path: 6 signals, 3 strategy results, `engine_fact_status=PARTIAL`, `engine_fact_only=true`, and direct/Engine semantic hash equality (`3904bb7d4a331bdfff9e38c8d26f8d1871752954ec41c482f05bac5d3de9e276`). Source timestamps for 0920/0924/0925 were preserved. This proves same-input wheel/Engine parity at TD projection granularity, not Rabbit batch equivalence or production replacement. Artifact SHA-256=`e0b34ec6f5f8740a20b39acd73605253db806f220c2eddd08cba0451c14ed4ef`. Evidence: `docs/evidence/auction_engine_shadow_20260918_1621.md`.

- [WARN] 2026-09-18 16:18 CST M2-1 real Q2 live-admission audit on cobra-ion: the existing read-only Redis path returned `5224/5224` symbols with coverage `1.0`, but all `5224` were stale and the newest source lag was about `4826s`; `BEST_EFFORT_STALE` remained explicit and repeated Core probe hashes were deterministic. `REAL_REDIS_Q2_READ_PATH=PASS`, `Q2_FRESHNESS=BLOCKED`, `M2_LIVE_TEMPORAL_ADMISSION=BLOCKED`. Artifact SHA-256=`39631e949cb6b28b4906589a55e83a3dc2aeb55e7841cd7c4187d38977e5ee9e`. No production service, Redis/TD write, Rabbit path, or effect changed. Evidence: `docs/evidence/m2_q2_live_admission_20260918_1618.md`.

- [VERIFIED] 2026-09-18 commit `9dd529d` made the real previous-day limit-pool and feedback probes carry an explicit `HISTORICAL`/`REPLAY`/`LIVE` temporal mode and preserve `fetch_completed_at_ms`. Local and Cobra-ion Python 3.12.3 isolated suites both pass `502`; compileall passes. A real Cobra-ion `HISTORICAL` probe read Redis previous-pool rows and bounded TD 0925 rows, returned `previous_result_status=UNAVAILABLE` with `available_at_ms=null` and no feedback records, proving the historical guard still fails closed. The artifact SHA-256 is `420827aa25a802ae175172074c2bf146dfdc42217097666618d0d79451fbe258`. No production service, Redis/TD write, Rabbit path, or effect changed. Evidence: `docs/evidence/reference_temporal_mode_20260918.md`.

- [VERIFIED] 2026-09-18 commit `6a56388` connects `PreviousDayLimitStructureFact` to the build-only report artifact as an optional fact section. It exposes previous-session date/count/highest-board/distribution only; current return feedback, plate/locked-order/mapping parity, strategy and delivery remain outside scope. Local/Cobra suites both pass `487`; compileall passes and changed report/test hashes match. Evidence: `docs/evidence/previous_limit_report_projection_20260918.md`.

- [VERIFIED] 2026-09-18 commits `4ca5915`/`bfbfd85`/`fddb3e2` add, harden, and run `PreviousDayLimitStructureFact` through the real Redis probe. A real Cobra-ion Redis capture had 47 rows, HLEN/scan consistency, and zero decode errors; because historical `available_at_ms` is absent, runtime fact output remains `UNAVAILABLE` and does not leak rows. The board-height mapping is immutable after hashing. Local and Cobra-ion suites both pass `488`; compileall passes; the real runner artifact SHA is `5ae6704b48da85dbeb43ae6992d23d2b078c45ab41173082c99a8e022fb3c6d7`. This closes only previous-session structure, not current return feedback, plate/locked-order parity, or full report ownership. Evidence: `docs/evidence/previous_day_limit_structure_fact_20260918.md`.

- [VERIFIED] 2026-09-18 `ec5dd37` closed two A2 report lineage gaps: canonical `limit_up_seal_amount_yuan` is present in summary mappings, and report `evidence_hash` now includes summary evidence identity while `semantic_hash` remains business-only. Local suite is `482 passed`; compileall passes. No provider/runtime/effect path changed. Evidence: `docs/evidence/auction_report_lineage_fix_20260918.md`.

- [VERIFIED] 2026-09-18 `adaf831` extends the narrow build-only `AuctionFactReportArtifact` with an optional normalized `AuctionMarketSummaryFact`. Summary semantic identity includes the normalized A2 fields while source/evidence identity stays in provenance; text remains fact-only and no delivery/effect path is connected. Local and Cobra-ion isolated suites both pass `481`; compileall passes. This closes A2 summary report projection only; plate rows, locked orders, mapping, delivery lifecycle, and strategy parity remain open. Evidence: `docs/evidence/auction_report_a2_integration_20260918.md`.

- [VERIFIED] 2026-09-18 A2 0925/auction summary fact wheel added in commit `a05da4c`: real captured summary fields are normalized to explicit count/yuan canonical fields; missing/invalid/explicit-zero behavior is covered. Local and cobra-ion suites both pass `480`; compileall passes. The frozen fixture is a small extraction of real capture evidence, not fabricated market rows. This closes summary normalization only, not live freshness or full report parity. Evidence: `docs/evidence/auction_market_summary_fact_20260918.md`.

- [VERIFIED] 2026-09-18 Core added a narrow build-only `AuctionFactReportArtifact` projection from frozen `AuctionFactShadow` (commit `69f8535`). It preserves explicit origin/status, missing-vs-zero, semantic/evidence hash separation, and provenance without Redis/TD/network reads, recovery, claims, SMTP, webhook, or strategy conclusions. Local and cobra-ion isolated suites both pass `474`; compileall passes. This does not make Core the production report/effect owner. Evidence: `docs/evidence/build_only_report_projection_20260918.md`.

- [WARN] 2026-09-18 14:47 Cobra-ion real Redis Q2 read-only probe: `5224/5224`, coverage=`1.0`, but all `5224` symbols are `STALE/BEST_EFFORT_STALE`; newest source lag about `1811s`. Repeated Core observation hash was deterministic, and the probe used only one `SMEMBERS` plus 5224 `HGETALL` operations. Artifact SHA-256=`9f98da4eb83d4c1965a37eb6d062d5b97b1dc786558815b10c35d67eb8e758d9`. `REAL_REDIS_Q2_READ_PATH=PASS`, `LIVE_Q2_FRESHNESS=WARN`; production replacement remains blocked by upstream lag/TD storage errors. Evidence: `docs/evidence/real_live_q2_20260918_1447.md`.

- [OBSERVED] 2026-09-18 14:47 legacy reporting boundary audit completed against the deployed `engine-next@20260903_e272842` release. Fact assembly, deterministic report build, delivery lifecycle/claim, notifier side effects, and strategy-console responsibilities are recorded separately. The narrow Core `AuctionFactReportArtifact` now covers only frozen single-fact status/origin/hash projection; A2 summary, plate rows, locked orders, mapping, lifecycle, and delivery parity remain open. `ENGINE_CORE_REPORT_OWNER=NOT_READY`. Evidence: `docs/evidence/legacy_reporting_contract_audit_20260918.md`.

- [WARN] 2026-09-18 14:34–14:38 Cobra-ion runtime/storage audit: `t1-v2-live` remains active and continues consuming/ACKing, but repeatedly reports `commit.tdengine: No enough disk space`; progress wall lag is roughly 26–27 minutes. A fresh read-only Core Q2 observation returned `5224/5224`, coverage=`1.0`, but all `5224` symbols are `STALE/BEST_EFFORT_STALE`, newest source lag about `1615s`, deterministic repeat hash PASS. Root is `94%` used with only `1.2G` free; active `infra_tdengine-data` is about `6.1G`, so no deletion/prune was attempted. Evidence: `docs/evidence/runtime_storage_lag_20260918_1438.md`.

- [VERIFIED] 2026-09-18 14:28 盘中 Cobra-ion 只读复验：真实 Redis Q2 返回 `5224/5224`、coverage=`1.0`，但全量为 `STALE/BEST_EFFORT_STALE`；重复 Core 观测 hash 一致。显式一分钟节点 cutoff 下，TD previous-day stats 与 Redis 昨日涨停池（47 行）为 `READY`，热板因 `hot/strength/net_inflow_yi` 单位未闭环保持 `UNAVAILABLE`；`temporal_live_readiness=PASS`、`temporal_historical_proof=UNAVAILABLE`、整体 `PARTIAL`。服务 active/零重启、无写入/Rabbit ACK/effect。证据：`docs/evidence/real_live_reference_readiness_20260918_1429.md`。

- [VERIFIED] 2026-09-18 `turnover_yuan` canonical unit guard 在 Cobra-ion 真实旁路复验通过：469 tests、compileall PASS；previous-day stats/limit pool 均 READY（limit pool 47 行），hot plates 仍 UNAVAILABLE，Q2 5224/5224 STALE，整体 PARTIAL。复验 artifact SHA-256=`2957af09e890edda895f575e39b3f019fd6a3317edf30fef94f8a3f807a8e8de`。

- [VERIFIED] 2026-09-18 turnover canonicalization 在 Cobra-ion 隔离副本通过真实运行：TD `previous_day_stats=READY`，Redis `previous_day_limit_pool=READY`（47 行），热点板块继续 `UNAVAILABLE`（单位未闭环），Q2 `5224/5224` 但 `STALE`，整体 readiness=`PARTIAL`；`temporal_live_readiness=PASS`、`temporal_historical_proof=UNAVAILABLE`。artifact SHA-256=`6ed6e2f5fe2b967367dd9b033d8e94f489f3e4c2ff35b29b126153355a19735b`，生产服务 active/零重启/零写入。详见 `docs/evidence/real_live_reference_turnover_20260918.md`。

- [VERIFIED] 2026-09-18 Legacy reference semantics 只读复核：旧 `StockAnalyzer.get_history_bans_pool()` 的 `rec[9]` 与真实 Redis `cache:yest_limit_pool:2026-09-17` 样本均为金额型 turnover，Core Provider 已将其 canonicalize 为 `turnover_yuan`；`close_pct` 保持百分比点。热点板块 tuple 路径 `tuple[6]/1e8 -> net_inflow_yi` 有 source-formula 证据，但 dict 路径不做同样换算，且当前 `strength/hot` 约 89–153 与旧 consumer `strength>=3000` 阈值量纲冲突，因此相关字段继续 UNKNOWN/NOT_AUTHORIZED。Redis metadata 仍无 `available_at_ms/field_units`，因此历史回放可用性仍未关闭。详见 `docs/evidence/legacy_reference_semantics_20260918.md`。

- [VERIFIED] 2026-09-18 13:49–13:55 真实 LIVE reference readiness 合同已在 Cobra-ion 隔离副本验证：Provider 记录实际 `fetch_completed_at_ms`；HISTORICAL/REPLAY 仍拒绝未知 `available_at_ms`，LIVE 仅在完成时间不晚于显式预取 cutoff 时放行。首轮使用读取起点 cutoff 正确失败闭环；显式一分钟 cutoff 重跑后 `temporal_live_readiness=PASS`、`temporal_historical_proof=UNAVAILABLE`，TD `previous_day_stats=READY`，Redis 昨日涨停池/热板因单位 UNKNOWN 保持 `UNAVAILABLE`，整体 readiness=`PARTIAL`。本地/Cobra 同一代码均 `468 passed`、`compileall PASS`，未触碰生产服务或写入任何存储。详见 `docs/evidence/real_live_reference_readiness_20260918_1355.md`。
- [VERIFIED] 同一 live shadow 的参考预取现在用实际时钟记录 fetch completion，并把 09:26 作为显式节点 cutoff；晚启动不会把启动时间伪装成数据完成时间，超过节点 cutoff 的读取继续 fail-closed。

- [VERIFIED] 2026-09-18 13:12–13:18 Cobra-ion 真实只读链路复核：Redis Q2 返回 5224/5224、coverage=1.0，但 5224 条全部 stale（最新源时间落后约 6691 秒）；旧 `engine-next@20260903_e272842` auction loader 读取 0920/0924/0925 各 200 条 Top-200 投影，context probe 读取 3 个 bounded symbol，均 `guard_writes=[]`。Core public Engine opening/auction shadow 可重复执行；opening 保持 `STALE/PARTIAL/OBSERVE`，auction direct/engine fact hash 一致但仍 `FACT_ONLY/PARTIAL`。这是真实数据读路径与事实层证据，不是 Core 替代生产 owner。详见 `docs/evidence/real_readonly_chain_20260918_1315.md`。
- [VERIFIED] 2026-09-18 BaoStock 只读日历 probe 在 Cobra-ion 查询 `2025-12-01..2026-09-18` 成功，声明覆盖到 `2026-09-18`，197 个交易日；不把未来未发布日期伪造进快照。calendar semantic hash=`8f2a56c8dca12d7a37779fb14961ab5fb0bed21d03ef4aaf3a4c7b8d76c3b96f`。一次第三方参考源探针超出命令预算，其结果未采纳；第三方 I/O 仍必须在 reducer 外有界执行。
- [VERIFIED] 2026-09-18 13:23 真实 reference readiness：日历唯一推导 `2026-09-17`；TD daily-kline、Redis 昨日涨停池 47 行、Redis 热板 50 行均可只读取得且 Redis HLEN/HSCAN 一致，但三者均缺可证明历史 `available_at_ms`，Core 正确返回 `UNAVAILABLE/available_at_unknown`，整体 readiness=`PARTIAL`。这关闭真实连接/date authority/fail-closed 证据，不关闭 M2 runtime readiness。详见 `docs/evidence/real_reference_readiness_20260918_1323.md`。

- [VERIFIED] 2026-09-16 Core now has a minimal `AuctionReferencePreparationV1` composition: Calendar uniquely derives the previous trade date and the existing `PreviousDayStatsFunction`, `PreviousDayLimitPoolFunction`, and `HotPlatesFunction` run in fixed order outside the reducer. Exact cobra-ion verification of `8cff623` passed 430 tests. A real read-only run observed Q2 5221/5221 with 18 stale (`PARTIAL`), 32 previous-day limit rows and 50 current hot plates whose old metadata lacks verified availability/units (`UNAVAILABLE`), and zero TD daily-kline rows for the three bounded symbols (`MISSING`). Overall readiness correctly remained `PARTIAL`; no cache repair, fallback, write, Rabbit change, or effect occurred. See `docs/evidence/real_auction_reference_readiness_20260916_8cff623.md`.

- [VERIFIED] Verification baseline `528f5d0` was archived and verified on cobra-ion with matching archive SHA-256 `f071934879ea4245b72fdaf45cea8945da6689ad5fa6e09ff76b10677c96851d`: local and remote Python 3.12.3-compatible suites both pass `424`, compileall passes, and production `engine-next`/`t1-v2-live` remain active with zero restarts. The self-owned 2026-09-17 shadow schedule now points at latest archive `engine-core-498ff09`; see `docs/evidence/cobra_exact_verification_20260916_528f5d0.md`.

- [VERIFIED] 2026-09-16 12:42 CST the exact `2bbb1ae` shadow runner completed a real late-start read-only run. Both Core nodes performed one Q2 readiness read and observed `PARTIAL` with 1.0 row coverage but stale source data; `AUCTION_0926` retained its independent TD-owned `AnchorDeltaFactV1 READY` path and `OPENING_0932` produced `OpeningTransitionFactV1 READY`. The run was `RECOVERY_CATCHUP`, with no Rabbit/ACK/Redis/TD/effect side effects. See `docs/evidence/live_node_readiness_shadow_20260916_1242.md`.

- [VERIFIED] 2026-09-16 12:38 CST the exact `c4b0ac9` shadow runner performed a real late-start read-only run on cobra-ion. Each Core node rechecked Redis Q2 once: 5221-symbol coverage was 1.0 but readiness remained `PARTIAL`/`REFRESH_Q2` under the explicit 60-second freshness policy. `AUCTION_0926` retained its independent TD fact path (`AnchorDeltaFactV1 READY`) and `OPENING_0932` produced `OpeningTransitionFactV1 READY`; both were `RECOVERY_CATCHUP`, with no Rabbit/ACK/Redis/TD/effect side effects. See `docs/evidence/live_node_readiness_shadow_20260916_1238.md`.

- [VERIFIED] 2026-09-16 Core live shadow now performs one bounded, read-only Q2 readiness recheck at each Core-owned node. `AUCTION_0926` keeps its TD-owned fact path when the Q2 probe fails and records the probe error; `OPENING_0932` preserves fail-closed behavior because it requires Q2. The node readiness assessment is evidence only and does not alter TD fact semantic hashes. Local and Cobra-ion Python 3.12.3 exact archive for `a8d9a31` both pass `424` tests and compileall; production services remain active with zero restarts. See `docs/evidence/engine_node_readiness_20260916_a8d9a31.md`.

- [VERIFIED] 2026-09-16 12:45 CST the self-owned normal-origin Core morning shadow for 2026-09-17 was replaced with latest exact archive `/home/exedev/validation/engine-core-498ff09` (PID 525000, explicit build id `498ff09`). It waits for absolute Asia/Shanghai 09:14:50, uses a real BaoStock calendar probe and bounded symbols `000001,000002,600519`, and writes once under `/home/exedev/validation/live-morning-shadow-20260917-0915`; the earlier wait shell was stopped, while production services remain owners and no Rabbit/ACK/Redis/TD/effect path is changed. See `docs/evidence/scheduled_live_morning_shadow_20260917.md`.

- [VERIFIED] Final evidence HEAD `bcfcbf4` was archived and tested on cobra-ion with the production Python 3.12.3 environment: identical archive SHA-256 `6cbab641776e76c54324fa0bd897f124057c5370b1f30ca86802201af73cf9d8`, 421 tests passed, compileall passed, and source build identity remained `f8c88da7d633d27b57fd2249496d17f4d734c3cc6b31dfcbf749c5ed6cc59db05`. Both production services stayed active with zero restarts and no side effects. See `docs/evidence/cobra_exact_verification_20260916_bcfcbf4.md`.

- [VERIFIED] 2026-09-16 exact archive `ba309b8` (SHA-256 `af4ed8ce1ee0066ea2665c94353a59402334d7882c74d17f14152394a6d15cd8`) passed the full 421-test suite and compileall on cobra-ion Python 3.12.3, matching local results and source-tree build identity `f8c88da7d633d27b57fd2249496d17f4d734c3cc6b31dfcb749c5ed6cc59db05`. The same exact build performed real read-only Redis Q2/TD probes: Q2 5221/5221, coverage 1.0 but `PARTIAL` with all symbols stale under 60s; TD 600519 auction fact-only Engine shadow kept direct/engine hash equal; previous-day request 2026-09-16 derived 2026-09-15 and returned `MISSING` with zero rows. Production services remained active with zero restarts and no writes/effects. See `docs/evidence/cobra_exact_verification_20260916_ba309b8.md` and `docs/evidence/real_core_shadow_20260916_ba309b8.md`.

- [VERIFIED] 2026-09-16 normal-origin Core morning shadow ran on cobra-ion before the session and emitted `AUCTION_0926`/`OPENING_0932` at the actual due times with zero Rabbit/Redis/TD/notification side effects. Startup at 09:14:50 correctly reported Q2 `MISSING/EMPTY_UNIVERSE` and `WAIT_FOR_Q2`; by 09:32 Q2 was 5221/5221 with coverage 1.0 but batch status `PARTIAL/BEST_EFFORT_PARTIAL`, and bounded AnchorDelta/Opening fact dispatch completed for three symbols. The runner did not record an immutable code commit, so this is real normal-origin lifecycle evidence but not exact-current-HEAD verification; full Core replacement remains not ready. See `docs/evidence/live_morning_shadow_20260916_0915.md`.

- [VERIFIED] 2026-09-15 11:08 Cobra-ion scheduled the next normal-origin live morning shadow: detached PID `233578` will start before 09:15 on `2026-09-16`, use the existing read-only runner and calendar, capture `AUCTION_0926`/`OPENING_0932` through 09:33, and write only to `/home/exedev/validation/live-morning-shadow-20260916-0915`. The target was absent and the process was alive at scheduling verification; production services and side-effect boundaries remain unchanged. See `docs/evidence/scheduled_live_morning_shadow_20260916.md`.

- [VERIFIED] 2026-09-15 11:13 Cobra-ion real `PreviousDayStatsFunction` read: `DataRequest.trade_date=2026-09-15` was validated as a trading day and the single calendar authority derived `previous_trade_date=2026-09-14`. The verified TD daily-kline path returned zero rows, so Core reported `MISSING`, `completeness=0.0`, and `available_at_ms=null`; no fallback date, repair, or write was attempted. This is correct fail-closed readiness evidence, not a provider connectivity failure. See `docs/evidence/real_reference_readiness_20260915_1115.md`.

- [VERIFIED] 2026-09-15 11:05–11:08 Cobra-ion real-source read-only probe: Redis Q2 returned 5220/5220 rows with all required fields and coverage `1.0`, but all symbols were `STALE` under the explicit 60s policy; newest source time lagged wall time by roughly 75 minutes. The same observation produced identical Core probe/snapshot hashes on two runs. TD `market_data1.stock_tick_v2` contained real rows through 09:51:55, while `auction_snapshot_v2` had no current-day rows. Individual Opening facts being field-level `available` does not override batch `projection_status=STALE`/`freshness_status=STALE_OR_MIXED`; consumers must preserve both levels. No Redis/TD writes, Rabbit consumption/ACK, notification, or restart occurred. This is real-data shadow evidence, not normal-origin 09:26/09:32 proof or Core replacement acceptance. See `docs/evidence/real_live_probe_20260915_1106.md`.

- [VERIFIED] 2026-09-14 21:34 Cobra-ion 真实 Provider 复验：TD `daily_kline` 按日历派生 `2026-09-11` 返回 600519/000001 两行；Redis 热板真实返回 50 行、昨日涨停池真实返回 40 行且 HSCAN/HLEN 一致。三者均因缺少可证明的历史 `available_at` 保持 `UNAVAILABLE(available_at_unknown)`；这证明真实连接、日期推导与 fail-closed 合同，不证明历史 runtime 可用或 Core replacement。详见 `docs/evidence/real_provider_probe_20260914_2134.md`。

- [VERIFIED] 2026-09-14 离线/跨平台验证基线更新（代码与测试提交 `12483d7`，当前文档头随后仅补证据）：本地与 Cobra-ion Python 3.12.3 同一归档均为 `404 passed`，`compileall` PASS；归档 SHA-256 为 `a9bfb150cde36cf155c1db9372d2392d8c7def2690ce9987fad11efc03a034aa`。新增日期绑定 Provider 边界测试只证明离线合同，不改变在线 Redis/TD/生产替代验收状态。此前 `322/393/397/400` 等数字保留为历史提交证据，不代表当前测试总数。详见 `docs/evidence/cobra_exact_verification_20260914_12483d7.md`。

- [VERIFIED] 2026-09-14 19:23 Cobra-ion 排程审计发现此前三个相对 `sleep` 会错过预定窗口；已在不触碰 `engine-next`/`t1-v2-live` 的前提下，仅终止自有等待 shell 并按服务器绝对目标时间重排。当前 PID：capture `51820`（09:09:40）、Core morning shadow `51823`（09:15:00–09:33）、post-capture audit `51826`（09:40）；均使用独立验证目录，输出目录启动前为空。详见 `docs/evidence/scheduled_readonly_capture_20260915.md`。

- [VERIFIED] 2026-09-14 修复明日 Morning Shadow 的日历加载阻塞：远端 `cc-m0-calendar-20260911-v3.json` 是 `RealCalendarProbeV1` 原始证据格式，`6baba2d` loader 现在兼容该格式和标准日历 fixture，按显式 query guard bounds 重建快照并校验 semantic hash。Cobra-ion Python 3.12.3 对精确归档为 `395 passed`、`compileall PASS`；自有只读 Shadow 已切换到修复副本 `engine-core-6baba2d`，生产服务未改动。详见 `docs/evidence/calendar_probe_loader_fix_20260914.md`。

- [WARN] 2026-09-14 t1-v2 runtime lag：只读日志样本中 `wall_lag_ms` 从 09:25 的 `2418` 增至 09:30 的 `12222`，15:23 达到 `1428792`（约 23.8 分钟），尽管采样行 `ack_fail=0` 且服务 active。该问题根因 UNKNOWN，必须纳入 Core 替代前多交易日容量/积压门槛；未授权盘中修改 producer。详见 `docs/evidence/runtime_lag_observation_20260914.md`。

- [WARN] 2026-09-14 同一 t1-v2 进度行存在累计 `source_reject`（09:25 `3,674,985`，15:23 `5,494,355`）和少量 `last_reject`；日志没有给出拒绝分支/字段原因，不能把它解释成 Rabbit 丢失或 ACK 失败。该未知已加入 Core 替代前的输入完整性门槛，未修改 producer。详见 `docs/evidence/runtime_input_reject_observation_20260914.md`。

- [VERIFIED] 2026-09-14 18:30 Cobra-ion 真实 Provider 复验：Redis Q2 5220/5220、coverage=1.0 但全量 `STALE`；TD PreviousDayStats 派生 `2026-09-11` 并返回 3 行，但 `available_at_ms` 未知，runtime 结果为 `UNAVAILABLE`；Redis/TD 竞价对照 `mismatch=0`，整体仍为 `PARTIAL_COMPARABLE/NOT_COMPARABLE`。所有操作只读，无生产副作用。详见 `docs/evidence/real_provider_probe_20260914_1830.md`。

- [VERIFIED] 2026-09-14 测试范围审计：46 个测试模块、319 个静态测试函数、pytest 参数化后 393 个用例；本地与 Cobra 均通过。测试套件主要覆盖离线轮子和 fake 客户端，真实 Redis/TD/第三方连接由显式 Cobra 只读 probe 单独证明；in-session 生产 Shadow、批边界和替代验收仍未完成。详见 `docs/evidence/test_scope_audit_20260914.md`。

- [VERIFIED] 当前提交 `cf90956` 的固定归档在本地与 Cobra-ion Python 3.12.3 复验一致：两端 `393 passed`、`compileall` PASS，归档 SHA-256 `9eb57034d83e1f52f17bb90ac6879bde2b9576d1f06863cb55c89c85fbaacdd8`。归档目录不含 `.git`，`git diff --check` 仅在本地提交前执行；该证据不改变生产服务或 Core replacement 状态。详见 `docs/evidence/verification_cf90956_20260914.md`。

- [OBSERVED] 2026-09-14 09:24:50–09:26:30 生产日志只读切片：t1-v2 在 09:24:51/09:25:02 继续处理并 ACK 批次（`ack_fail=0`），保留 `last_ts_ms` 与 wall lag；engine-next 记录 09:25:10 `auction_finalize_0925`、09:25:49 完成 5219 条 context、09:26:27 `auction_followup_0926` 并由生产 owner 发出邮件。日志没有 exact Rabbit batch、AuctionState commit 或 writer 同源标识，因此 batch/freeze/projection parity 仍 UNKNOWN/UNPROVEN。详见 `docs/evidence/runtime_log_slice_20260914_0925.md`。

- [VERIFIED] 2026-09-14 18:06 Cobra-ion 真实参考源探针：复用 `engine-next@20260903_e272842` 的 Baostock/Kaipanla/Wencai/THS 连接方式，6/6 调用成功。Baostock 日线请求与返回交易日均为 `2026-09-11`；其他源只证明当前响应可读，日期/历史 `available_at` 仍 UNKNOWN，不能进入 Replay runtime。乱码响应按原样保留，不冒充语义修复。artifact SHA-256 `ff8d875b9a8a1d50134280be0160df99085c822c45c2a6d6fcfffd63210f5bbd`。详见 `docs/evidence/real_reference_probe_20260914_1806.md`。

- [VERIFIED] 2026-09-14 盘后独立 read-only probe：对 Cobra 当前 `engine-next@20260903_e272842` 的 `load_auction_snapshots()` 与旧 context/fact path 分别执行真实 Redis 读取，三只 bounded symbol、无 GuardRedis 写入。loader 当前观察到 0920/0924/0925 各 200 条 Top-200 projection（artifact `033536e5efbfe810575dc350e291c84e3016d39c8d19b6f833aee8b6a2e28ebd`），context probe 读取 3 行（artifact `36e44f3ada5c74d755c87613ab6922406cf0bb84b941481b68135f25d835c3cc`）。两者是不同 projection，未共享 immutable AuctionState/source-time，不宣称 parity 或 first divergence；Rabbit batch、freeze membership 与正式 effect 仍 UNKNOWN。详见 `docs/evidence/engine_next_loader_context_probe_20260914_1752.md`。

- [VERIFIED] 2026-09-14 生产链审计工具收口：`7f24d33` 对非空输出目录 fail-closed，防止证据重跑覆盖或混入旧文件；Cobra-ion Python 3.12.3 同归档通过 `393 passed`、`compileall`。该修正不改变六层矩阵或 Core 事实，仅强化证据 write-once 边界。

- [VERIFIED] 2026-09-14 六层生产链捕获审计：当前提交 `cb5d6fd` 在 Cobra-ion Python 3.12.3 使用真实 `20260914` capture、真实 TD `auction_snapshot_v2` 600519 源行和 09:24:50–09:30:01 TD Tick 样本生成六层 `production_chain_matrix.csv`、tick morphology 与 `audit_summary.json`。Q2 5220/5220、coverage=1.0 但 `STALE/BEST_EFFORT_STALE`，Core Q2 重复 hash 一致；auction fact 为 `OBSERVED/FACT_ONLY/PARTIAL`。0924 capture 槽位仍 `MISSING`，未用后续数据补写；Gateway/Rabbit batch、内部 AuctionState/freeze、engine-next loader trace 仍 UNKNOWN。审计工具已修正独立 TD fact 的矩阵归属：缺失 0924 和 aggregate anchor 行为 `UNPROVEN`，不冒充 capture 观察。接受结论 `SOURCE=UNKNOWN/AUCTION=OBSERVED/STORAGE=WARN/ENGINE_NEXT=UNKNOWN/CORE=PARTIAL/JOINT=WARN`，安全计数全 0。证据：`docs/evidence/production_chain_shadow_20260914_full.md`。

- [VERIFIED] 2026-09-14 `LiveMorningShadowV1` 最新提交 `472bf7d` 在 Cobra-ion Python 3.12.3 同归档通过 `391 passed`/`compileall`；17:28 晚启动真实只读运行生成 startup、`AUCTION_0926`、`OPENING_0932` 三份证据，origin=`RECOVERY_CATCHUP`，节点使用实际 17:28 observation time，Q2 trace 保留 `STALE/BEST_EFFORT_STALE` 与 source-time range，GuardRedis/TD SELECT/Redis Q2 均无写入，安全计数全 0。该结果证明 Core 旁路可在真实连接上安全晚启动，不证明盘中 09:26/09:32 时点；下一交易日须 09:15 前启动。归档 SHA-256 `0cb91fd65fab3cdc251558c74f284e803a265c7691f0c834ae42487915faecf7`。详见 `docs/evidence/live_morning_shadow_20260914_1728.md`。

- [VERIFIED] 2026-09-14 新增 `run_live_morning_shadow.py`（Core commit `44d6a46`）：有界只读运行壳在节点消费时刻调用现有 SessionTimer、Redis Q2、TD auction reader、GuardRedis legacy auction loader 与既有 morning fact dispatch；不新增 scheduler、Rabbit consumer/ACK、Redis/TD writer、通知或 effect，输出目录 write-once。Cobra-ion Python 3.12.3 同归档为 `390 passed`、`compileall` PASS；17:17 晚启动实跑生成 `startup.json`、`AUCTION_0926.json`、`OPENING_0932.json`，origin=`RECOVERY_CATCHUP`，safety 全 0。节点使用实际 17:17 观察时间而非伪造 09:26/09:32，故该证据不替代下一交易日盘中时点捕获。证据：`tmp/live-morning-shadow-20260914-1717/`。

- [VERIFIED] 2026-09-14 对当前 Cobra release 的 `IntradayDataHub.load_auction_snapshots()` 做只读探针：Redis 当前 `0920/0924/0925` 各返回 200 行 TopN 投影，600519 三个锚点均存在，000001/000002 不在这三个 TopN 结果中；`guard_writes=[]`，artifact SHA-256 `2dbdb285aef39e689c1d78838ca5dc256c2b337065e522d7c349ae405b1f5043`。同一投影映射到 Core 后仍为 `FACT_ONLY/OBSERVE`，0920/0925 price=0 保持语义 UNKNOWN；该结果只证明当前时点投影可读，不证明完整市场快照、Rabbit batch 或 Redis/TD writer 上游一致。详见 `docs/evidence/legacy_auction_loader_probe_20260914.md`。

- [VERIFIED] 2026-09-14 新增 `StartupReadinessV1` 只读自检轮子（commit `4e7b2f1`）：显式校验 Calendar/SessionPlan、Q2 source-time cutoff、已获得的参考数据可用性和 SessionTimer 到期节点；缺 Q2 时只返回 `WAIT/DEFER`，不调用 Provider、不预取、不写 Redis/TD、不接 Rabbit。Local/Cobra 3.12.3 同一归档 `386 passed`，真实 Cobra Redis Q2 probe 为 `5220/5220`、coverage `1.0` 但 `STALE`，artifact SHA-256 `575d9e5c152a39c023521210872f2824c335634915d71045df4888db20b711f5`。这不是 Core 替代 engine-next 的启动协调或生产部署。详见 `docs/evidence/startup_readiness_probe_20260914.md`。

- [OBSERVED] 2026-09-14 cobra-ion 只读对照探查：旧 `engine_next` context builder 与 Core `RedisQ2ProjectionAdapter` 均可在 Guard/只读边界运行且无写入；旧链对指定 09:26 诊断读到晚于该时间的当前 Q2，并将未来源年龄裁为零（`future_source_timestamp=true`），因此不适合作为历史 replay oracle。Core 同日读取 5220/5220、coverage=1.0 但 `STALE/BEST_EFFORT_STALE`，同一观察重复运行确定性一致；两链未共享不可变输入快照，跨链路 exact parity 保持 `UNPROVEN`。证据见 `docs/evidence/legacy_core_context_probe_20260914.md`。

- [VERIFIED] 2026-09-14 Gate B morning fact dispatch：最终 Core commit `244e7ae`（状态修正 `b241a70`、typed-unit 修正 `ca05ddf`、功能提交 `41bc60d`、边界修正 `d976f6d`）在薄组合边界中派发 `AUCTION_0926`→`AnchorDeltaFactV1`、`OPENING_0932`→`OpeningFactV1/OpeningTransitionFactV1`，拒绝跨股票/重复 auction tag，并按生产 typed TD `chg_bp/100` 合同转换竞价变动。Cobra-ion Python 3.12.3 同归档通过 `373 passed`、`compileall`；真实 Q2 capture 5220/5220 但 `PARTIAL`，100 只 opening helper exact，可比 transition 99/99 exact，1 只真实空字段为 `NON_COMPARABLE`，产物含原因计数。详见 `docs/evidence/gate_b_morning_fact_dispatch_20260914.md`。

- [VERIFIED] 2026-09-14 新增只读 `morning_vertical_slice_shadow` 组合工具（Core commit `b902d7e`）：真实 Redis Q2 + TD `auction_snapshot_v2` + SessionPlan timer evidence 可在不启动完整 Engine、不执行策略、不写 Redis/TD 的条件下生成可追溯 morning shadow。固定输入在 Cobra-ion Python 3.12.3 重跑两次 artifact/semantic hash 一致；本地/Cobra 同一归档均为 `332 passed`、`compileall` PASS。真实结果保持 Q2 `coverage=1.0` 但 `STALE`，auction `PARTIAL/FACT_ONLY/OBSERVE`，reference data `UNAVAILABLE`；这不是 engine-next 替代证明。详见 `docs/evidence/morning_vertical_slice_shadow_20260914.md`。

- [VERIFIED] 2026-09-14 Gate B 首条事实迁移为 `AnchorDeltaFactV1`（最终 Core commit `697b6ba`）：只迁移旧生产纯函数的逐股 0920→0924、0924→0925 anchor delta。Cobra-ion 同一真实 TD 输入与 `engine_next@e272842` 逐字段 canonical JSON exact match；当前日 price 缺失时两边均 fail-closed 为 `unavailable`。该事实轮子不包含板块评分、策略阈值或报告 effect，不能解释为 AuctionStrategy 已迁移。最终本地/Cobra 套件 `351 passed`。详见 `docs/evidence/gate_b_anchor_delta_20260914.md`。

- [VERIFIED] 2026-09-14 cobra-ion 真实只读 readiness 复核：`cache:hot_plates:2026-09-14` 为 50 行 hash、`cache:yest_limit_pool:2026-09-11` 为 40 行 hash，扫描与 HLEN 一致；两者 metadata 均缺 `schema_version/available_at_ms/field_units`，core 分别保持 `UNAVAILABLE(available_at_unknown)`，昨日涨停池另保留 `turnover_unit_unknown`。同次 Q2 读取 5220/5220、coverage=1.0，但在 60s freshness policy 下 5220 条均为 `STALE/BEST_EFFORT_STALE`，不能解释为 fresh。所有命令仅 `SMEMBERS/HGETALL/TYPE/HLEN/HSCAN/GET`，未写 Redis/TD、未改服务；完整 hash/证据见 `docs/evidence/reference_data_readiness_20260914.md`。
- [VERIFIED] 2026-09-14 M0 current-release 启动/动作链只读审计：Cobra 部署路径为 `releases/20260903_e272842`（无 Git 元数据），`engine-next`/`t1-v2-live` 均 active 且零重启；已记录 systemd 入口、08:30/09:00、09:20/09:24/09:25/09:26/09:32 节点、getter/action 读写边界及 source/runtime 证据。当前 Core 只读 Q2 可运行，但启动协调器尚未实现；`recover_auction_anchor`、hot/yest fetch、mapping loader、market summary rebuild 均可能写入或触发外部 I/O，不能直接接入 Core。详见 `docs/evidence/m0_startup_flow_audit_20260914.md`。
- [VERIFIED] 2026-09-14 Core 仅补充纯启动/重启矩阵测试：复用 `SessionPlanV1` 与 `SessionTimerV1` 计算 Core-owned `AUCTION_0926`/`OPENING_0932` 的正常与 `RECOVERY_CATCHUP` due nodes；09:20/09:24/09:25 source freeze 仍由 t1-v2 负责。非交易日、跨日期、重复/未知完成身份均 fail-closed。该测试不实现 StartupReadiness、scheduler、持久化或跨重启 exactly-once。详见 `docs/evidence/m1_startup_restart_matrix_20260914.md`。
- [VERIFIED] 2026-09-14 `ad098c5` 检查点的 Cobra 精确归档校验已修正一次归档布局错误：`git archive` 本身保留根路径，不能额外使用 `--strip-components=1`；在全新目录按原路径展开后，Cobra Python 3.12.3 通过 `322 passed`、`compileall`，归档 SHA 为 `e05e7ae53555f0259fcf1294a377871f756b654e5b382450f741679346d64ec9`。详见 `docs/evidence/cobra_exact_verification_20260914_current.md`。
- [VERIFIED] 2026-09-14 当前文档收口 HEAD `b7ae956` 也已在 Cobra Python 3.12.3 的全新目录按原路径展开并通过 `322 passed`、`compileall`；归档 SHA 为 `c9874994b9bc991de2ddea9208943496054896504122a393156a7d5adf26e4c5`。该验证仍是隔离测试，不代表 Core 已部署或替换 `engine-next`。

## 0. Current execution status (2026-09-13)

### 2026-09-14 current verification override

- [VERIFIED] 2026-09-14 交易日真实生产链只读旁路：`engine-next` PID 4022407 与 `t1-v2-live` PID 2878024 均 active、NRestarts=0；未新增 Rabbit consumer、未改变 ACK、未写 Redis/TD、未发送通知。真实 capture 副本已保存到 `tmp/capture-20260914/`，关键 0920/0925/anchor 文件与远端 SHA-256 一致。
- [VERIFIED] 2026-09-14 capture required slot `auction_0924` 在 09:24:05 捕获时为空；后续 Redis/TD 虽出现 0924 数据，也不能回填早先空槽位。本次 ground truth 重新计算为 `PARTIAL`，不得信任 manifest 中矛盾的 `formal_ground_truth=true`。
- [VERIFIED] 2026-09-14 真实 Q2 `q2_093210.jsonl` 为 5220/5220、coverage `1.0`，但 source-time range 为 2026-09-14 00:00:00 至 09:31:14，10 秒 freshness policy 下全部 `STALE/BEST_EFFORT_STALE`；捕获文件经过 Q2 Adapter + in-memory Engine 重复运行，Probe hash 一致。直接 Redis 探针在约 09:49 观察时同样为 5220/5220 但全部 stale。
- [VERIFIED] 2026-09-14 cobra-ion 只读 TD `daily_kline` 为日历派生的 2026-09-11，3 个 symbol 均有行，但 `available_at` 未知，`PreviousDayStatsFunction` 按合同返回 `UNAVAILABLE`，未把查询时间冒充历史可见时间。
- [VERIFIED] 2026-09-14 只读 TD `stock_tick_v2` 在 09:24:50–09:30:00 选定 3 个 symbol 返回 11 行；已保留五档可见性、价格/量额存在性和 source timestamp，未推断同毫秒真实顺序。真实 TD 竞价投影的 600519 0920/0924/0925 shadow 保持 `PARTIAL/FACT_ONLY/OBSERVE`。
- [VERIFIED] 新增 `examples/run_production_chain_shadow.py`：从已捕获真实文件生成六层 `production_chain_matrix.csv`、tick morphology 证据和 `audit_summary.json`，并以当前 Core Q2 Adapter/Engine 重复计算验证确定性；工具不连接生产服务、不执行修复、不写 Redis/TD。另可从真实 TD `auction_snapshot_v2` 源行重算 AuctionFactShadow，但不接受预计算结果自证。
- [VERIFIED] 当前只读生产链审计工具的可执行代码 commit 为 `cb1ea9d863ed6340b15e760e2dadc041ba74e07a`；cobra-ion Python 3.12.3 正式运行时执行 `320 passed`、`compileall` 通过，真实 capture/TD 样本生成的六类审计产物字节级 SHA-256 与本地兼容检查一致。Windows 当前仅有 Python 3.9.13，因 `pyproject.toml` 要求 `>=3.12`，其结果只作 informational compatibility check，不冒充同运行时验收。默认摘要将 `AuctionState` 降为 `OBSERVED`、存储投影降为 `WARN`，并将 `engine_core_q2_path=PASS` 与完整竞价 Shadow `PARTIAL` 分开；带真实 TD 源行时 `engine_core_auction_fact=OBSERVED`，仍不宣称 Engine-connected。此前的 `9392f1e`、`e106e12`、`0b6021c` 及更早测试/commit 记录均为历史证据，不代表当前代码身份；详见 `docs/production_chain_shadow_20260914.md`。
- [VERIFIED] Cobra-ion 2026-09-14 开盘前真实 Redis 只读探针连接成功，但 `q2:active:20260914` 为空，结果为 `MISSING/EMPTY_UNIVERSE`、coverage `0.0`；两次同一观察 Engine hash 一致。该结果只证明真实连接和 fail-closed，不证明 live Q2 正向覆盖。
- [OBSERVED] 2026-09-14 ground-truth capture 进程 `PID=4014185` 已启动并等待 09:20/09:24/09:25 采集点，当前尚无交易时段 artifact。`engine-next` 与 `t1-v2-live` 保持 active，Cobra 根分区约 83% 使用率、约 3.1GB 可用。
- [OBSERVED] Cobra-ion 既有 `t1_v2.log` 在 2026-09-11 09:19–09:25 持续记录 batches/source_in/ack/ticks/last_ts_ms，证明运行计数连续；日志没有 batch_id、`emit_a25` 或 writer 顺序，因此 `FINAL_TICK_BATCH_MEMBERSHIP` 仍 UNKNOWN。详见 `docs/evidence/t1_runtime_progress_20260911.md`。
- [VERIFIED] `DeterministicEngine._registered_evaluation_ids` 已改为有界 session ledger（默认 65536）；不驱逐已注册身份，达到上限时 fail-closed，避免终态 tombstone 淘汰后 evaluation 复活。Cobra-ion Python 3.12.3 对 commit `3d870ee` 通过 `375 passed`、`compileall`；跨进程/跨重启 durable identity 仍延期，不得解释为 replacement-ready。详见 `docs/evidence/engine_registration_bound_20260914.md`。

- [VERIFIED] 可执行 Core 代码对象为 `ed3547c5799e6b72dcdcc79f1f13d500616ac0fa`；本地 Windows 与 cobra-ion Python 3.12.3 临时归档均通过 `306 passed`、`compileall`。当前分支后续提交仅补充审计/证据文档，未改变 `src/` 或测试语义。
- [VERIFIED] 2026-09-13 对提交 `bc2b2c10c77a5ae0e1719a5b083d7bc426f401d6`（后续仅有文档提交）在 cobra-ion Python 3.12.3 临时目录重跑完整套件：`306 passed`、`compileall` PASS；同次只读真实 TD 竞价/昨日数据和既有第三方连接探针均执行成功，证据见 `docs/evidence/real_provider_cross_source_audit_20260913.md`。周日 Redis 没有 `q2:active:*`，不宣称 live Q2 可用。当前可执行代码提交为 `2375e6be8ab10a2d380597d60a38b9e5272d66f5`，之后提交仍仅补充审计文档。
- [VERIFIED] 旧 `web.services.tdengine_service.TDengineService` 初始化路径包含建库/建表检查，不能直接作为 Core 只读 Provider；当前 `TDPreviousDayStatsProvider` 只接收沿旧表/日期语义抽取的只读 callable，避免把 legacy 初始化副作用带入 Core。该边界说明已补入 `docs/evidence/legacy_connectivity_inventory_20260909.md`。
- [VERIFIED] 真实只读 TD 竞价影子已重建 600519 的 0920/0924/0925 三锚点：0920→0924 为 `PARTIAL`、0924→0925 为 `READY`，输出保持 `FACT_ONLY/OBSERVE`；Redis 同日期投影无可比较行，因此不得宣称 Redis/TD 等价。
- [VERIFIED] 真实只读 Redis opening probe 在空 `q2:active:20260910` 时输出 `MISSING/EMPTY_UNIVERSE`、coverage `0.0`、freshness `MISSING`；这证明缺失状态不再被误报为 `FRESH`，不证明历史 live coverage。
- [VERIFIED] 真实只读 TD `daily_kline` 为日历派生的 2026-09-09 返回 3 行，但因历史 `available_at` 未知，`PreviousDayStatsFunction` 正确输出 `UNAVAILABLE`；查询时刻仅作 `observed_at` 审计。
- [VERIFIED] Cobra `engine-next` 与 `t1-v2-live` 当前 active、零重启；`engine_core` 尚未部署为生产服务。根分区约 83% 使用率、可用约 3.1GB；本轮仅使用独立 `/tmp` 验证目录并清理。
- [OBSERVED] 2026-09-24 Phase A 只读源合同审计已完成为 `PARTIAL`：当前 exact release 的 Rabbit `DataBatch` 只有 `batch_id/records/sent_at`，没有每 tick arrival、delivery sequence 或 completion/watermark；TD reader 每次查询一个 3 秒片但当前实现按同 `tss` 分组发出多个 batch，因此尚不能宣称 Rabbit delivery 等价。该轮未消费 Rabbit、未写 Redis/TD、未重启服务；证据见 `/home/exedev/validation/td-rabbit-phase-a-20260924/phase_a_report.md`。进入 Phase B 前，根分区 `100%`（约 108MB 可用）和 `engine-next` `activating/auto-restart`（`NRestarts=194`）必须由运维单独处理并复核。
- [OBSERVED] 2026-09-24 Phase B bounded sliced-read：Core runner 已改为每个 `[start,end)` 3 秒片单独 `SELECT`，当前片提交后释放，再查询下一片；真实 2026-09-18 09:25:00–09:25:06 两片返回 6041/6041 行、5171 symbols、0 invalid，VirtualClock 到 09:25:06，Redis/TD/Rabbit/effect 副作用为 0。完整 500 片、t1-v2 Q2 同源计算、Rabbit delivery 等价仍未验证。证据见 `/home/exedev/validation/td-rabbit-phase-b-slice-20260924T012653+0800/phase_b_report.md`。
- [OBSERVED] 2026-09-24 Phase B 完整真实 sliced-read：2026-09-18 09:15–09:40 共 500 个 3 秒片、500 次 TD SELECT、1,224,811 行、98 个空片、402 个 PARTIAL、0 invalid；每片提交后释放，500 个 signal/reducer revision，VirtualClock 到 09:40，副作用为 NONE。结果为 sliced supply/function `PASS`、性能 `PASS_WITH_WARN`（约 545.7 秒）；未接 t1-v2 Q2，未证明 Rabbit delivery/arrival 或历史 available_at。证据见 `/home/exedev/validation/td-rabbit-phase-b-full-20260924T012832+0800/phase_b_report.md`。

## 1. Market & Auction Knowledge

- [OBSERVED] 2026-09-24 对 2026-09-18/09-23 真实 TD `stock_tick_v2` 与 0925 `auction_snapshot_v2` 只读复核：09:25 前样本第五档未展开，09:25 后逐股展开存在 0–4 秒差异；09-18 的单侧第五档样本含 9 只快照涨跌停与 3 只普通状态，故单侧形态可作为结束盘口候选，不等于涨跌停结论。09-18 最新候选覆盖 5171/5221，快照价格非 NULL 的 4408 只逐股价格一致；763 只快照价格 NULL 与派生金额差异仍待生产计算链复核。详细查询边界、限制及分阶段目标见 `docs/work/plans/TD_RABBIT_GLOBAL_3S_REPLAY.md`；该事件时间核对不证明 Rabbit arrival 或 live 09:25:06 可见性。

- [UNKNOWN] Q2 generation 是否是旧生产链真实提供的全局一致版本，待 Gate K 证实。
- [OBSERVED] 旧 Q2 读取使用 q2:active:{trade_date} 与 q2:{symbol}；px/pc 为 milli 价格字段，其余数量单位必须继续审计。
- [INFERRED] Q2 是 Redis 中各股票最近状态的投影集合，不应默认解释为同一市场时刻的全市场快照。
- [VERIFIED] 2026-09-04 对 cobra-ion 的只读 Probe 可通过既有 server venv 访问 Redis Q2；当时最新可用 cohort 为 `q2:active:20260903`，共 5217 个 symbol。
- [OBSERVED] 2026-09-04 读取 `q2:active:20260904` 时覆盖完整；较早的 `q2:active:20260903` 中大多数记录的 source `ts` 已跨到 2026-09-04，active cohort 不能视为不可变历史快照。
- [OBSERVED] Q2 `ts` 与 cobra-ion 上同一时段 `stock_tick_v2.ts` 对齐，当前 canonical 名称为 `source_record_time_ms`；可以用于 freshness 和 trade-date sanity，但不能宣称为交易所逐笔时间或 Rabbit arrival time。上游供应商对该时间的更细定义仍 UNKNOWN。
- [VERIFIED] `C/t1_v2` producer 维护 `amt` 为累计元、`vol` 为累计手（board lots），`amt2m/amt5m` 为累计金额差；Redis/TD 写入保持这些整数单位。旧注释中的 shares 表述不作为新契约依据。
- [VERIFIED] 2026-09-09 真实 Q2 量纲交叉验证进一步关闭 `vol` 单位：`000001/300750/600519` 的 `amt/(vol*100)` 与当前价格比约为 `1.0015/1.0005/1.0036`，若按 shares 解释则约为当前价格 100 倍。该结论不自动扩展到未进入当前 Wheel 的 `iv`。
- [VERIFIED] cobra-ion 当前 `C/t1_v2` 竞价计算将 `br/ar` 定义为一级价格×二档手数换算的元金额，`am` 为竞价成交金额；它们是派生盘口/成交代理，不是真实净流入。
- [OBSERVED] Q2 producer 写入字段包括 `px/pc/amt/vol/iv/ia/ln/ts/ph/ls/mx/mn/spd1m/amt2m/amt5m/vec3m/vec5m` 以及竞价字段 `a20/a24/a25/am/br/ar` 和 `mk`；只有当前 Wheel 使用的核心字段才冻结到 canonical model。

## 2. Data Contracts

- [VERIFIED] 当前行情、盘口、累计成交和 Q2 freshness 属于实时状态，不应通过查询型数据函数读取。
- [VERIFIED] 历史日线、昨日数据、主题成分、历史 Tick 和参考价格属于查询型数据。
- [VERIFIED] Missing != Zero。
- [VERIFIED] fallback source != fallback semantic。
- [VERIFIED] 已验证连接方式优先复用；当前 engine_core 只抽取薄边界，不重新建设 Redis/TD/网络访问层级。
- [VERIFIED] `TemporalDataGuard` 只使用 `available_at_ms` 判断 knowledge cutoff；`available_at_ms` 未知或晚于 cutoff 的 READY/PARTIAL 数据一律 UNAVAILABLE。`observed_at_ms` 仅用于审计、provenance 和 submission identity，不能替代 available_at。
- [VERIFIED] `DataResult.content_hash` 在语义 payload deep-freeze 后派生，调用方不能手填；`FrozenDataBundle` 同时提供排除提交上下文的 semantic `content_hash` 和包含 evaluation/cutoff/status/observed/available 的 `submission_hash`。
- [VERIFIED] 正式 hash 合同固定为 `SemanticHashV1`、`EvidenceHashV1`、`SubmissionHashV1`；Probe trace 和验证证据必须记录合同版本。
- [VERIFIED] `TradingCalendarSnapshotV1` 是当前日期 authority：BaoStock 只读探查生成离线快照，运行时不联网；declared coverage 与 source guard coverage 分离，快照 semantic hash 与 evidence hash 分离。当前真实 BaoStock fixture 在 2026-12-31 右边界没有 2027 successor guard，`next_trade_day` 对该边界 fail closed，不能用合成日期补齐。
- [VERIFIED] `PreviousDayStatsFunction` 只接受交易日请求，并由版本化 CalendarSnapshot 唯一派生 `previous_trade_date`；调用方不能通过 DataContext 注入日期。
- [VERIFIED] `ReadyDataStore` 是最小进程内 readiness 字典，按 function/date/symbol scope/content hash 保存 READY `DataResult`，读取时重新经过 `TemporalDataGuard`；它不是 DataCatalog、Registry 或持久化 checkpoint。

## 3. Runtime Timeline

- [VERIFIED] 当前已验证的输入是 Q2 projection snapshot fixture/live adapter 和 fixture fact slice。
- [VERIFIED] 最小 Q2Frame + VirtualClock replay 已实现：严格校验 `Q2FrameV1` 版本、连续 `seq_no` 和不倒退 `logical_ts_ms`，逐帧生成已有 `MARKET_UPDATE`，不接管 Rabbit 或外部写入。
- [VERIFIED] 所有窗口使用半开区间 [start_inclusive, end_exclusive)。
- [VERIFIED] Timer 与行情输入分离。
- [VERIFIED] 重启跨过节点时使用 RECOVERY_CATCHUP，不伪装为正常准时执行。
- [VERIFIED] `DeterministicEngine` 在入队时冻结 signal payload；相同 `signal_id` 的相同内容在有界内存幂等窗口内幂等，冲突内容拒绝。MARKET_UPDATE/PULSE/TIMER 不得倒退 market frontier，旧 evaluation 的 `DATA_READY` 仍可使用原冻结 Snapshot 完成评估；持久化幂等留待 journal/checkpoint 阶段。
- [VERIFIED] `RECOVERY_CATCHUP` 关闭窗口时保留 `origin=RECOVERY_CATCHUP`，窗口 `finality` 仍为 FINAL。
- [VERIFIED] Engine Integration correctness gates passed for the tested scope: same-time ordering, DATA_READY ownership/isolation, PARTIAL propagation, old-evaluation isolation, bounded retained output history, duplicate/conflicting signal handling and same-time causal generation ordering. Evaluation registration is now separately bounded and fail-closed per session; cross-process durable identity remains deferred.
- [VERIFIED] 一个 Engine session 内 evaluation_id 只能注册一次；终态不会重新进入 pending。tombstone 仅保留有界近期分类，驱逐后仍 fail-closed 为 UNKNOWN。
- [HISTORICAL] 提交 `4e16150` 曾移除旧的 `evaluation_registration_limit=4096` 人工硬失败；该行为已由 `3d870ee` 修正为默认 65536 的有界、达到上限即 fail-closed 合同。历史 4097 次长会话测试不再代表当前无界语义；跨 session/跨重启持久化与轮换仍未实现。
- [VERIFIED] Foundation 600519 Segment A/B/Comparison hashes remain identical when composed through Engine; current Engine is only an orchestration boundary and does not alter fact-wheel semantics.
- [VERIFIED] TD Event-Time Replay 最小适配器按事件时间、代码和保留原始字段内容 hash 稳定排序，按三秒半开 `EVENT_SLICE` 保留逐条 tick，并逐事件提交同一个 Engine；缺少 symbol 时保持 PARTIAL。

## 4. System Capabilities & Fact Authority

- [VERIFIED] 旧 RabbitMQ -> t1_v2 -> TD/Redis -> ACK 链路属于外部成熟生产链，engine_core 首期不接管。
- [VERIFIED] Redis Q2 是运行时投影，不是历史事实权威。
- [UNKNOWN] TD 生产版本、重复写语义和历史输入排序能力待 Gate K 验证。
- [VERIFIED] cobra-ion 上 TD `market_data1.stock_tick_v2` 可由既有 taos 客户端只读访问；2026-09-03 09:20-09:24 查询返回 82183 行，查询排序为事件时间/代码顺序，不代表 Rabbit arrival order。
- [VERIFIED] cobra-ion 上 `auction_snapshot_v2` 存在 2026-09-03 的 09:20:03 与 09:24:10 真实快照；600519 的匹配金额、resting bid/ask 与价格已固化为只读证据，可用于第一条 Segment A/B Golden fixture。
- [VERIFIED] 2026-09-10 在 cobra-ion 通过既有 `taos` 客户端对 2026-09-09/600519 的 0920/0924/0925 `auction_snapshot_v2` 执行只读事实旁路；业务锚点与 source record time 分离，Segment/Comparison 输出保持 `FACT_ONLY/PARTIAL`，不产生策略结论或外部副作用。
- [VERIFIED] 2026-09-10 对 `000001/000002/600519` 的 Redis auction projection 与 TD `auction_snapshot_v2` 进行了字段受限交叉验真：可比较的 amount/match 与 bid/rest_bid 全部 MATCH，快照 `meta.ts` 与 TD `ts` 精确对齐；Redis ask 字段当前不可比时保持 `NOT_COMPARABLE`。
- [VERIFIED] 2026-09-10 真实 Redis `market:auction:{date}:{0920,0924,0925}` Top-200 投影可直接经 source-specific normalization 进入 `engine_core` Segment/Comparison；600519 的价格、竞价金额和买方金额变化稳定复现，Redis 缺失的 ask 字段保持 `None/UNAVAILABLE`，结果固定为 `FACT_ONLY/PARTIAL`。
- [VERIFIED] 2026-09-13 以 Cobra 生产审计目录中真实捕获的 `2026-09-07` Redis 0920/0925 文件重跑旧窄读取器：两标签各 200 行、600519/300308/688825 六行选中样本、重复 `(tag,symbol)=0`、Guard 写入 `0`。该证据证明非空 captured projection 可安全只读读取；由于没有 0924 且每标签仅 Top-200，不宣称相邻段、全市场快照或 live Redis 保留能力。详见 `docs/evidence/engine_next_auction_loader_real_capture_20260907.md`。
- [UNKNOWN] cobra-ion `daily_kline.volume` 的零值语义；Probe 样本为 0，不能直接当作 verified zero。
- [VERIFIED] CurrentMarketState 只保存当前可观测数据、轻量 projection 和窗口原始累计状态。
- [VERIFIED] 2026-09-04 在 cobra-ion 只读 Redis Q2 子集（64 symbols）已通过当前内存 Engine 完成 `MARKET_UPDATE -> TIMER -> EngineSnapshot -> ProbeStrategy`；该次显式 freshness policy 下 1 条记录 stale，因此 projection 为 PARTIAL，不代表生产默认 freshness。
- [VERIFIED] 首个 SegmentFrame 事实切片仅支持 SYMBOL 范围；其他范围显式返回 UNAVAILABLE，不伪装成聚合结果。
- [VERIFIED] SegmentFrame 的 Price/Volume/OrderBook/Breadth/Theme 各自维护状态；未知累计量语义不计算 delta，返回 UNAVAILABLE。
- [VERIFIED] directional_pressure 仅是 Q2 盘口字段差值代理，不得命名为真实资金净流入。
- [VERIFIED] 基础轮子可脱离 Engine 单独运行：Contract、Q2、Window、TemporalDataGuard、SegmentFrame、相邻段比较、昨日数据行归一化和真实 600519 竞价段 fixture 均有单项测试。
- [VERIFIED] Gate B 已澄清 09:25 的两层边界：cobra-ion t1-v2 在 `09:25:06` 通过 settling barrier 形成源 A25；同一发布包 Python runtime 在 `09:25:10` 前保持等待、之后才发出正式消费事件。二者分别是 source snapshot gate 与 legacy consumer gate；engine_core 不在本阶段自行合并。
- [VERIFIED] 当前真实 600519 竞价事实只纳入 `price_milli`、`auction_amount_yuan`、`auction_bid_amount_yuan`、`auction_ask_amount_yuan`；Segment A `[09:15,09:20)` 为 PARTIAL，Segment B `[09:20,09:24)` 为 READY，主题/市场宽度不进入该最小案例。
- [VERIFIED] 竞价事实比较的最小可迁移对象是 `P/M/RB/RA` 的段间变化；它属于 Fact，不等同于 `turn_strong`、`BUY` 或其他策略结论。
- [VERIFIED] `AuctionFactShadow` 只对同一标的相邻 Segment 输出 P/M/RB/RA/pressure 端点变化和事实比较标签，固定为 `FACT_ONLY/OBSERVE`；它不迁移旧系统的买盘阈值、转强/转弱、撤单或波动策略。
- [VERIFIED] 2026-09-13 Gate B 在 cobra-ion 对真实 TD `600519` 的 0920/0924/0925 三锚点执行两次只读 shadow：Segment、Comparison、semantic/evidence hash 完全一致，结果保持 `PARTIAL/FACT_ONLY/OBSERVE`；运行只发出 TD `SELECT`，不涉及 Redis/TD 写入、Rabbit、repair、通知或策略 effect。详见 `docs/evidence/gate_b_fact_shadow_20260913.md`。
- [VERIFIED] 2026-09-13 23:16 CST 使用当前仓库归档 `20fbe959d041d7028d4f6f28847fc9109fb79138` 在 cobra-ion 生产共享 Python 3.12.3 上再次执行真实 TD `auction_snapshot_v2` 只读 shadow 两次；两次 semantic/evidence hash 一致，0920 价格缺失保持 `PARTIAL/FACT_ONLY`，没有把投影行误报成完整策略输入。最新 artifact SHA 为 `e7a06126d3d9d89e5aeb66f6400771363d5a21297341ac2c111c55126d31c7d0` 与 `a9977c6fd994474bef5356bc4f0b7d7ddf01b2a35c0a152090e3d2f9cdc2ba41`，详见 `docs/evidence/real_td_auction_shadow_20260913_2316.md`。
- [VERIFIED] 2026-09-13 23:29 CST 当前提交 `12045dd` 的完整离线套件在本地与 cobra-ion 生产共享 Python 3.12.3 临时归档中均为 `306 passed`，两端 `compileall` 通过且未触碰生产服务或数据；详见 `docs/evidence/cobra_exact_verification_20260913_2329.md`。
- [OBSERVED] 2026-09-13 对 Cobra 当前 `engine_next` release `e272842c8f490f55a1b017badb71e71904ce008e` 的实际竞价 consumer 调用和 `auction_bucket_concentrated/breadth/fade` 分支阈值完成只读源审计；这只证明调用路径与源码阈值存在，不证明实盘可达、单位/生命周期或 legacy consumer oracle，继续禁止迁移正式策略。详见 `docs/evidence/legacy_auction_consumer_active_path_20260913.md`。
- [VERIFIED] 2026-09-13 以当前 core commit `c9912a5` 重跑 Cobra 真实 TD 600519 竞价影子：0920→0924 为 PARTIAL（0920 price 缺失），0924→0925 为 READY，shadow 仍为 `PARTIAL/FACT_ONLY/OBSERVE`；price/amount/rest bid/rest ask/pressure 的端点变化和 source record time 均保留，artifact SHA-256 `99646FD66E61A4AE13CA72302967D18627B8E5F246D23BBA4B0D71BA993EE350`，详见 `docs/evidence/real_td_auction_shadow_20260910_current_commit.md`。
- [VERIFIED] 600519 的 09:20→09:24 相邻竞价事实已通过独立 source-formula 差异测试：`P_delta=-2,060` milli、`M_delta=4,407,516` yuan、压力由 `-129,960` 变为 `648,770`（压力差 `778,730`）；该测试只验证事实轮子，不验证策略阈值。
- [UNKNOWN] 旧系统中分散出现的 `bid_amount > ask_amount * 1.5`、撤单和波动阈值尚未完成当前生产路径、单位、consumer 和状态生命周期的闭环验证，不得直接迁移为正式策略。
- [OBSERVED] 2026-09-10 生产 `t1-v2-live.service` 实际入口为 `C/t1_v2/main.cpp → RuntimeLoop`；旧 `C/analysis.cpp`/`C/t1.cpp` 中的 `bid_amount > ask_amount * 1.5` 不在已确认的活动 t1_v2 入口内，不能充当当前 live strategy oracle。
- [VERIFIED] 当前基础轮子可在 cobra-ion 的 Python 3.12.3 server venv 临时验证副本中运行；这不是生产部署。
- [VERIFIED] `normalize_previous_day_stats_rows` 是旧日线访问结果的薄纯边界：严格校验六位代码、保留显式零值、拒绝缺失核心字段/重复代码，并输出稳定排序的昨日统计映射；空结果经 Provider 包装后为 MISSING。
- [VERIFIED] Calendar snapshot 的 `completion_cutoff_time` 是调用侧数据完成策略，不是日历 source fact；naive datetime、非交易日请求和超出覆盖范围均 fail closed。
- [VERIFIED] `MinuteWindowTracker` 是独立的分钟窗口轮子：按显式 source epoch 时间和 Asia/Shanghai 分钟桶保存有界累计价格/金额点，1 分钟价格变化要求相邻分钟，2 分钟金额沿旧实现使用前两分钟内最早可用参考点；缺参考或累计值回退不伪造增量，不使用系统当前时间。
- [VERIFIED] `SessionPlanV1` 将“是否交易日”和“交易日内属于哪个阶段”分开：`TradingCalendarSnapshot` 先确认指定日期可交易，计划再用显式 Asia/Shanghai 时区和全天连续半开区间分类；周末/节假日不再因墙钟时刻被误判为 AUCTION/INTRADAY，15:00 明确属于 POSTMARKET。
- [VERIFIED] Engine 可选择 `SessionPlanV1` 作为唯一 phase authority：MARKET_UPDATE 按自身 logical time 记录观察阶段，TIMER/PULSE/RECOVERY 按触发 logical time 冻结阶段；09:24 行情后即使没有新行情，09:30 Timer 仍产生 INTRADAY Snapshot，且不会篡改上一行情观察的 AUCTION phase。配置 SessionPlan 时禁止同时注入非 UNKNOWN 静态 phase，跨计划交易日的信号 fail closed。
- [VERIFIED] `SessionTimerV1` 是无时钟、无持久化的到期计算轮子：显式区分 business scheduled time 与 actual fired time，通过调用方提供的 fired identity 保证一次性，并用 NORMAL/RECOVERY_CATCHUP 标记正常跨越与重启补发；t1-v2 的 09:20:03/09:24:10/09:25:06 source freeze gate 不属于该 Timer 合同。
- [VERIFIED] `EvaluationPlanV1` 只以普通不可变数据描述 trigger 对应的 DataFunction、FactFunction 和 Strategy 名称及固定顺序；它不执行 callable、不包含条件跳转、DAG、retry、fallback 或并发编排。
- [VERIFIED] Engine 对 `EvaluationPlanV1` 的首个接入边界只兑现当前真实能力：plan 以 exact trigger 提供固定 DataRequirement 顺序，并且必须声明 Engine 已绑定的唯一 Strategy；signal payload 不得覆盖 requirements。当前 Engine 尚无 FactFunction executor，因此非空 `fact_functions` 会在构造时 fail closed，绝不静默忽略；plan/node hash 已绑定 evaluation identity。
- [VERIFIED] Q2 rolling fields `spd1m/amt2m/amt5m/vec3m/vec5m` 已进入显式 canonical contract：速度/向量为整数 basis points，金额窗口为整数 yuan；当前生产 `C/t1_v2` 负责计算，`engine_next` opening consumer 实际读取这些字段。它们是窗口事实，不是强弱或资金流结论。
- [VERIFIED] cobra-ion 上 `TDPreviousDayStatsProvider` 已通过既有 taos 只读路径取得 2026-09-03 的 3 行 `daily_kline`；因没有历史 `available_at` 证据，`PreviousDayStatsFunction` 按规则返回 UNAVAILABLE，而不是把查询时刻冒充可用时刻。
- [VERIFIED] 2026-09-10 09:08 在 cobra-ion 以生产 Python 3.12 `taos` 客户端通过薄 `TDPreviousDayStatsProvider` 读取 `market_data1.daily_kline` 的 2026-09-08 三行真实数据；请求交易日为 2026-09-09，上一交易日由日历唯一派生，三只标的全部返回，但因 `available_at` 未知按合同返回 `UNAVAILABLE`，无任何写入。
- [VERIFIED] TD 昨日数据没有历史 `available_at_ms` 证据时，无论首次查询时刻还是节点前预取，Runtime/Replay 均按 UNKNOWN availability 返回 UNAVAILABLE；只有具备 verified `available_at_ms <= knowledge_as_of_ms` 的结果才可进入 FrozenDataBundle。`observed_at_ms` 仅保留为审计和 submission identity。
- [VERIFIED] cobra-ion live Q2 + TD shadow path completed without writes: Q2 5217/5217 coverage with 10 stale symbols, TD previous-day result UNAVAILABLE due unknown availability, FrozenDataBundle completeness 0.0, SegmentFrame PARTIAL with price/pressure READY, and Probe trace preserved PARTIAL.
- [OBSERVED] 2026-09-09 对生产 Redis Q2 的多次只读探针均返回 5218/5218 coverage，但 newest source lag 从约 193 秒扩大到 471 秒，全部记录在显式 120s/300s freshness policy 下为 STALE；生产 engine_next 同时记录 `live_quote_ready=False`。coverage 不能替代 freshness。
- [VERIFIED] 2026-09-09 cobra-ion 真实连接探针确认 BaoStock、开盘啦三类接口、问财和 THS 均可连接；只有 BaoStock 日线同时闭合请求日期与响应日期。其他源当前只获得 connectivity/observed 证据，不能作为历史 replay `available_at` authority。
- [VERIFIED] 2026-09-13 用当前 core commit `648b07e` 在 Cobra 生产共享 Python 3.12 环境重跑真实参考源探针：6/6 connector connection PASS；仅 BaoStock `fetch_daily_kline(2026-09-10)` 同时满足请求/返回日期闭环，其余 Kaipan/THS/问财保持 OBSERVED，不能进入历史 runtime/replay。artifact SHA-256 `7DBD403888ADC9BEAA07E6E18B54A15661D0EC61E43BB4F532A5B02D84C0E591`，详见 `docs/evidence/real_reference_probe_20260910_current_commit.md`。
- [VERIFIED] 2026-09-09 生产只读 TD 查询取得 `auction_snapshot_v2` 的 0925 数据 5217 行；`daily_kline` schema 不包含发布时间或入库时间，因此它本身不能证明 historical `available_at`。
- [OBSERVED] 生产 t1-v2 与 Rabbit/Redis/TD TCP 均已连接且内置 `--self-test` 通过，但 `logging.file_path/enable_file_log` 当前未接入长期运行日志，正常运行时无法读取 batch/decode/ACK/commit counters。该可观测性缺口阻止定位 Q2 延迟首次发生的层级。
- [VERIFIED] 已在独立分支 `codex/fix-t1-live-observability` 提交 `9fd4a42b3f3944235da89e1ae2278ea93cff193c`，仅增加周期 batch/source/ACK/Redis/TD 计数、pipeline/commit/ACK 耗时和 wall lag；cobra-ion 完整生产依赖候选构建及 self-test 通过。该候选尚未替换生产二进制，不能作为生产根因证据。
- [VERIFIED] 2026-09-09 14:13 的 cross-source 只读对齐显示 TD 最新 Tick 为 14:01:15、Redis Q2 最新为 14:01:39，两者共同落后墙钟约 12 分钟；AMQP passive declare 同时显示单 consumer、队列 backlog `2457 -> 2469`。因此当前 freshness first divergence 在 Redis/TD writer 分叉之前，且 Rabbit 消费吞吐未追上生产。
- [OBSERVED] 2026-09-09 的 Redis 0920/0924/0925 仅为 `meta/summary/top_amount` 投影；Anchor 有 5183 个 symbol，但逐股只有 `change_pct/amount/bid_amount/tag/source`，不含完整 P/M/RB/RA。它不能冒充 TD `auction_snapshot_v2` 的全字段 authority，只能比较 shared fields。
- [OBSERVED] 生产 `engine_next.runtime.intraday_data_hub.load_auction_snapshots()` 只读取三个 Redis Top-200 投影并返回约 600 行；其 `IntradayFetchResult.redis_keys_written` 字段会列出读取过的 key，实际本次调用无写入。`recover_auction_anchor()` 是另一条可能执行 Redis 回写的路径，engine_core 旁路不得调用。
- [OBSERVED] 生产 engine_next commit 自带测试显式运行结果为 289 PASS / 32 FAIL；release 文件与 commit 在 CRLF 归一化后相同，失败源于 commit 内测试/实现漂移、漏打 fixture 和乱码断言，不能作为全绿发布门禁。
- [OBSERVED] 2026-09-10 在 cobra-ion 对生产 `engine_next` 的 `IntradayContextBuilder` 执行少量标的只读 guard 审计：snapshot/auction/session-fact 读取成功且本次无 Redis/TD/网络写入；但 builder 默认路径包含 hot-rank 缓存、session-fact 写入、SectorFlowTracker 写入、F10 fallback 和 auction anchor recovery 等潜在副作用，不能直接当作 engine_core 的只读 Provider。
- [VERIFIED] 2026-09-13 对当前 Cobra release `e272842c8f490f55a1b017badb71e71904ce008e` 完成 provider→writer→reader 只读审计：KaipanConnector 复用 `StockAnalyzer`/pykaipan，IntradayDataHub 负责 hot_plates/hot_rank/yest_limit_pool/limit_truth Redis 写入，app_main/prior_limit_cache_contract 负责读取与 payload-hash 校验；实测日期分区均为 hash 且有界扫描 HLEN 一致，但当前元数据仍缺 verified `schema_version`/`available_at_ms`/field_units，因此 core 对 hot plates/昨日涨停池返回 UNAVAILABLE 属于正确 fail-closed，M2 继续 BLOCKED，未改生产。
- [VERIFIED] 2026-09-13 对同一 release 的旧竞价/开盘调用链完成定向能力审计：`load_auction_snapshots()` 是 Redis 0920/0924/0925 TopN/summary 的只读投影读取；`recover_auction_anchor()` 可能按 Redis→TD→问财 fallback 并 `SET market:auction:anchor:{date}`，不得抽成 engine_core 只读 Provider；`execute_auction_finalize_0925()`/`execute_auction_followup_0926()` 会刷新多个缓存；`build_auction_plate_bucket_stats()` 与 `build_opening_validation_bundle()` 含策略阈值但缺活动 consumer oracle，继续保持 UNKNOWN。详见 `docs/evidence/legacy_capability_matrix_20260913.md`。
- [VERIFIED] 2026-09-13 M2 authority closure 进一步确认：hot-plates reader 仅依据缓存存在、row_count、日期和 `updated_at_ts` 判 ready；昨日涨停 reader 虽校验 payload hash，但 `cache_preserved` 只证明保留了旧 payload，不能证明历史知识可用时间。真实 `turnover` 为大额金额量级而 legacy schema 标成 percent，单位仍 UNKNOWN；在版本化 `available_at_ms/field_units` writer metadata 真正部署并完成 Cobra shadow 前，两个数据集均不得进入 core runtime。
- [CANDIDATE] 2026-09-13 已形成最小 `engine_next.hot_plates_meta.v1` writer-contract spec（SHA-256 `9d95a64c2de9ae86f9475f0f0dec2a80164b6adbf5429ad9716fd61f2b2ec5fd`）：仅补 `HotPlatesV1`、`available_at_ms`、显式 `field_units`、canonical `payload_sha256` 及既有日期/来源/数量元数据；不改查询、Redis key、算法或副作用。该 spec 只允许后续候选验证，生产实际生成 metadata 前 M2 仍 BLOCKED。
- [VERIFIED] 2026-09-13 对上述热板候选合同完成本地全量验证（271 passed、compileall、diff-check）；Cobra 当前 `e272842` 只读复核仍显示旧 metadata 缺 `schema_version/available_at_ms/field_units/payload_sha256`，证据 `docs/evidence/m2_hot_plates_candidate_verification_20260913.md`（SHA-256 `bd1b3e8b8bed248adfb60a5f2eadc2f79709df24bac87d575f5edfcb297b258a`）。候选未部署，M2 authority closure 继续 BLOCKED。
- [CANDIDATE] 2026-09-13 v2 热板 metadata 候选在全新 `e272842` 副本中通过 literal plan/apply/idempotent-check；候选提交 `53a45ebb170a33a57d4c46aa4a4d699a17e3fe16`、tree `11b7e2f6174b5c344850c9e04cf8a467ca500fa4`、recipe SHA-256 `be975b49e6fb447078c1ad687f4f93479aadf5f9f21863c68348a22aead92fd4`。它只在 `schema/units/row_count/actual payload hash/positive availability` 全部匹配时保留旧缓存 metadata；payload 或 units 不匹配则 availability unknown，不做 salvage。受控 Ubuntu/Podman 精确验证 PASS（manifest `972ced0e73a84241508b3562e24da5b438cbdeb53ffccbc3f693aa5816242808`），但独立审计再次被本机 PowerShell `8009001d` 阻塞；最新 doctor 检查显示 gateway liveness 正常、readiness HTTP 500，故候选 IN_DOUBT、生产 metadata 仍 BLOCKED；同日 cobra-ion 隔离目录对 Core 当前工作树运行 271 tests/compileall PASS，但不改变候选和生产状态；详见 `docs/evidence/m2_hot_plates_candidate_verification_v2_20260913.md`（SHA-256 `effd5eb4cc026e088ca79e2d8043a2677503cb1349830b2748f126fc66d127da`）。
- [OBSERVED] 同次审计通过显式注入 `now=2026-09-09 09:26` 复现旧 freshness 逻辑对未来 Q2 source timestamp（约 15:00:03）使用 `max(now - source_ts, 0)` 并报告 age=0/fresh；这不是现场 09:26 墙钟证据，而是可重复的时间安全测试。该旧读取路径时间安全结论为 FAIL；engine_core 继续以 `max_future_skew_ms` 失败关闭为目标，本分支不修改生产代码。

## 5. Replay Capabilities

- [VERIFIED] 当前只支持 Q2 projection fixture/live slice、Q2Frame 和 TD event-time replay；不支持 REPLAY_RECORDED，也不宣称 Rabbit arrival/batch 等价。
- [VERIFIED] Q2Frame replay 与同一规范化 Q2 fixture 进入同一 Engine 的 semantic snapshot/Probe 结果 EXACT_EQUIVALENCE 已通过；该结论仅覆盖 Q2Frame 的 logical timestamp/逐帧 projection，不代表 Rabbit arrival/batch 等价。
- [VERIFIED] 2026-09-23 Task008 Q2Frame runner 对同一 JSONL 连续回放两次，逐帧比较输入 frame hash、projection hash、processed_signals、reducer revision、final state hash、VirtualClock 和 symbol coverage；任一差异输出 `REPLAY_NON_DETERMINISTIC`。Coverage 无外部 universe 时只按文件内唯一 symbol 计算；tick manifest 可提供 expected-symbol 分母。历史 `available_at` 明确保持 UNKNOWN，不从 logical/source/replay time 推断。仓库 fixture 的 3 帧本地重复回放一致；这不证明 Rabbit batch 等价或实际生产 t1-v2 artifact 来源。
- [VERIFIED] TD Event-Time Replay 已通过本地与 cobra-ion 只读验证；当前能力是 `DETERMINISTIC_EVENT_TIME_ONLY`，不恢复 Rabbit arrival/batch，不做 watermark 或 late correction。
- [VERIFIED] TD Event-Time Replay 在同一 `event_time + symbol` 且缺少真实 source ordering key 时，使用原始字段内容 hash 作为 deterministic synthetic tie-break；该 hash 不代表生产真实先后。
- [VERIFIED] Replay signal construction 不推进共享 VirtualClock；按 logical time 分组后在 Engine 消费前推进一次，同刻 child signal 进入下一 causal generation，不能越过当前 generation 的 parent/sibling。
- [VERIFIED] 不同信息粒度使用 EXACT_EQUIVALENCE 或 SHARED_FACT_EQUIVALENCE。
- [VERIFIED] replay 默认 deny-all effect，并通过 available_at <= knowledge_as_of 防止未来数据穿越；未知 available_at 不能被 observed_at 推导。
- [VERIFIED] Real Data Probe 只作为字段/连接证据和 fixture capture；当前能查到历史数据不等于历史 `available_at` 已早于 replay 的 `knowledge_as_of`。

## 6. Known Pitfalls

### PITFALL: Q2 projection 被误称为全市场同刻快照

问题：
- Redis 读取的是各股票最近状态，读取时间和 source 更新时间可能不同。

正确做法：
- 记录 observation time、source update range、coverage、consistency_status 和 content hash。

### PITFALL: fallback 改变业务语义

问题：
- 缺昨日数据时错误使用前日数据并返回 READY。

正确做法：
- 只有业务定义等价的来源才能 fallback；实际日期不符返回 STALE。

### PITFALL: async completion order 影响业务顺序

问题：
- 多个 DataFunction 先返回哪个就先构造 Bundle。

正确做法：
- 按 evaluation_id 收集全部 required 结果，再按 DataRequirement 固定顺序构造 FrozenDataBundle。

### PITFALL: EVENT_SLICE 预先丢失 Tick 信息

问题：
- 把三秒 slice 提前压成 OHLC 或 Feature，无法验证五档路径和 first-touch。

正确做法：
- EVENT_SLICE 只是 transport/scheduling batch，保留逐条 Tick 和稳定顺序。

### PITFALL: 端点快照冒充完整时间段路径

问题：
- 只有时间段起止快照时，无法证明段内最高/最低或 first-touch 路径。

正确做法：
- SegmentFrame 仅输出起止可观察事实；high/low、段内路径等字段保持 None，等待逐条事件输入。

Evidence：
- tests/test_facts.py、examples/run_fact_vertical_slice.py
- docs/evidence/ 后续保存 Gate K、Vertical Slice 和 Gate B 原始报告。

### PITFALL: 把已能查询的数据当作历史时点可知

问题：
- 今天的网络或 TD 查询可能返回历史最终值，但不证明交易时点已经可见。

正确做法：
- Runtime/Replay 统一经过 `TemporalDataGuard`；若没有历史 `available_at` 证据，数据一律不能作为该 cutoff 的 runtime input，只能用于 oracle、Contract 验证或 fixture capture。`observed_at` 仅记录实际观察时间，不得替代或推导 `available_at`。

不要：
- 从当前网络查询结果反灌历史 replay runtime。

Evidence：
- `docs/evidence/real_data_probe/20260904T082940+0800/provider_summary.md`

### PITFALL: 节点时刻临时查询参考数据

问题：
- 节点触发时才查询昨日/参考数据，查询观察时间可能已经晚于节点的 `knowledge_as_of`，即使数据业务日期属于昨日也不能安全进入该评估。

正确做法：
- 在节点前通过同一 `DataFunction` 只读预取，经过 `TemporalDataGuard` 后放入最小 `ReadyDataStore`；节点只读取已冻结结果。

不要：
- 为了让 Replay READY 而填写猜测的 `available_at`，或把当天查询时间反推成历史首次发布时间。

Evidence：
- `docs/evidence/reference_data_readiness_20260904.md`

### PITFALL: 重新发明已验证的连接方式

问题：
- 新 Provider 若绕过旧系统的 host、key、session、查询和错误处理，会得到与生产链不同的数据能力。

正确做法：
- 先做 Legacy Connectivity Inventory，只对当前 Wheel 需要的源采用 KEEP/EXTRACT/WRAP；Provider 保持薄边界。

不要：
- 第一阶段建设通用 `RedisAccess/TDAccess/NetworkAccess` 层级。

Evidence：
- `docs/evidence/foundation_audit.md`

### PITFALL: 合成 Tie-break 被误称为生产到达顺序

问题：
- TD Event-Time Replay 可能遇到同一 `event_time`、同一 symbol 且没有 source sequence 的多行事件。

原因：
- 为了让回放可重复，当前实现使用保留原始字段内容 hash 做最后排序键；TD 未保存 RabbitMQ arrival/batch 顺序。

正确做法：
- 将该 hash 明确标为 deterministic synthetic ordering；只用于稳定回放，不用于解释生产先后。
- 未来只有找到真实 row/source sequence 才能替换排序键。

不要：
- 把 TD 查询顺序或 raw hash tie-break 当作生产 arrival order。

Evidence：
- `docs/evidence/td_event_time_replay_20260904.md`
- `docs/evidence/gate_b_auction_open_audit_20260904.md`

### PITFALL: 旧版盘口金额公式与当前发布包不一致

问题：
- 本地旧版 `C/t1_v2` 曾按二档价格×二档手数计算 `br/ar`，cobra-ion 当前发布包已按一级价格×二档手数计算。

正确做法：
- 以当前运行环境的发布源和真实原始行复算 Golden fixture；保留公式修正证据，不把旧派生值直接当作当前契约。

不要：
- 只复用旧 fixture 的派生字段，跳过当前 producer/consumer parity。

Evidence：
- `docs/evidence/gate_b_formula_correction_600519_20260905.md`
- [VERIFIED] 2026-09-16 Core commit `b0f8f4b` added a thin read-only provider for the existing `cache:kline_ready:{date}` Redis view and made the real readiness runner select it explicitly only after a successful empty TD read. Local and cobra-ion exact-archive suites both pass `436`. A real bounded run found all three requested Redis daily-kline rows, but no kline availability metadata exists, so the result truthfully changed from `MISSING` to `UNAVAILABLE` rather than fabricating `available_at`. Production services remained active. See `docs/evidence/real_redis_previous_day_stats_20260916_b0f8f4b.md`.
- [VERIFIED] 2026-09-17 premarket exact Core `8b3a207` ran on cobra-ion with 438 tests passing and no production side effects. The real readiness probe derived 2026-09-16 as the prior trade date, found 89 Redis yesterday-limit rows and real Redis kline rows after an empty TD read, but correctly kept both reference results `UNAVAILABLE` because production availability metadata is absent; Q2 was not yet published and hot plates were missing. See `docs/evidence/real_auction_reference_readiness_20260917_8b3a207.md`.
# [VERIFIED] 2026-09-18 minimal `SessionRuntimeCoordinator` M1 boundary: local and cobra-ion isolated validation both pass 460 tests and compileall. The coordinator is in-memory only, composes existing calendar/session/readiness/timer wheels, and does not perform I/O, persistence, Rabbit consumption/ACK, Redis/TD writes, or effects. A real 12:50 CST Redis Q2 probe observed 5224/5224 coverage but all symbols stale under the explicit 10-second policy; readiness remained PARTIAL and repeated probe/snapshot hashes were deterministic. This is runtime-coordinator verification and stale-data shadow evidence, not normal opening acceptance or engine-next replacement. See `docs/evidence/m1_session_runtime_verification_20260918.md`.
# [VERIFIED] 2026-09-18 the bounded read-only Morning Shadow now uses `SessionRuntimeCoordinator` for timer identity and acknowledges each firing only after node evidence is written. Node-level gates remain explicit: `AUCTION_0926` can use the independent TD fact path without Q2, while `OPENING_0932` still fails closed when its Q2 read is unavailable, future, invalid, or otherwise blocked. Pending/deferred timer bookkeeping prevents a late-start 09:33 poll from losing a deferred 09:32 timer after acknowledging 09:26. Local and cobra-ion isolated suites both pass 464 tests with compileall; no production service, Rabbit consumer/ACK, Redis/TD writer, or effect changed. See `docs/evidence/m1_session_runtime_shadow_integration_20260918.md`.

# [VERIFIED] 2026-09-18 `PreviousDayLimitFeedbackFactV1` adds the smallest current-session feedback slice beside the existing previous-limit structure wheel. It joins a guarded previous-session limit-up pool with normalized `0925` rows and derives only objective return counts/ratio/median, board-height structure, source-time range, and per-symbol lineage. It requires explicit `change_pct` percentage-point semantics and keeps `source_record_time_ms` separate from the `0925` business anchor; missing return or source-time evidence is not converted to zero and cannot claim `READY`. The fact is now an optional build-only section of `AuctionFactReportArtifact`, carrying semantic/evidence lineage without delivery effects. Local full suite is 498 passed with compileall; the real 47-row Redis capture remains runtime `UNAVAILABLE` because historical `available_at` is unknown. Plate aggregation, formal return authority, strategy thresholds, and production writers remain outside this slice. See `docs/evidence/previous_day_limit_feedback_20260918.md`.

# [VERIFIED] 2026-09-18 bounded real feedback probe: Cobra-ion read 47 physical rows from the real Redis previous-limit hash and 3 bounded `0925` rows from the existing TD `auction_snapshot_v2` SELECT path for `2026-09-18` / `2026-09-17` (`000001,000002,600519`). The new fact returned `UNAVAILABLE` with no row leakage because Redis history has no verified `available_at`; the probe performed no Redis/TD writes, repair, Rabbit action or effect. Artifact SHA-256 `f6c67bb6bddd672fc112d039559bb49fbe66a5660ec1d47200a9236b1d65648`. Local and Cobra isolated suites are now 500 passed with compileall. See `docs/evidence/previous_day_limit_feedback_20260918.md`.
### 2026-09-18 M2 Redis auction projection adapter

- [VERIFIED] Core now has a thin read-only Redis auction projection adapter
  for the exact legacy `market:auction:{date}:{tag}` `summary/top_amount`
  contract. It preserves `TOP_AMOUNT` scope and missing semantics, performs
  no fallback/recovery/write, and does not import the legacy runtime.
- [VERIFIED] Real Cobra-ion Redis returned 200 rows for each 0920/0924/0925
  on 2026-09-18; requested symbols `600519/000001/000002` were absent from
  every TopN projection and remained missing. Legacy/Core shared amount and
  bid fields matched; Core retained missing ask/price/change instead of the
  legacy zero-fill. Local and Cobra-ion suites both passed `516`.
- [OPEN] This closes only the bounded TopN read path. Full-universe auction
  authority, 0920→0924 adjacency, AuctionState/freeze ownership and
  engine-next replacement are still open.

# [VERIFIED] 2026-09-18 legacy theme auction-delta compatibility wheel

- Core now contains an explicitly compatibility-only
  `LegacyThemeAuctionDeltaCompatV1` wheel. It preserves the deployed
  `engine-next` numeric behavior (legacy weighting, zero-fill, and averaging)
  without importing the legacy runtime or emitting strategy labels. The
  conservative Core fact wheel remains separate and keeps missing values.
- A real read-only Cobra-ion differential over the Redis 0924/0925 TopN
  intersection matched the deployed legacy helper for all 119 themes and all
  five compared numeric fields. Common normalized rows: 175; mapped rows: 170.
  Artifact SHA-256:
  `cbaef1aeb495a0efaa6e429e0d37187edc9403bdaac940516ad7b295aef6dc2e`.
- This is bounded numeric Shadow parity only. It does not prove full-universe
  coverage, historical availability, producer batch equivalence, strategy
  labels, report parity, or replacement readiness. See
  `docs/evidence/legacy_theme_auction_delta_compat_20260918.md`.
- Final Core commit `763164b` also ran the real Redis projection shadow in a
  fresh Cobra-ion validation directory: 175 normalized rows, 170 mapped rows,
  119 facts, 0924/0925 both `READY`, result `OBSERVED`, read-only. Artifact
  SHA-256: `d7d396061e9df7ca7d85f2279dc5d247471e6aa060e6a1da3157263fbbc34117`.

# [IN PROGRESS] 2026-09-18 first Auction Shadow rule

- Extracted the exact legacy `_infer_snapshot_delta_signal` precedence and
  thresholds as the pure `infer_legacy_theme_delta_signal` function under
  `LegacyThemeAuctionDeltaStrategyV1`. It accepts only finite numeric fields
  from the explicit legacy compatibility fact and has no I/O/effect behavior.
- Boundary tests cover all threshold edges and reject missing/non-finite
  values. The rule is ready for a bounded real Redis 0924/0925 Shadow run;
  surrounding theme ranking, opening confirmation, report output and formal
  strategy migration remain out of scope.
- Exact commit `d8f4f6c` also consumed the real Redis 0924/0925 projection in
  a read-only Shadow: 175 normalized rows, 170 mapped rows, 119 facts (82
  `READY`, 37 `PARTIAL`), both projections `READY`, overall `OBSERVED`.
  Artifact SHA-256:
  `f03fa1f227e8ed263f4383e158ed09c9058067ac138eb7043a684e1f5a432248`.
- A bounded `run_real_theme_delta_strategy_shadow.py` runner now applies the
  pure rule to the explicit compatibility facts on the same Redis path. It
  remains fact-only/read-only and is the next input for legacy-vs-Core Shadow;
  it does not emit production strategy/effect output.
- Exact commit `47d4392` ran that runner against real Cobra-ion Redis: 119
  labels from 175 rows (170 mapped), with signal counts `增量转强=3`,
  `封单增强=4`, `平稳=2`, `温和放量=110`; both projections were `READY` and
  the result was `OBSERVED`. Artifact SHA-256:
  `ae8857c4b730bde06b099827dbc9ffc5d43be1b45a991251dac001b39714d8a6`.
  Labels remained Shadow-only.
- A corrected read-only old/new differential explicitly mapped canonical Core
  fields to the deployed helper's legacy input names. For all 119 themes,
  all five numeric fields and the final signal matched 119/119; no mismatch
  samples remained. Artifact SHA-256:
  `faf86074375634786d8b42aa633e3cdd2cfc808852579fd9e50176e29010e085`.
  The discarded first attempt had passed the wrong field names and produced
  false zero defaults; it is not evidence. See
  `docs/evidence/legacy_theme_delta_strategy_differential_20260918.md`.

### 2026-09-24 TD → t1-v2 → Core bounded replay

- [VERIFIED] Phase B used real `market_data1.stock_tick_v2` with exactly one
  read-only `SELECT` per 3-second half-open frame. The complete
  09:15–09:40 window completed 500 frame queries, returned 1,224,811 rows,
  preserved 98 empty frames, and did not write Redis/TD or consume Rabbit.
  Runtime was recorded as `PASS_WITH_WARN`; no correctness failure was inferred
  from elapsed time. See
  `/home/exedev/validation/td-rabbit-phase-b-full-20260924T012832+0800/phase_b_report.md`.
- [VERIFIED] Phase C bounded bridge ran the exact current t1-v2 release on the
  real TD 09:25:00–09:25:06 window in local `--q2frame` mode. It processed
  6,041 rows into 5 source-time batches and 6,041 Q2 updates with
  `redis=skip`, `tdengine=skip`, `ack=0`, and `td_sql=0`. Core replayed the
  frozen Q2Frame twice; final/frame/projection hashes, signal count, reducer
  revision, symbol coverage, and VirtualClock were identical. This proves only
  a bounded Q2 bridge, not live Rabbit delivery parity or the full-window
  bridge. See
  `/home/exedev/validation/td-rabbit-phase-c-q2-2slice-20260924T014004+0800/phase_c_report.md`.
- [OPEN] A 3-second TD read slice and a t1-v2 processing batch are different
  boundaries: t1-v2 groups rows by source `tss`. The replay must preserve
  source batches while maintaining the 3-second logical timeline; it must not
  force one batch per slice or call synthetic ordering historical Rabbit
  arrival order. TD space warnings and `TD_WRITE_HEALTH` remain unproven.
- [VERIFIED] The same bridge was extended to the real 09:15–09:40 window.
  Exact t1-v2 consumed `1,224,811` TD rows with no source rejects and emitted
  `1,205` source-time batches, `1,226,603` Q2Frame updates, `98` clock events,
  and `5,221` symbols in local `--q2frame` mode (`redis=skip`,
  `tdengine=skip`, `ack=0`, `td_sql=0`). Core consumed that frozen artifact
  twice; all determinism fields matched and the result was
  `REPLAY_READY_BOUNDED`. This closes the real full-window t1-v2→Core Q2
  bridge only. Rabbit batch membership/arrival, 09:25:06 live visibility,
  Redis key/TTL projection, and TD write health remain open. See
  `/home/exedev/validation/td-rabbit-phase-c-q2-full-20260924T014403+0800/phase_c_full_report.md`.
- [VERIFIED] After correcting the Core TD runner to always canonical-sort each
  slice (TD `ORDER BY ts,symbol` is not a proven same-time/same-symbol source
  sequence), the real 09:15–09:40 sliced-read was rerun: 500 SELECTs,
  1,224,811 rows, 98 empty frames, 5,221 symbols, no invalid rows, and
  VirtualClock 09:40. The result was functional
  `CROSS_SECTION_REPLAY_PASS_WITH_WARN`; elapsed time was recorded only, not
  used as a failure gate. Evidence:
  `/home/exedev/validation/td-rabbit-phase-b-full-canonical-20260924T192010+0800/phase_b_canonical_report.md`.
- [VERIFIED] Phase E allowed Redis writes only in isolated DB14/DB13 with
  unique prefixes. Real t1-v2 replay over 09:25:00–09:25:09 processed 6,041
  TD ticks in 5 source-time batches, emitted one empty-slice Clock at 09:25:06,
  produced 12,126 Redis commands, and recorded `td_sql=0`, `ack=0`. DB14
  contained 5,172 Q2 keys, 0925/latest A2, runtime and immutable 0925 anchor;
  production DB0 had no task prefix. A repeat run in DB13 had the same
  normalized Redis content hash. Evidence:
  `/home/exedev/validation/td-rabbit-phase-e-redis-20260924T193920+0800-barrier/`.
- [VERIFIED] The current release `snapshot_trigger.cpp` and real Redis anchor
  both use the 09:25:06 barrier. Core `AuctionAnchorRevisionV1` now records
  `freeze_time_ms=first_observable_ms` at that barrier while retaining
  `preferred_finalize_ms=09:25:10` as adaptive-grace evidence. Full Core tests
  remain green. This does not prove historical Rabbit arrival or live visible
  membership; `HISTORICAL_AVAILABLE_AT`, `RABBIT_DELIVERY_EQUIVALENCE`, and
  `TD_WRITE_HEALTH` remain `UNKNOWN/UNPROVEN`.
- [VERIFIED] A bounded real 09:24:00–09:25:09 replay was run twice through the
  current t1-v2 release with isolated Redis DB12/DB11. It processed 46,507 TD
  ticks in 65 source-time batches, emitted one empty-slice Clock at 09:25:06,
  produced 93,480 Redis commands, and wrote no TD SQL or ACK. Both 0924 and
  0925 A2 projections were emitted. Removing DB/prefix differences made all
  Q2/A2/anchor semantic values identical; only runtime `redis_bytes` differed
  because the test prefixes had different lengths.
- [PARTIAL] Reading 5,209 real Q2 hashes from isolated Redis DB12 into Core
  produced deterministic ordered/shuffled opening projections
  (`REPLAY_READY_BOUNDED`, coverage 1.0 for the captured universe). Against
  `auction_snapshot_v2`, 0925 price and change fields matched comparable rows,
  while match amount/rest bid/rest ask had 1,576/1,626/1,621 mismatches. These
  fields are not yet proven to share the same production/version semantics;
  zeros are not inferred. Evidence:
  `/home/exedev/validation/td-rabbit-phase-f-0924-0925-20260924T194854+0800/`.
- [VERIFIED] Applying the current release `AuctionCalculator` formulas to each
  symbol's last real TD tick before 09:25:06 reproduced t1-v2 Redis `am`, `br`,
  and `ar` for 5171/5171 symbols each. The remaining differences against
  `auction_snapshot_v2` therefore identify an unresolved snapshot/Q2 field
  semantic or producer-version boundary, not a reason to silently alter Q2 or
  fill missing values with zero.
- [VERIFIED] Phase G extended the real Redis write path to
  `09:20:00–09:25:09` using the exact current t1-v2 release and real TD input.
  The run processed `129281` ticks in `305` source batches, emitted one empty
  Clock, committed `260710` Redis commands, and wrote `td_sql=0`, `ack=0`.
  Isolated DB15/`task009g:` produced 5209 Q2 hashes and A2 `0920/0924/0925`
  outputs; an identical repeat in DB10/`task009g2:` had the same normalized
  semantic content (SHA-256
  `89af33ea3c469271ca419737e36edb091f5af4030cca19af16fc6055e502add8`). Core
  read the DB15 Q2 capture and produced equal ordered/shuffled projection
  hashes. DB0 stayed at 12269 keys with no test prefix. This is real Redis
  write/read evidence, but TASK-008 remains `PARTIAL_EVIDENCE` because
  snapshot amount/rest semantics, Rabbit delivery equivalence and historical
  `available_at` are still unproven. See
  `docs/work/handoffs/TD_RABBIT_PHASE_G_AUDIT_20260924.md`.
- [VERIFIED] A follow-up SELECT-only source-time audit compared the current
  t1-v2 formulas against all 129281 real ticks before the 09:25:06.197 barrier.
  Of 5221 historical 0925 snapshot rows, 5184 matched some earlier TD tick's
  `match/br/ar` tuple, but only 3576 matched the event-time latest tick before
  the barrier. Matches clustered at 09:25:00 (3606), 09:24:59 (693),
  09:25:01 (681), and 09:25:02 (121). This is evidence for a visibility/arrival
  set difference between the old snapshot and event-time replay, not evidence
  of Rabbit arrival order; the replay must not substitute the old snapshot
  values. Rabbit delivery and historical `available_at` remain UNKNOWN. See
  `/home/exedev/validation/td-rabbit-phase-h-snapshot-source-20260924T200951431+0800/`.
- [PARTIAL] A cross-day real Redis repeat on 2026-09-23 09:24:00–09:25:09
  used the exact current t1-v2 release and real TD input. DB9/`task009i:`
  processed 44276 ticks in 64 source-time batches plus one Clock, committed
  89010 Redis commands, and recorded `td_sql=0`, `ack=0`; DB8/`task009i2:`
  repeated the same run. Both isolated namespaces had 5215 keys and identical
  normalized semantic content. Core read 5206 real Q2 hashes and obtained
  equal ordered/shuffled projection hashes. The 0925 snapshot has 5222 rows,
  including 16 symbols absent from this TD window; this is retained as a real
  source-set difference, not silently filled or treated as a producer failure.
  `normal_opening_pass=UNPROVEN` and historical Rabbit/available_at evidence
  remain open. See `docs/work/handoffs/TD_RABBIT_PHASE_I_AUDIT_20260924.md`.
- [VERIFIED] Extending the same 2026-09-23 replay to the required 09:15
  baseline (`09:15:00–09:25:09`) processed 212022 real TD ticks in 604
  batches with one Clock and committed 428284 Redis commands to isolated
  DB5. A DB4 repeat produced identical normalized semantic content. The TD
  source, t1-v2 Q2, and 0925 snapshot symbol sets were all 5222; the 16
  symbols absent from the 09:20-start run were present once the 09:15 baseline
  was included. Core readback was deterministic for 5222 Q2 rows but remained
  `REPLAY_PARTIAL` with 17 stale baseline quotes under the explicit 10-second
  freshness policy. t1-v2 0925 A2 metadata had `n=5208` versus 5222 Q2 hashes,
  so anchor/candidate field parity remains `PARTIAL`; no values were filled or
  silently promoted. See `docs/work/handoffs/TD_RABBIT_PHASE_K_AUDIT_20260924.md`.
- [VERIFIED] The 14 Q2 symbols not present in the 2026-09-23 0925 A2 anchor
  were checked against the real `auction_snapshot_v2`: every row had
  `px/chg=NULL` and `match_amt/rest_bid/rest_ask=0`. The A2 count of 5208
  therefore reflects an unavailable-fact projection, not a Q2 symbol loss;
  complete numeric A2/legacy-snapshot parity remains PARTIAL. The detailed
  evidence is `a2_missing_symbol_audit.json` in the Phase K validation
  directory.
- [VERIFIED] Real field comparison for the remaining 5208 Phase K A2 symbols
  matched change, match amount, rest bid, and rest ask at 5208/5208. Price
  matched 5068/5068 comparable non-NULL snapshot rows; 140 rows explicitly
  retain unavailable price semantics (`snapshot NULL`, Q2 `a25=0`). The
  resulting status is `PARTIAL_WITH_EXPLICIT_UNAVAILABLE`, not strict full
  parity. Evidence: `a2_field_parity_audit.json` in the Phase K directory.
- [VERIFIED] The exact current t1-v2 release replayed the complete real
  2026-09-23 `09:15:00–09:40:00` TD window into isolated Redis DB3 and was
  repeated in DB2. Both runs processed 1204178 ticks in 1224 batches with 78
  clocks and 2430075 Redis commands; normalized semantic content matched
  exactly, with `td_sql=0` and `ack=0`. Frozen 0920/0924/0925 A2 and anchor
  keys matched the shorter 09:25 cutoff run, proving the later rolling Q2 did
  not overwrite frozen auction output. The final 5222-Q2 capture was then
  read by Core with coverage=1.0; ordered/shuffled projection hashes and
  sampled Engine hashes matched. Core status is `REPLAY_PARTIAL` because 68
  quotes are stale under the explicit 10-second freshness policy; this is not
  NORMAL opening acceptance. Evidence is
  `docs/work/handoffs/TD_RABBIT_PHASE_L_AUDIT_20260924.md`.
- [VERIFIED] The exact t1-v2 release derives auction/phase `HHMMSS` from
  `ts_ms / 1000`: a source tick such as `09:25:06.197` is evaluated as the
  `09:25:06` barrier second while its original millisecond remains available
  in source evidence. This is second-truncated trigger semantics, not loss of
  the raw event timestamp.
- [VERIFIED] Read-only TD distributions around the real 09:25 barrier show
  repeated per-symbol ticks rather than one tick per symbol: 2026-09-18 had
  10914 rows / 5208 symbols / 4930 multi-tick symbols in
  `[09:24:57,09:25:09)`, with the last event second at 09:25:04; 2026-09-23
  had 9970 rows / 5205 symbols / 4762 multi-tick symbols, with the last event
  second at 09:25:03. Both dates can have no event exactly at 09:25:06, so the
  replay Clock must trigger the freeze; this does not prove Rabbit arrival or
  live visibility. Q2 must still process every tick, while auction candidate
  selection remains a separate view.
- [VERIFIED] Current production Redis DB0 on 2026-09-24 had 5225 members in
  `q2:active:20260924` and 5225 `q2:<symbol>` hashes, while same-day TD
  09:15–09:40 and `auction_snapshot_v2` each covered 5222 symbols. The three
  Redis-only symbols (`001246`, `301660`, `301716`) had trade-date-midnight
  source timestamps and zero-valued fields with no same-day TD tick, so they
  are stale/unavailable placeholders rather than valid market observations.
  Auction Redis metadata `n=4865/5116/5208` for 0920/0924/0925 is a candidate
  or Top-N contract, not full-market coverage. Evidence:
  `docs/work/handoffs/TD_RABBIT_LIVE_LOG_AUDIT_20260924.md`.
- [PARTIAL] Phase M same-day real bridge on 2026-09-24 replayed TD
  `09:15:00–09:25:09` through the exact current t1-v2 binary into isolated
  Redis DB1/`task009m:`. Independent TD count and t1-v2 `source_in/ticks` were
  both 210730; t1-v2 emitted 604 batches plus one 09:25:06 Clock, 425676 Redis
  commands, `td_sql=0`, and `ack=0`. Core read 5222 Q2 hashes with coverage
  1.0; ordered/shuffled projection and sampled Engine hashes matched, but 549
  quotes were stale under the explicit 10-second policy, so this is
  `REPLAY_PARTIAL`, not NORMAL acceptance. DB0 had zero task009m keys. The
  0925 frozen summary/top-amount matched DB0 after removing write-time
  milliseconds; two top-change boundary ties differ. Rabbit delivery/arrival
  and historical `available_at` remain UNKNOWN. See
  `docs/work/handoffs/TD_RABBIT_PHASE_M_AUDIT_20260924.md`.
- [VERIFIED] Phase M full same-day 0925 anchor comparison found 5208/5208
  match amounts and 5208/5208 rest-bid amounts equal to TD rows. The 14 TD rows
  absent from the anchor all had NULL price/change and zero match/rest fields;
  they are explicit unavailable facts. Anchor does not carry rest-ask/price/
  limit fields for strict comparison, so those remain NOT_COMPARABLE rather than
  inferred. Anchor SHA-256:
  `52b2c8f0faf58e2db3efaac69a1c86516be9b6ff6c4ed60016dda04179169884a`.
- [VERIFIED] Phase M was repeated in isolated Redis DB6/`task009m2:` for the
  same 2026-09-24 cutoff. Counters remained 210730 ticks, 604 batches, one
  Clock, 425676 Redis commands, `td_sql=0`, and `ack=0`; normalized semantic
  key content matched DB1 (SHA-256
  `17d8f3f176116d8578559713fcfcf0d9d5e95294f74e00b3c4e85356acd3c28f`). Only
  Redis runtime byte/counter metrics differed. This closes same-input repeat
  determinism for the isolated cutoff, not Rabbit arrival equivalence.
- [VERIFIED/PARTIAL] The same-day barrier distribution was 4681 rows in
  `09:25:00–09:25:03`, one row in `09:25:03–09:25:06`, and zero rows in
  `09:25:06–09:25:09`. DB1 Q2 max source time was 09:25:03 while the frozen
  anchor meta time was 09:25:06, proving the observed-date empty-Clock path.
  A real `05.xxx/06.xxx/07.xxx` mixed delivery is absent from available TD
  history and remains `UNVERIFIED`; no synthetic data was used to upgrade it.
- [VERIFIED] A read-only TD search for 2026-09-18 through 2026-09-24 found zero
  `stock_tick_v2` rows in `[09:25:06,09:25:09)` on every date. Historical TD
  therefore cannot supply a real mixed 05/06/07 barrier sample; Rabbit capture
  or a future source date is required for that specific evidence.
- [PARTIAL] Phase N (`PHASE_N_PARTIAL`) same-day real opening bridge on
  2026-09-24 replayed TD
  `09:15:00–09:32:09` through the exact current t1-v2 binary into isolated
  Redis DB7/`task009n:`. Independent TD count and t1-v2 `source_in/ticks` were
  both 429392; t1-v2 produced 753 batches, 78 clocks, 878448 Redis commands,
  `td_sql=0`, and `ack=0`. Core directly read 5222 Q2 hashes at historical
  observation `09:32:09`, coverage=1.0, with 24 stale quotes under the
  explicit 10-second policy; ordered/shuffled projection and sampled Engine
  hashes matched. Result remains `REPLAY_PARTIAL` and
  `normal_opening_pass=UNPROVEN`; DB0 had zero `task009n:*` keys. Evidence:
  `docs/work/handoffs/TD_RABBIT_PHASE_N_AUDIT_20260924.md`.
- [VERIFIED] Phase N was repeated through the same t1-v2 binary into isolated
  Redis DB8/`task009n2:`. Counters matched DB7 exactly (429392 ticks, 753
  batches, 78 clocks, 878448 Redis commands, `td_sql=0`, `ack=0`). The two
  Redis projections had 5232 normalized semantic keys each, zero differences,
  and equal SHA-256
  `c88639da305a303221c8ea9ca900060a816551bcf0385244aadb62f854050a05` after
  excluding runtime metrics. DB0 remained untouched. This proves isolated
  same-input repeat determinism, not Rabbit arrival or historical
  `available_at` equivalence.
- [PARTIAL] ECC contract-first audit of the exact t1-v2 Rabbit path confirms
  the wire fields (`DataBatch.batch_id/records/sent_at`, DataRequest
  compression) and the RawTick field set, but the C++ runtime `TickBatch`
  retains only `mode/logical_ts_ms/wall_ts_ms/seq_no/ticks`; wire `batch_id`,
  `sent_at`, and `record_count` are not propagated. Per-tick arrival,
  delivery sequence, completion watermark, and historical `available_at` are
  absent/UNKNOWN. Core's RabbitFixtureAdapter is implemented, but exact
  production C++ wiring remains a separately approved contract task. See
  `docs/work/handoffs/TD_RABBIT_CONTRACT_AUDIT_20260924.md`.
- [PARTIAL] Same-day 2026-09-29 Core reconciliation compared the real frozen
  09:25:06.154 Redis/TD cohort with a later Core Redis-Q2 observation. The
  5,200 frozen Redis candidate rows match TD amount and bid amounts 5,200/5,200;
  the 4,585 prices available in both TD freeze and later Q2 match exactly.
  Later Q2 has another 485 positive `a25` values whose frozen TD prices were
  unavailable (480 in the frozen archive, five outside it). Core marked its
  later facts `late_execution=true`, but Redis `available_at` and Rabbit
  arrival remain UNKNOWN. Full evidence and next-step alignment:
  `docs/work/handoffs/TASK-008-AUCTION-FREEZE-Q2-RECONCILIATION-20260929.md`.
- [VERIFIED 2026-10-08] The field-specific recovery rule for auction anchor
  prices is source-backed, not a general `0 == missing` policy. In the pinned
  t1-v2 release `20260923_tdstop0945b`, `AuctionState` initializes a20/a24/a25
  to zero and the Q2 writer serializes those scalar fields; the exact-release
  2026-09-29 Q2Frame contains `a25=0` for `000001` at 09:15, which Core maps to
  `MISSING/null`. The real 2026-09-30 TD capture represents unavailable anchor
  prices as NULL (zero `px_milli=0` among 15,645 auction rows). Recovery may
  replace zero only for these three anchor-price fields; all other numeric
  zeroes remain values. Regression tests cover all three anchors and a generic
  zero counter. `RecoveryResultV1.is_available_by(cutoff_ms)` compares declared
  metadata only and does not authenticate historical availability. Full Core
  suite: 845 passed; compileall and diff-check pass. No real Wencai recovery
  result was exercised; TASK-008 remains `PARTIAL_EVIDENCE` and recovery
  integration is not closed.

- [OBSERVED 2026-10-08 — same-date 09:20/09:24 Q2-to-TD field diagnostic]
  A file-only comparison of sealed 2026-09-30 same-date Q2Frame and TD auction
  rows selected each symbol's greatest Q2 source second no later than that
  TD row's whole-second source timestamp. Q2 `am/br/ar` versus TD
  `match_amt_yuan/rest_bid_amt_yuan/rest_ask_amt_yuan` differed for 09:20
  counts 231/197/155 of 5,210 rows and 09:24 counts 269/246/208 of 5,215;
  every observed difference was among source-time gaps of 0–3 seconds, while
  all rows with gaps of 4 seconds or more matched. At 09:25, all three fields
  matched for 5,220/5,220 observed TD rows. This association motivates
  feature-scoped investigation but does not prove causality, Rabbit arrival,
  historical Redis visibility, or `available_at`; the maximum differences
  are material, not assumed rounding noise. Whole-second truncation is a
  diagnostic convention, not a timing gate. Evidence:
  `docs/work/handoffs/TASK-008-ANCHOR-Q2-FIELD-ALIGNMENT-20261008.md` and
  `/home/exedev/validation/task008-anchor-q2-field-alignment-20260930-20261008T061949+0800/`.
  The analyzer's targeted tests (3), full Core suite (857), compileall, and
  diff-check passed; only dependency deprecation warnings were emitted.
  TASK-008 remains `PARTIAL_EVIDENCE`; NORMAL opening remains `UNPROVEN`;
  M3-1 remains blocked and TD write health remains unproven.

- [OBSERVED 2026-10-08 — anchor Q2/TD candidate aggregate impact] The same
  sealed 2026-09-30 inputs were reprocessed to add pairwise-valid Q2/TD sums,
  signed net differences, and gross per-symbol absolute differences. For the
  event-time candidate cohort, 09:20 net `am/br/ar` deltas were
  +7.35m/+4.52m/+0.63m yuan (0.35%/0.04%/0.06% of TD sums), while gross
  per-symbol absolute differences were 8.38m/11.30m/8.42m yuan. At 09:24,
  net deltas were +18.14m/+6.79m/-3.40m yuan (+0.35%/+0.06%/-0.26%); gross
  absolute differences were 18.22m/23.23m/19.90m yuan (0.35%/0.20%/1.53%).
  All three 09:25 sums still match exactly across 5,220 rows. Small net deltas
  can conceal larger offsetting per-symbol differences. TD assembly metadata
  and the re-run summary both show one exact TD timestamp per tag:
  09:20:03.276, 09:24:10.014, and 09:25:06.026. Thus the cutoff is common
  within each anchor, while selected Q2 source timestamps vary by symbol.
  These event-time candidate sums do not prove atomic/live Redis visibility
  or producer parity. Added counters and cutoff metadata are regression
  tested; targeted tests: 5 passed, full Core suite: 859 passed, compileall
  and diff-check passed. Evidence:
  `docs/work/handoffs/TASK-008-ANCHOR-Q2-FIELD-ALIGNMENT-20261008.md` and
  `/home/exedev/validation/task008-anchor-q2-field-alignment-final-20260930-20261008T062642+0800/`.
  No data source or production service was accessed by this follow-up.

- [OBSERVED 2026-10-08 — same-date anchor plate-impact sensitivity] The same
  sealed per-symbol candidate evidence was grouped using the frozen
  2026-09-30 engine-next stock-to-one-plate map (5,964 symbols, 450 labels;
  map effective time 08:30:32.429671). Captured TD coverage in that mapping was
  5,141/5,210 (09:20), 5,146/5,215 (09:24), and 5,151/5,220 (09:25); 69 TD
  symbols at each anchor were unmapped, while 823/818/813 map members were
  absent from those captures. Thus the comparison is not full-market coverage.
  All per-plate `am/br/ar` partitions reconcile exactly to their mapped
  cohort totals. On the mapped intersection, 09:20 had 229/195/153 differing
  symbols and 8.38m/11.30m/8.15m yuan gross absolute differences; 09:24 had
  265/242/208 differing symbols and 17.78m/22.28m/19.90m yuan. At 09:25 all
  three fields match across 5,151 mapped observed symbols. The largest notable
  plate concentration includes 09:24 `ar` for 房地产 (39 observed mapped
  members; 3.13m yuan gross); 09:24 `br` for 英伟达 has 2.98m across only four
  members and is not a broad-market claim. NULL/invalid/unmapped values are
  never coerced to zero. This is a sealed-file sensitivity diagnostic only:
  it does not invoke the production plate assembler or prove the map was
  visible at the auction instant, Rabbit arrival, historical Redis visibility,
  `available_at`, or full-market coverage. Side effects `NONE_OBSERVED`; task
  state unchanged. Unsupported field statuses are rejected; five focused
  tests pass and the full Core suite is 864 passed (three dependency
  deprecation warnings), with compileall/diff-check passing. Evidence and
  limitations:
  `docs/work/handoffs/TASK-008-ANCHOR-Q2-FIELD-ALIGNMENT-20261008.md` and
  `/home/exedev/validation/task008-anchor-q2-plate-impact-final-20260930-20261008T063147-v2/`.

- [VERIFIED 2026-10-08 — production plate path is not the one-map diagnostic]
  Read-only system metadata resolves the running engine-next process cwd and
  `current` symlink to release `20260903_e272842`. Its auction bucket helper
  consumes full `IntradayContext` snapshots, resolves up to two plate names
  with 1.0/0.6 weights and generic-plate reduction, filters
  `abs(current_pct)>0.35`, and sums only positive `auction_amount`; snapshot
  assembly prefers an auction-row amount over the Q2 `am` fallback. The
  same-date `market:stock_plate` artifact contains only one primary plate per
  symbol, and no complete same-time `real_plate_names`/IntradayContext capture
  was found in the searched 2026-09-30 validation artifacts. Therefore the
  all-plate unweighted Q2/TD candidate table is a primary-map sensitivity
  diagnostic, not production auction-bucket parity (`NOT_COMPARABLE`). The
  retained same-day context probe contains only three selected premarket
  symbols with no latest quote timestamp. The 07:07 key inventory shows
  date-scoped Q2/auction/hot/yesterday keys absent then; undated global map,
  s2p, and reason hashes had counts 5,964/2,983/2,559 but historical versions
  are `UNKNOWN`, so these counts do not recover the 09:20/09:24/09:25
  per-symbol multi-plate context. The
  exact-release pure fact assembly artifact, checksum-verified, reports
  `PARTIAL`: market overview/mapping available, plate facts unavailable due
  5,210 frozen-anchor vs 5,220 TD symbols; 10 TD-only rows are `UNKNOWN`, not
  inactive. A separate counterfactual plate-delta helper call fails on five
  09:25-only symbols missing 09:24; it was not the production report path.
  Core must keep those anchor deltas unavailable rather than fabricate zero.
  No service/source was modified. Full evidence and the required input caveat:
  `docs/work/handoffs/TASK-008-ANCHOR-Q2-FIELD-ALIGNMENT-20261008.md` and
  `/home/exedev/validation/task008-same-date-production-assembly-20260930-20261002T054020+0800/`.

- [OBSERVED 2026-10-09 — post-open Q2/auction follow-up, not opening acceptance]
  A read-only Redis/log capture at 09:42:27–09:42:35 found 5,227 members and
  5,227 readable hashes in `q2:active:20261009`; all were stale under the
  descriptive 10-second age threshold, newest source timestamp 09:39:26
  (183.1 seconds old at read completion), with no missing member/hash in this
  observed set. The set does not prove full-market coverage. The read-only
  `t1-v2-live` progress log reached `wall_lag_ms=188800` at 09:42:59
  (`last_ts_ms` 09:39:51, `ack_fail=0`); cause is UNKNOWN and increasing
  `td_sql` is not proof of TD write health. Same-input local Core projection
  and probe/snapshot hashes repeated; this is not Rabbit/tick-batch parity or
  strategy/NORMAL acceptance. The capture was after the open, not a pre-open
  check. No production write, service restart, Rabbit consume/ACK, or TD write
  occurred. Evidence: `/home/exedev/validation/open-live-followup-20261009T094227+0800/`.

- [OBSERVED 2026-10-09 — offline Q2 anchor transitions]
  Nine real Redis captures from 09:14 through 09:30 each had 5,227/5,227
  active members and readable hashes, with no member/row loss between
  adjacent captures. Across 09:20:07.599→09:24:13.702, `a20` had 1,767
  nonpositive-to-positive fills, 212 positive rewrites, 0 clears, 1,381
  unchanged positive, and 1,867 unchanged nonpositive values. Across
  09:24:13.702→09:25:08.429, `a24` had 764 fills, 708 positive rewrites,
  0 clears, 2,622 unchanged positive, and 1,133 unchanged nonpositive;
  `a25` had 4,872 fills, 0 rewrites/clears, and 355 unchanged nonpositive.
  The 09:17→09:20 capture also observed 1,593 new positive `a20` values.
  All 5,227 common Q2 rows had per-symbol-identical `a20/a24/a25` values in
  09:25:06→09:30 and 09:30→09:42 comparisons; there was no sample from
  09:30:13 to 09:42:27, so endpoint equality does not exclude transient
  changes inside that gap. The inspected release source truncates event time
  to whole seconds and compares inclusively (`hms >= 92000 && hms <= 92020`,
  correspondingly `92400..92420` and `92500..92520`), so the full `:20`
  second is eligible. There was no capture from 09:24:13.702 to 09:25:06.323;
  this includes the final eligible `09:24:20` second and the post-window
  09:24:21–09:24:29 seconds. The observed differences cannot be located on
  either side of window close and do not prove late arrival, cause, exact
  arrival time, or Rabbit order. Stored freeze timestamps were 09:20:03.138,
  09:24:10.059, and 09:25:06.248; sub-second offsets are observations, not
  gates. Full observed-cohort counts, capture hashes, and limits:
  `/home/exedev/validation/open-live-followup-20261009T094227+0800/offline_anchor_transition_audit.md`.

- [CONTRACT_TESTED 2026-10-09 — real-capture auction revision behavior]
  A 20-symbol, all-Shenzhen `a24` sample was retained as a fixture; all 20
  before/after rows were independently matched to source captures and their
  hashes. The regression verifies immutable revision summaries/hashes and
  independently reproducible observation hashes, not historical per-symbol
  row retrieval. `observe()` may create a superseding revision when an
  observed primary value changes; recovery remains fill-only and does not
  overwrite an already observed primary field. Revision summaries plus
  external captures satisfy the current contract; per-revision per-symbol
  row storage/API is deferred until a concrete consumer requires it.
  Focused regression: 1 passed; `tests/test_auction_timeline.py`: 53 passed;
  `tests/test_opening_strategy.py`: 10 passed. These are contract tests, not
  opening acceptance. The nine source captures total 29,969,468 bytes and the
  original checksum manifest passed.

- [PROCESS_STATE 2026-10-09 10:43 — paused full-window replay]
  Current-code full-window replay PID 3831221 remained stopped at offset
  339,845,120 / 342,636,341; source input hashes remained
  `c6317dcf444ca4b54c36cba43713294ccdf04ba325c1e2abb603c29b67d5a1a4` and
  `91daad1c6ec2236796e25b6ce4e5fcf66a077d58c2d1159e3e8e3754b145cc58`.
  It was not resumed during market hours. After close, recheck process, input
  hashes, t1-v2 lag, and source mtimes before deciding resume versus restart.
  The inspected runtime release was `20260923_tdstop0945b` (recorded base
  commit `9fd4a42b3f3944235da89e1ae2278ea93cff193c` plus local patch), not the
  development candidate `b2aa169`; metadata is not independent build proof.
  TASK-008 remains `PARTIAL_EVIDENCE`; NORMAL opening and TD write health remain
  `UNPROVEN`.

- [VERIFIED 2026-10-28 C571 — derived daily datasets] `daily_indicators` and `daily_report_features` are produced by the pure builders in `data_pipeline/derived_daily.py` (source `derived_v1`, `provider_chain=[]`, manifest `inputs` mapping + `input_refs`), gated on a present daily_kline partition (>= PROVISIONAL) and re-derived as a new version when any recorded upstream version changes; details, ledger evidence for the 2026-10-26/27 non-trigger and the cross-partition dependency block, unit/window facts and limits: `docs/DAILY_INDICATORS.md`. Real persisted daily_kline `pct_chg` is percent points (not bp as `docs/DAILY_KLINE.md` states). `startup.fetch_item` now verifies the partition postcondition with the post-job clock. `ArtifactCatalog` hashes only a Mapping `inputs` into the version, and does not move `latest` within the same trade_date for non-kline datasets (storage.py, not changed by C571).
- [VERIFIED 2026-10-28 C589 — real input test evidence] The read-only Redis q2 snapshot for 2026-10-28 contains 5,226 active symbols/hashes (SHA-256 `ff2e93e4ffaf00d7ea3f8300d26c36927e2f8a08629ef4df03e9dcd361718f85`); the direct read-only contract formed 5,215 q2-final rows and 5,215 intraday-checkpoint rows. The Kaipan 2026-10-27 live check returned 41 pool rows across levels 1–5. These are date-specific observations, not universal coverage claims. The single WenCai raw capture attempt did not complete and persisted no page JSON; its cause is unknown and no second capture was made. Evidence: `fw/reports/C589.md`, `fw/evidence/C589/`.
