# Changes

## 1.66.0

- Added optional `make install PREFIX=…` and `DESTDIR` package staging for the executable and the new local manual. Existing names and symbolic link components are refused.
- Tested the installed CLI from a separate working directory. Added failure cases for concurrent installers, changed destinations, restrictive masks, copy failures and untrusted source types.
- Checked the manual's command list against native help and exercised both examples on generated trees.

## 1.65.0

- Added `inspect --summary --depth N` for logical directory sizes and counts by kind. Each entry belongs to one parent group. The report works with a saved snapshot or a selected recording endpoint.
- Added global `--largest N` ranking and external batches for large grouped reports. Growth and inventory share the same parent traversal, ordering and tie handling.
- Tested sparse and raw paths, non-file kinds, equal sizes, checked byte sums and damaged temporary runs. Added a size versus growth demo and a 60,000-path benchmark.

## 1.64.0

- Added repeatable `--kind` to `diff`, `compare`, `check`, `watch` and `history --transitions`. Replacements match either endpoint once and moved files remain paired.
- Preserved full checkpoints, summary file totals and path history qualification. Reports, change statuses and watch triggers use the selected events.
- Added a release guide symlink demo and independent native and CLI models for all seven entry kinds.

## 1.63.0

- Added `watch --wait-settled`. Catch up from a saved baseline or wait for the selected event threshold, then stop once every captured path has settled or reverted.
- Kept reports live while edits settle. Independent stop limits and failed saves retain their previous behavior.
- Tested 194,407 simulated polls, hidden edits, interrupted saves, cancellation, retry timing and resumed delta chains. Added a runnable checkpoint and quiet restart walkthrough.

## 1.62.0

- Added `watch --debounce-stats` with per-poll counts for new, updated, canceled, pending, settled, forced and visible changes. Metrics go to stderr and can accompany scan counters.
- Preserved ordinary event bytes and stop behavior. Rejected observations produce no debounce record. Failed metric delivery prevents event and checkpoint publication for that poll.
- Added a multi-root demo, a native paired simulation and CLI tests for delayed edits, recovery, reporting failures and combined metrics.

## 1.61.0

- Added independent per-poll `watch --limit-pending` and `--limit-settled` guards. Overruns reject the whole observation before changing the settled state, reporting edits or saving a step.
- Covered hidden edits, deadline recovery, simultaneous pending and settled sets, exact limits, prior recording preservation and a generated bulk-removal example.
- Added a deterministic native state oracle and a benchmark comparing early and late refusal with an accepted 30,000-file backlog.

## 1.60.0

- Added repeatable `--sha256` selectors to `inspect` and `duplicates` for exact file digest matches, including earlier recorded states.
- Added `inspect --check` to report whether any entry matched, including when writing summaries with zero-count labels or ranking privately.
- Added an obsolete asset search, independent report checks and a 192-digest benchmark on 50,000 generated entries.

## 1.59.0

- Added `history --transitions --order step` for chronological reports with ties ordered by root and raw path. The default keeps each path’s edits together.
- Added private batched ordering, corruption tests and a worked example that reconstructs a maintenance window across two roots.
- Separated native compilation rules from demo and test recipes. The default optimized build omits debug data. Set `CXXFLAGS` for debugging when building a fresh extraction.

## 1.58.0

- Added `history --most-changed N` to rank selected paths across roots with deterministic ties, even for filenames outside UTF-8.
- Supported verified ranked stdout with `--stream-steps` and private external ranking with `--chunk-entries N --output NEW`.
- Tested filters, malformed tails, tie boundaries and very large endpoint pairs. Extended the private sorter to hold two full-sized entries while preserving the input size limit.

## 1.57.0

- Added `squash --after-scan` to produce a compact delta between any two recorded states. Added `--reverse` for recordings and explicit chains so a later inventory can reconstruct an earlier one.
- Preserved chronological verification and prefix seals in both directions. An empty result still requires a valid chain.
- Added an inventory recovery exercise, independent comparisons across windows and a 40,000-path benchmark with a memory limit.

## 1.56.0

- Added `history --transitions` with adjacent metadata, local steps and original scan numbers. A path’s changes stay together even across quiet observations.
- Applied `--event` and `--ignore-mode` to individual transitions after whole-path selection. Preserved the correct starting metadata after a hidden event.
- Added a restored symlink example, independent event-sequence checks, publication failure tests and a memory-capped workload.

## 1.55.0

- Added `growth --recording DIR` for any pair of recorded states and `duplicates --recording DIR` for an earlier or final inventory. Both support prefix seals, streamed validation and disk-backed reporting.
- Reused the same pinned starting inventory for every duplicate pass and applied the recording-directory checks to private outputs.
- Added a packaging regression demo, a 60,000-path storage workload and comparisons with independently assembled inventories.

## 1.54.0

- Added `diff --recording DIR` with optional lower and upper scan bounds. Compared the two inventories directly, including move inference, selection, file totals, prefix seals and private disk-backed reports.
- Shared the comparison code across recorded, saved and live sources. Kept move witnesses from both endpoint inventories, including unchanged and hidden copies.
- Added a deployment demo, comparisons against independently generated snapshots, checks for changed or damaged inputs and a large streamed benchmark.

## 1.53.0

- Added `watch --duration-ms N` and `--max-events N`. A time limit cuts short long interval waits. Event limits count individual selected changes even for summaries and keep complete polls intact.
- Tested resumed, filtered, pending and deliberately delayed scans alongside over three million simulated deadline and event-count checks.
- Added a deployment backlog example with optional timing and checkpoint verification.

## 1.52.0

- Added repeatable `history --net NAME` and `--min-changes N` across snapshots, deltas and recorded windows.
- Applied both filters to details, summaries, step totals and exit status. Preserved original event types and quiet steps.
- Added a build example, an independent model of selected histories, invalid-input and overflow tests, and a dense rollback workload.

## 1.51.0

- Added `history --after-scan N` to restrict reports to later transitions in a completed recording. Combine it with `--through-scan` for a bounded window.
- Rebased step ordinals and endpoint classifications within the window, retained original scan numbers and verified the entire prefix through the upper bound.
- Added a deployment rollback example, generated history windows, integrity and arithmetic checks, and a 50,000-path workload.
- Added a synchronized 32-worker result and exception stress test. Reserved descriptor headroom for sanitizer diagnostics in the parallel scan test while preserving the ordinary descriptor cap.

## 1.50.0

- Added direct `inspect` and `links` queries on recordings, including scan cutoffs, expected seals, link traces, filter export, summaries and batched rankings.
- Passed the final entries from ordinary and two-pass chain verification directly to the query engine. The reader validates every selected state. No replay file is required.
- Added a delayed release demo, independent point-in-time fixtures, descriptor, corruption and replacement tests, and a dense 100,000-path workload.

## 1.49.0

- Added `make -s walkthrough` to replay the README and guide commands with the native executable on generated temporary trees. The test checks exit codes, private file modes, comparisons, debounce behavior, cache counters, rollback histories and recording continuity.
- Split the first-run example and workflow index from the [detailed command guide](docs/guide.md). Kept the complete command examples, including explicit scope and expected status for a changed live tree.
- Added local link, heading, Makefile target and source package checks to the standard test suite.

## 1.48.0

- Added `links --status NAME` for outcome filtering and `--trace` to show each symlink expansion immediately before its result. Multiple statuses combine. Summary counts and check status apply only to matching sources.
- Kept expansion traces local to one result, with up to 40 borrowed node references. The same root, raw-byte, source-selection and cycle rules apply to all modes.
- Added a release shortcut repair demo, hand-checked routes, generated graphs, private output failure tests and a 30,000-source benchmark.

## 1.47.0

- Added `--chunk-entries N --output NEW` to directory growth reports and large `inspect --largest` rankings. Ordered batches share the same private, checksummed temporary storage as large comparisons.
- Preserved raw path ordering, unsigned 64-bit change magnitudes and deterministic ties. Damaged rows beyond a ranking cutoff also prevent publication.
- Added a zero-net build example, independent sparse and raw-byte fixtures, scratch read and write failures, a 180,000-directory workload and a 200,000-file tie test.

## 1.46.0

- Added private `--output NEW` files for `inspect`, `verify`, `growth`, `links` and `explain`, including verification of sealed recording prefixes.
- Streamed saved inventory details and released completed root indexes for saved link reports and all link summaries. Snapshot readers now check for cancellation before reading each record.
- Added a five-report release review, independent byte comparisons, fault tests and a 37-root inventory and link workload.

## 1.45.0

- Added `duplicates --output NEW` to stream matching paths into a private file and `--chunk-entries N` to group signatures on disk.
- Preserved cross-root counts and original path order even when one group spans many batches. The detailed writer validates the open inventory again before publication.
- Added dense and sparse independent fixtures, injected failures for every temporary file, a release bundle example and a 180,000-path workload.

## 1.44.0

- Added `diff --moves --chunk-entries N --output NEW` and extended batched live comparisons and checks to use the same external move index.
- Reused checked anonymous runs to sort file occurrences by signature, then confirmed pairs by path. Hidden witnesses and changed permissions preserve ordinary move semantics.
- Added independent seeded comparisons, rewind and silent read faults, a documentation reorganization demo and a dense 80,000-move workload.

## 1.43.0

- Added `seal --recording DIR` and `--expect-seal FILE` on recording readers to detect a lost suffix, renamed scans or a changed history relative to a separately saved reference.
- Kept normal validation of the selected chain after a matching seal. A mismatch suppresses reports, watch startup and publication.
- Added a partial-backup demo, exact transcript checks, publication and alias tests, and a verification benchmark with 1,200 recorded steps.

## 1.42.0

- Added `--through-scan N` to all six recording readers for inclusive verification, replay, compaction, history, live checks and independent resumed watches.
- Checked the entire directory and protected every member against redirected writes while limiting content validation to the requested prefix.
- Added a recovery demo, a 1,200-step workload and tests for gaps, zero and maximum scan numbers, later corruption, aliasing and replacement during publication.

## 1.41.0

- Added `history --by-step` to display the ordered changes, signed regular-file counts and byte differences at each transition. Recorded sessions also preserve the original poll numbers.
- Kept identity steps and quiet selected labels in the output while allocating counters only for active pairs. Both ordinary and streamed readers verify the inputs before emitting results.
- Added a preview rollback example, a generated history oracle, overflow and atomic-write tests and a 400,014-change timeline workload.

## 1.40.0

- Added `compare --chunk-entries N --output NEW`. Both local captures now support external sorting and verified anonymous inventories on the report filesystem.
- Deferred metrics until the complete report is staged. Both roots and the destination are rechecked after metrics writes. Move inference remains global across batches.
- Added independent byte-level tests, temporary read and rewind fault injection, a cross-batch move demo and a dense 80,000-path workload under a 48 MiB address-space cap.

## 1.39.0

- Added `compare --left NAME=DIR --right NAME=DIR` for a direct comparison of local trees. The command shares capture filters, move pairing, summaries and report selection with the existing workflows.
- Bound both sets of roots up front, protected saved reports from placement within either tree and added independent scan budgets and metrics per side.
- Added a documentation release example, differential tests against saved snapshots, output and root replacement tests, and a timed comparison on 8,000 files per side.

## 1.38.0

- Added `check --recording DIR` and `watch --recording DIR` to compare live roots against a completed session and start an independent continuation.
- Kept the saved capture policy, all root labels and original file identities through startup. New outputs must stay outside the source recording.
- Added a two-session release demo, a 150,010-operation workload and tests for misplaced outputs, lookalike member names, a detached source and a recording changed during a blocked report.

## 1.37.0

- Added `--recording DIR` to `verify`, `replay`, `squash` and `history`. These commands accept quiet sessions and sort recorded steps by poll number.
- Pinned recording inputs, rechecked their identities and metadata before release and kept saved reports outside the session directory.
- Added a closed-session replay demo, a 1,200-step descriptor benchmark and tests for late replacements, unexpected files, malformed scan numbers and output aliases.

## 1.36.0

- Added `watch --record-steps DIR` to keep a replayable baseline and numbered deltas for fully settled observations, including report-hidden changes.
- Pinned the empty recording directory, checked placement and published each file independently after flushing the report. Prior steps survive later errors.
- Added tests for pending reversals, renamed directories, concurrent file creators, broken pipes, interruptions and short writes, plus a two-step rollback demo and a 10,000-file benchmark.

## 1.35.0

- Added `history --output NEW` for private reports from snapshots or deltas. Failed validation and short writes leave no partial file.
- Added `history BASE --step DELTA --stream-steps` with `--summary` or `--output`. The two-pass reader tracks changes one path at a time, including removals and fully reverted edits.
- Added a guide rollback demo, independent history models, a 100,004-path benchmark and fault tests for late corruption, renamed inputs and descriptor exhaustion.

## 1.34.0

- Added `squash --stream-steps --output NEW` to compact dense chains without retaining a map of edited paths or all net operations.
- Verified the compacted checksum on a third pass over the same open inputs. Added fault tests for interrupted rewinds, input changes, a short write and descriptor exhaustion.
- Added a documentation rebuild demo and independent comparisons against direct endpoint deltas, including a complete rollback.

## 1.33.0

- Added `--stream-steps` for dense chain verification, saved replay and batched live checks. Two passes validate every state while retaining a current row per input.
- Applied deltas one operation at a time for in-memory replay and live baselines. Failed inputs still discard all provisional changes.
- Added independent dense fixtures, a two-rebuild demo and tests for descriptor exhaustion, in-place edits, renamed inputs, late failures, repeated deltas and exact header limits.

## 1.32.0

- Added `history BASE --step DELTA` for verified histories without materializing intermediate inventories. Repeated unchanged steps preserve their positions.
- Shared path histories, report selection and summary counts between the snapshot and delta forms. A later invalid input releases no partial history.
- Added a rollback demo, a 150,000-entry sparse benchmark, a 130-step descriptor test and checks for damaged, oversized and later-repaired intermediate states.

## 1.31.0

- Added `compose` to combine, project and simultaneously rename whole roots from compatible snapshots. The command checks even unselected input entries.
- Kept file output private. A single anonymous file stores the selected ranges, with checksums on both reads and one open donor at a time.
- Added a relocated-build example, independent large-inventory measurements and tests for ambiguous mappings, label swaps, low descriptor limits, damaged scratch data and header-size boundaries.

## 1.30.0

- Added `watch --summary` for compact event counts and signed byte changes per matching root and poll.
- Tracked settled totals across hidden events without recounting unchanged files. Pending values enter totals only after settlement.
- Added 4,096 simulated comparisons against full recounts, live multi-poll tests, checked 64-bit boundaries, a three-root demo and an output-size benchmark.

## 1.29.0

- Extended `--chunk-entries` to live checks that save a checkpoint or metadata delta, including resumed comparisons with `--step`.
- Reused the original open baseline across passes and staged reports privately. Publication requires a successful stdout flush and a final recheck of root and destination identities.
- Added a sparse-history demo, an independent 100,000-edit benchmark and regression tests for corrupted scratch data, closed pipes, changed inputs, directory swaps and late publication races.

## 1.28.0

- Added `snapshot --chunk-entries N --output NEW` to capture large trees in sorted batches with ordinary snapshot bytes.
- Kept temporary runs anonymous and verified every merge. A retry discards all batches from the failed attempt.
- Added a two-root example, an independent 150,000-path benchmark and tests for damaged runs, write and rewind failures, retries, low descriptor limits and parallel hashing.

## 1.27.0

- Added `diff --output NEW` to publish complete change reports atomically with mode `0600`, including filtered, summary and move reports.
- Bounded memory for dense ordinary file reports and large saved deltas. Sparse deltas still use one input pass.
- Added an independent all-files-changed benchmark, tests around the exact 1 MiB operation threshold and forced failures of every input rewind.

## 1.26.0

- Added repeatable `--step DELTA` options to live checks and resumed watches. Both commands can compare against the last verified endpoint and append a metadata delta directly.
- Shared the in-memory replay path and reused each fully verified target digest for the next step.
- Added a three-step demo, independent live acceptance tests and timing comparisons with explicit replay.

## 1.25.1

- Timestamped watch observations at scan completion. A blocked metrics stream can no longer cause a premature quiet, maximum-delay or idle decision.
- Protected existing destinations and recognized input names from append-mode diagnostics, including hard-link aliases and later argument failures.
- Added regression coverage for blocked pipes, filename collisions and equivalent globs with different stored spellings.

## 1.25.0

- Added `watch --from BASE --delta-output NEW` for a compact record of the last settled state. It saves hidden changes and cancels reversions.
- Kept the verified base digest and original metadata for paths with net changes, without another full inventory or a late read of the baseline.
- Added a 256-file replay demo, a native endpoint oracle and watch tests for pending edits, redirected streams, late collisions, shutdown and baseline replacement.

## 1.24.0

- Added `growth` for signed byte changes grouped by directory, with a configurable depth, ranking, threshold and direction.
- Shared the sorted two-snapshot merge with diffs, deltas and history. Ranked growth reports retain a stack of open prefixes and a bounded list of results.
- Added a generated build-size demo, independent arithmetic and path tests, and a 200,000-directory memory benchmark.

## 1.23.0

- Added optional entry, total logical byte and individual file size limits to all live operations. Each complete capture must fit before it can produce a report or a saved observation.
- Counted hard-link paths and cached entries independently across roots. Failed attempts restart with fresh accounting.
- Added boundary, overflow, parallel scanner, warm-cache, retry and checkpoint tests plus a two-root budget demo.

## 1.22.0

- Added `explain` to test hypothetical paths against capture globs, editable profiles or verified snapshots, including the first blocking prefix and traversal decision.
- Shared path component validation and filter matching between explanations and normal processing.
- Checked predictions against independent rule models, real temporary captures and malformed queries, including raw byte names.

## 1.21.0

- Added opt-in `watch --unstable-retries N` for bounded whole-scan recovery after the original three attempts. Confirmed bound roots on both sides of each recovery wait.
- Restarted idle and quiet clocks after extended recovery. Preserved the original maximum deadline, forced fresh hashes and prevented checkpointing interrupted recovery.
- Added scripted retry traces, a separate test-only short-read simulator and a live write-burst experiment on a generated 16 MiB file.

## 1.20.0

- Added live report filters for labels, paths, event types and mode-only changes after per-path debouncing.
- Added `watch --until-change` to flush the first matching batch and stop, and `watch --check` for scriptable exit status.
- Tested fresh and resumed watches, complete hidden state, pending checkpoint refusal and a clean restart after an ignored mode edit.

## 1.19.0

- Added `duplicates SNAPSHOT` with cross-root grouping by size and SHA-256, inclusive size filters, a global summary and check status.
- Bounded the grouping index with validated rereads of the original descriptor. Detailed rows retain stable path order, including raw byte names.
- Added an independent oracle, a hard-link demo, 110 block-size comparisons and a 300,000-entry memory benchmark.

## 1.18.0

- Added `links SNAPSHOT` to audit symlink chains from saved records alone. The report distinguishes missing targets, filtered evidence, absolute paths, escapes, non-directory traversal, cycles and expansion limits.
- Added per-label summaries, report filters, check status and a generated offline release tree demo.
- Compared raw NDJSON against an independent oracle over seeded link graphs, sparse ancestors, unusual byte names and boundary cases.

## 1.17.1

- Protected saved inputs and encountered live files against append-mode stdout and stderr collisions, including hard links. Suppressed diagnostics to a colliding input.
- Prevented watch checkpoint publication when the startup message cannot be written.
- Enforced the 16 MiB sealed header limit when generating live deltas and replaying intermediate states.

## 1.17.0

- Added `squash BASE DELTA...` to turn a validated metadata history into one endpoint delta. Temporary names and reverted edits disappear from the combined delta.
- Tested exact agreement with direct deltas and replay, including malformed intermediate states, private output and large sparse histories.

## 1.16.0

- Added `verify BASE DELTA...` to check a complete chain and return a single receipt.
- Reduced memory use for `replay --output NEW` by merging the pinned base with the latest operation at each edited path. Standard-output replay still validates the complete inventory before emission.
- Added independently sealed valid and invalid chains, descriptor-limited replay and a 200,000-entry sparse-chain benchmark.

## 1.15.0

- Added `--event` and `--ignore-mode` to live and saved comparisons. Pairing occurs before event filtering. Checkpoints continue to capture the complete observation.
- Added focused help for every command, grouped demo and benchmark targets, and compiler-generated header dependencies.

## 1.14.0

- Added `--filters-from` for editable UTF-8 profiles and verified snapshot donors, plus `inspect --filters` for exporting portable globs.
- Kept capture and report filters separate. Tested rebindings, escaped Unicode, malformed profiles, oversized input and corrupted donors.

## 1.13.0

- Added `check --checkpoint NEW` and `check --delta-output NEW` to save the exact live observation behind a report. A scoped report can still advance the full baseline.
- Reused private atomic output and the existing delta wire format. Output failures prevent publication before commit.

## 1.12.0

- Changed saved `diff --moves` to stage changed paths and recheck potential pairs against the same open files. Live reports share the pairing logic.
- Added 32 seeded move fixtures, a reader probe for file changes between passes, and a bounded-memory 200,000-file rename benchmark.

## 1.11.0

- Added `watch --max-delay-ms` for continuously changing paths and `--idle-ms` for automatic exit after activity stops. Both are opt-in.
- Compared the timing logic with an independent C++ history model over 169,867 simulated polls. Added native CLI tests and a three-scan checkpoint example.

## 1.10.0

- Applied `--label`, `--only` and `--omit` to saved differences, live checks and history. Only selected paths affect summary totals and change statuses.
- Preserved full input validation, move uniqueness and original history step numbers. Added an independent selection oracle and a release-folder example.

## 1.9.0

- Added `inspect` for offline filtering, per-root kind and byte summaries, and bounded largest-file ranking. Included a separate query oracle and a demo with no remaining live inputs.
- Rejected missing option values that looked like flags and checked writes to the requested scan metrics stream.
- Source archives now use private permissions. Verification executes the extracted packager and pins the Python interpreter used by Make.

## 1.8.0

- Added `--jobs 1..32` for bounded parallel reads and SHA-256 on live scans. Single-worker behavior remains the default.
- Added exception and cancellation tests, low-descriptor scans, live cache refresh comparisons and a rotating benchmark. A four-worker scan of the 64 MiB fixture produced the same snapshot as one worker.
- Added a local release builder that tests the extracted CLI and checks byte-identical ZIP reproduction.

## 1.7.0

- Added `history` with adjacent event totals, endpoint classifications, activity-sensitive `--check` and per-root summaries.
- Added a temporary-marker demo and a separate history oracle that checks original and reversed sequences, repeated observations and corrupt inputs.

## 1.6.0

- Streamed snapshot verification, ordinary saved-file comparisons and metadata delta generation. No partial output is released if an input fails late.
- Added byte-ordered hierarchy validation using active directory prefix lengths, independent full-map comparisons, and a 200,000-entry bounded-memory benchmark.

## 1.5.0

- Added compact checksummed local `delta` files and `replay` for single-step or ordered multi-step inventory reconstruction.
- Shared strict manifest reading and atomic private output across commands. Included independent schema, replay chain, corruption and output tests.
- Added a reproducible three-version history example that checks final bytes without a live root.

## 1.4.0

- Added `--stats` for per-scan work and elapsed time on stderr without altering snapshot or event output.
- Added opt-in watch digest reuse with identity and timestamp checks, cold restarts, transactional cache updates, and periodic full reads through `--rehash-every`.
- Added a steady-state benchmark and independent tests for eviction, same-size rewrites, mode changes, renamed directories and filter counters.

## 1.3.0

- Added `watch --from` to reconcile downtime with a saved snapshot and rebind its logical root labels.
- Added `watch --checkpoint` to save a settled observation after a clean, flushed event stream. Checkpoint destinations are pinned and revalidated.
- Added a restart demo, replay fixtures and regressions for failed pipes, graceful signals and output directory replacement.

## 1.2.0

- Added `snapshot --output FILE` with private atomic publication, no overwriting, output placement checks and guarded cleanup on failure.
- Added exact prefix pruning for anchored includes and a separate grammar oracle. Updated examples to create private snapshots.
- Added concurrent writer, forced short write, byte limit, symlink destination and depth-limit regression tests.

## 1.1.0

- Added conservative same-root move inference to `diff` and `check` with `--moves`.
- Added `--summary` for per-root event, file and byte counts. Existing flags, default output and the snapshot format remain compatible with 1.0.
- Added independent move and summary fixtures, byte-path tests, overflow protection and two demo views.

## 1.0.0

- Added native Linux `snapshot`, `verify`, `diff`, `check` and `watch` commands.
- Included deterministic glob filters, checksummed NDJSON, descriptor-based traversal and per-path quiet periods.
