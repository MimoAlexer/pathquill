# Measuring Pathquill

The timings below are examples from one Linux x86-64 cloud computer with GCC 14.2, OpenSSL 3.5 and warm local filesystem caches. The programs use generated fixtures and verify the results of each run. Storage, CPU utilization, scheduling and filesystem behavior affect the numbers.

## Reproduce the workloads

| Command | Fixture | Measurements |
| --- | --- | --- |
| `make -s bench` | 1,024 files of 4 KiB, 32 folders and 32 same-size rewrites | Seven fresh processes after warm-up for each command |
| `make -s bench-compare-chunks` | 80,000 paths per side and 80 hard-link groups on each side | Saved dense report with batches of 2,048 and a 48 MiB address-space cap |
| `make -s bench-compare` | 8,000 files per tree and 85 differences | Direct capture and report versus two saved snapshots and a diff |
| `make -s bench-live-recording` | 50,000 base paths, three dense steps and three empty live roots | Batched check, exact removal totals and empty checkpoint under a 48 MiB cap |
| `make -s bench-seal` | 1,200 steps and a renamed interior scan | Four alternating verification pairs with and without a saved seal under a 24-descriptor limit |
| `make -s bench-through-scan` | 1,200 steps, scan gaps and a malformed final delta added separately | Verify and replay seven cutoffs under a 24-descriptor limit |
| `make -s bench-recorded-storage` | 60,000 paths at the peak and three dense steps | Directory growth, cross-label duplicate groups and cleanup |
| `make -s bench-recorded-diff` | 50,000 initial paths and recorded changes | Exact comparison output, intermediate totals and an empty rollback report |
| `make -s bench-recorded-queries` | 100,000 paths and three dense steps across 21 labels | Final inventory counts and earlier sealed link outcomes under a 48 MiB cap |
| `make -s bench-recording` | 1,200 deltas in reverse creation order with gaps in scan numbers | Five exact results with a 24-descriptor limit |
| `make -s bench-watch-record` | 10,000 live files and 103 settled edits | Four alternating pairs of ordinary and recorded watches |
| `make -s bench-watch-capacity` | 30,000 missing files and one visible path | Early refusal, late refusal and exact thresholds for pending and settled changes |
| `make -s bench-watch-summary` | 10,000 visible edits in two generated roots with omitted changes | Six alternating timed pairs of detail and summary output |
| `make -s bench-watch` | 64 unchanged files of 256 KiB | Seven steady polls in each mode after the initial full scan |
| `make -s bench-jobs` | 32 files of 2 MiB | Five processes per worker count in rotating order after one warm-up |
| `make -s bench-compose` | Three snapshots, 180,000 selected entries, 18,000 skipped | Swap two labels and combine seven roots under a 48 MiB address-space cap |
| `make -s bench-chunk-live` | 100,000 live edits and a one-change saved step | Full checkpoint report and one-path report with a complete delta, each under a 48 MiB cap |
| `make -s bench-chunks` | 150,000 generated regular paths across 150 folders | Ordinary snapshot and batches of 2,048, with a 48 MiB cap on the batched process |
| `make -s bench-link-trace` | 30,000 source links with shared targets in four active roots | Saved traces and three outcome summaries under a 48 MiB cap |
| `make -s bench-saved-queries` | 180,000 paths and 108,000 selected links across 37 labels | Saved inventory, saved link report and two summary destinations under a 48 MiB cap |
| `make -s bench-large` | Two synthetic 200,000-row inventories differing in the final row | One process per operation, with a 48 MiB virtual address-space cap |
| `make -s bench-external-moves` | 80,000 unique moves in two active roots, raw paths and permission changes | Saved report in 2,048-record batches under a 48 MiB address-space cap |
| `make -s bench-moves` | Two inventories with 200,000 unique regular files and one rename | Detailed, summary and boundary reports with a 48 MiB address-space cap |
| `make -s bench-external-duplicates` | 180,000 names in two roots, including one 60,000-path group | Batched saved detail with a 48 MiB address-space limit |
| `make -s bench-digest` | 192 candidate digests across 50,000 saved paths | Matching, absent, ranked and duplicate results |
| `make -s bench-duplicates` | 300,000 paths across two roots, with matches across the grouping boundary | Exact member and summary bytes under a 48 MiB address-space cap |
| `make -s bench-footprint` | 60,000 entries and 59,990 parent groups | Full and ranked sizes, ties across zero-byte groups, depths 0 and 512 |
| `make -s bench-external-growth` | 180,000 changed directory groups across three labels | Full report and a 113,217-row ranking under a 48 MiB address-space cap |
| `make -s bench-growth` | 200,000 changed directories across two sparse inventories | Exact ten largest absolute changes with a 48 MiB address-space cap |
| `make -s bench-dense` | All 200,000 entries change across two snapshots | Saved report and metadata delta under a 48 MiB address-space cap |
| `make -s bench-steps` | A 25,000-file base, three deltas and an empty live root | Rotating direct checks, explicit replay plus check and an existing snapshot |
| `make -s bench-stream-steps` | 100,000 paths and 300,010 edits in three dense steps | Verified receipt and saved replay under a 48 MiB cap |
| `make -s bench-squash-window` | Seven steps and 40,000 initial paths | Forward and reverse deltas, an empty rollback and reconstruction back to the base |
| `make -s bench-stream-squash` | Two four-step chains of 400,014 operations each | Exact dense and zero-change deltas under a 48 MiB cap |
| `make -s bench-stream-history` | A four-step rollback with 100,004 affected paths and 400,014 transitions | Detailed private report and stdout summaries under a 48 MiB cap |
| `make -s bench-transition-order` | Six recorded steps and 15,000 initial paths | Exact timeline, path order, filtered rollback and chronological sort on disk |
| `make -s bench-history-rank` | 50,000 paths, five recorded steps | Top seven, near-full external ranking, ties and filtered window |
| `make -s bench-history-transitions` | Dense recorded changes and a filtered rollback | Every transition, visible subsets and suppressed mode changes |
| `make -s bench-history-filter` | 60,004 paths and five steps | Repeated changes, endpoint outcomes, exact totals and a window with no matches |
| `make -s bench-history-window` | 50,000 base paths and a short rollback after dense setup | Full and windowed history reports, summaries, original scans and a damaged prior step |
| `make -s bench-history-by-step` | Five transitions, three roots and 400,014 changes | Ordered counts for explicit deltas, a gapped session and an idle root under a 48 MiB cap |
| `make -s bench-history-steps` | 150,000 original entries and five small deltas ending at the original state | Detail, summary and no-match selection under a 48 MiB cap |
| `make -s bench-chain` | 200,000 base entries and three independently sealed sparse deltas | Chain verification, private replay and compaction under a 48 MiB address-space cap |

## File and watch scans

On one Linux x86-64 run with GCC 14.2, warm local caches and 1,024 generated 4 KiB files in 32 directories, the median over seven new processes was **14.06 ms** for a snapshot, **6.24 ms** for verification and **9.49 ms** for a two-snapshot diff containing 32 edits. The benchmark includes startup, reads, hashing, serialization and stdout capture. Results vary by storage, CPU and load. Run `make -s bench` for local numbers.

A separate selective-scan comparison used 4,096 generated files organized into 64 equal branches. Selecting one branch took a median of **4.80 ms** with prefix pruning and **12.00 ms** on version 1.1 without pruning. Eleven alternating runs of each binary returned identical bytes. Broad patterns such as `**/*.txt` still require traversing all non-excluded directories. The smaller `one branch` case in `make -s bench` uses the standard 1,024-file fixture.

`make -s bench-watch` creates a separate 16 MiB tree of 64 unchanged files. On one run, seven steady polls after the initial mandatory full scan had median scan times of **14.845 ms** with full reads and **0.145 ms** with caching. They hashed 112 MiB and 0 additional bytes respectively, and their output checkpoints matched byte for byte. These times cover the scanner only. Relative savings depend on file size, the number of edits and filesystem behavior.

## Comparing two build trees

`make -s bench-compare` alternates command order across four timed pairs following a warm-up. Both methods produced the same independently predicted change rows and status 1 with `--check`. The benchmark verifies both saved snapshots separately. Times include process startup, scanning, reporting and any snapshot writes. The peak is for a single child process.

| 1.39 comparison | Median time | Maximum child RSS |
| --- | ---: | ---: |
| Direct `compare` | 176.99 ms | 10,336 KiB |
| Two `snapshot` runs and `diff` | 289.74 ms | 10,336 KiB |

Use the second approach when you also need the inventories for later inspection. For a smaller run, use `python3 -B examples/compare_bench.py ./pathquill --rows 150 --rounds 1`.

## Comparing in batches

The fixture for `make -s bench-compare-chunks` gives every selected path different contents on each side. Each set of 1,000 aliases shares an inode. This keeps fixture creation small and exercises path-based counting. Both the walks and the report count every name. A separate expected stream checks each row, the exit code, private output mode and lack of console output or leftover files.

| 1.40 batched comparison | Wall time | Peak RSS | Saved bytes |
| --- | ---: | ---: | ---: |
| Detail | 2,113.74 ms | 10,052 KiB | 28,080,000 |
| Summary | 2,355.69 ms | 10,052 KiB | 234 |

Each command ran once with a 48 MiB address-space limit. Both modes capture, sort and validate all paths. Rerun both with `python3 -B examples/compare_chunks_bench.py ./pathquill --also-summary`. Add `--rows 1500 --chunk-entries 47 --limit-mib 0` for a quick uncapped check. This 1.40 benchmark omits move inference. Version 1.44 added an external index for batched move detection.

## Recording a settled observation

`make -s bench-watch-record` starts a new resumed watch for each measurement. One scan contains 10,000 regular files and 103 additions, removals, replacements and modifications combined. The same summary and readiness message are required in both modes. Each recording must contain exactly the expected base and delta with mode `0600`.

| 1.36 command | Median time | Maximum child RSS |
| --- | ---: | ---: |
| Watch and summarize | 170.29 ms | 11,932 KiB |
| Watch, summarize and record | 216.22 ms | 12,060 KiB |

Four timed pairs alternated order following a warm-up pair. The recorded command also serialized and synced 1,600,103 baseline bytes and a 17,764-byte delta. A longer watch writes the baseline just once. Time includes process startup and the poll. Fixture setup and independent validation are excluded. Filesystem sync costs vary with the storage device. For a quick check, use `python3 -B examples/watch_record_bench.py ./pathquill --rows 150 --rounds 1`.

## Long recorded sessions

`make -s bench-recording` generates a tiny inventory and 1,200 deltas in reverse order. A counter changes on every step, a temporary file appears and disappears, a setting returns to its original value and a final file appears. The 2,403 changes produce two net operations. Each ordinary reader runs under `RLIMIT_NOFILE=24`. A separate model supplies expected receipt, replay, compact delta and history bytes.

| 1.37 recording command | Wall time | Peak RSS |
| --- | ---: | ---: |
| Verify | 117.66 ms | 9,240 KiB |
| Saved replay | 142.87 ms | 9,112 KiB |
| Saved compaction | 77.38 ms | 9,112 KiB |
| History | 62.87 ms | 9,112 KiB |
| History summary | 73.01 ms | 9,112 KiB |

These are individual child timings. They include directory discovery, validation and report delivery or publication. A larger base increases the cost of repeatedly reconstructing states. More steps increase the size of the filename and metadata index. For a smaller run, use `python3 -B examples/recording_bench.py ./pathquill --steps 40`.

## Querying an earlier inventory

`make -s bench-recorded-queries` generates 100,000 paths across 20 active roots and one empty root. Three dense deltas at scans 5, 8 and 11 bring the session to 46,395,123 bytes. Some source links stay unchanged while the targets they name change kind or disappear in individual roots.

| Query with `--stream-steps` | Selected state | Elapsed | Peak RSS | Result |
| --- | ---: | ---: | ---: | --- |
| `inspect --summary` | 11 | 2,958.01 ms | 11,208 KiB | 3,447 bytes, exit 0 |
| `links --summary --through-scan 10 --expect-seal … --check` | 8 | 1,918.59 ms | 11,084 KiB | 3,694 bytes, exit 1 |

The 1.50 processes ran with a 48 MiB address-space cap. Both queries validated their selected chains. The earlier link audit queried two deltas and returned 1 for unresolved links. The later inventory query read three deltas. Each result matched the expected counts for all 21 labels. Only the recording and its prefix seal remained after the queries.

## Checking recording seals

`make -s bench-seal` measures an ordinary 1,200-step recording under a 24-descriptor limit. It checks the exact base, cutoff and complete seals and compares verification receipts. A renamed interior scan preserves the original chain receipt and invalidates the saved seal.

| 1.43 command | Time | Peak RSS |
| --- | ---: | ---: |
| `seal --output`, one run | 45.13 ms | 10,324 KiB |
| `verify`, median | 47.09 ms | 10,324 KiB |
| `verify --expect-seal`, median | 54.75 ms | 10,324 KiB |

The four timed pairs follow warmup and alternate order. A seal needs an extra header read for each selected member and a directory recheck. Both verify commands check all selected contents. For a quick run, use `python3 -B examples/seal_bench.py ./pathquill --steps 50 --rounds 1`.

## Selecting an earlier state

`make -s bench-through-scan` checks the receipt and private replay file for each selected prefix of a 1,200-step recording. The child descriptor limit is 24. Every case includes discovery and rechecking of the whole directory. The cutoff changes how many delta files are opened and applied.

| 1.42 request | Deltas used | Verify | Replay |
| --- | ---: | ---: | ---: |
| No cutoff | 1,200 | 120.53 ms | 90.93 ms |
| Scan 0 | 0 | 24.78 ms | 34.29 ms |
| Scan 396 | 120 | 50.14 ms | 32.64 ms |
| Scan 398, between steps | 120 | 38.65 ms | 62.70 ms |

These are single-process runs on a shared host. Peak RSS for the four cases stayed at or below 9,200 KiB. Scan 396 and 398 returned identical bytes. The benchmark also checks the point before the first step, the maximum scan number and recovery before an invalid later delta. Use `python3 -B examples/through_scan_bench.py ./pathquill --steps 50` for a smaller run.

## Checking a dense recording

`make -s bench-live-recording` creates 50,000 initial paths and 150,010 operations in three numbered steps. It binds three empty live roots and runs a batched `check --recording` with `--stream-steps`. The expected result is a removal of every one of the 50,004 final paths, totaling 1,000,080 logical bytes. The checker verifies all 647 summary bytes, status 1, and a 181-byte empty checkpoint with mode `0600`.

One 1.38 run took 2,170.96 ms and reached 9,192 KiB peak child RSS under a 48 MiB virtual address-space cap. Timing includes discovery, validation, live scanning, reporting and publication. It excludes fixture creation and independent verification. Use `python3 -B examples/live_recording_bench.py ./pathquill --rows 1100 --limit-mib 0` for a smaller run.

## Watch duration

Run `python3 -B examples/watch_bounds.py ./pathquill --timing` to replay a deployment backlog and measure seven fresh quiet processes. Each process starts from the verified checkpoint, uses a 50 ms duration and a 60,000 ms poll interval, reports one completed scan and exits 0. The median elapsed time was 68.07 ms with a range of 60.95 to 81.18 ms. This includes process startup, baseline validation, reading the generated root, the 50 ms wait and exit. The duration limits when polling can start.

## Debounce counters

`python3 -B examples/watch_summary_bench.py ./pathquill --rows 10000 --rounds 3 --debounce-stats` runs one warmup pair and three alternating timed pairs. Each poll had 10,002 immediate settlements, including two hidden edits. The benchmark verifies every event or summary and the exact debounce counters independently.

| 1.62 report with metrics | Output bytes | Median wall time |
| --- | ---: | ---: |
| Detail | 3,600,000 | 374.05 ms |
| Summary | 240 | 265.89 ms |

Timing includes process startup, scanning, selection, metrics and stdout delivery. A separate native model paired enabled and disabled counters across 13,842 simulated polls in 292 traces. It checked that observations, cancellations and rejected batches behaved identically with and without diagnostics.

## Watch capacity

`make -s bench-watch-capacity` supplies a generated baseline of 30,000 files and an empty live root. Only one path matches the report filter. Each child processes one resumed poll with a 64 MiB address-space limit. The pending runs use a one-minute quiet period. The settled runs publish immediately if allowed.

| 1.61 limit | Pending poll | Settled poll | Result |
| --- | ---: | ---: | --- |
| 100 | 209 ms | 168 ms | Rejected before reporting |
| 29,999 | 457 ms | 208 ms | Rejected on the last path |
| 30,000 | 474 ms | 275 ms | Accepted |

These individual times include reading and verifying the baseline. The accepted pending run produces no output. The accepted settled run writes one summary and a complete empty inventory, including the effect of all 29,999 hidden removals. Every rejected run exits 2 and leaves no checkpoint.

The native state model independently checked 20,046 polls in 808 traces, including 13,272 rejections and 136 additional observations after selected failures. For a smaller CLI exercise, run `python3 -B examples/watch_capacity_bench.py ./pathquill --rows 1500 --limit-mib 0`.

## Watch summary output

`make -s bench-watch-summary` resumes a single poll from a saved state with 10,000 selected edits. Both labels also have one unchanged selected file and one omitted edit. Only the first label has matching events. An independent fixture defines every detailed row and derives the summary from its file sizes. Every byte and the change status are checked after each run.

| Output | Bytes | Median time over six runs |
| --- | ---: | ---: |
| Detailed changes | 3,600,000 | 280.99 ms |
| One summary | 240 | 221.98 ms |

The 1.30 comparison alternates run order after a warm-up pair. Times include a fresh process, reading the saved state, scanning and writing stdout to a temporary file. The byte ratio depends on how many edits settle together, how many labels match and the length of each path. Summaries preserve counts and selected totals while omitting individual paths. The watch still reads and debounces all captured entries.

Run `python3 -B examples/watch_summary_bench.py ./pathquill --rows 1000 --rounds 3` for a smaller sample.

## Large live captures

`make -s bench-chunks` creates 150 directories. Each holds 1,000 hard-linked names for one small file. The fixture creates the names in reverse order. Capture includes the regular paths only. Both runs use a single hashing worker, process every path independently and save a private output file. A Python oracle derives every expected byte and the sealed header directly from the fixture recipe. It also compares the saved outputs in blocks.

| Mode | Wall time | Peak RSS | Child address-space cap | Verified bytes |
| --- | ---: | ---: | ---: | ---: |
| Ordinary | 2,145.55 ms | 51,688 KiB | Off | 24,900,181 |
| Batches of 2,048 | 1,817.37 ms | 9,176 KiB | 48 MiB | 24,900,181 |

In this 1.28 run, batching reduced peak RSS by 42,512 KiB. Timing includes process launch, scanning, hashing, merging and durable output. Fixture creation, independent verification and cleanup are outside the timer. Linux `wait4` measures each child's peak RSS. The ordinary process ran first and the second process could benefit from warm caches. Extra scratch I/O can make batching slower on other storage. No speed ratio is required for the test to pass.

Use `python3 examples/chunk_bench.py ./pathquill --rows 50000 --chunk-entries 4096 --limit-mib 0` for a smaller comparison without the address-space cap. This workload stresses path count. The repeated file inodes make the fixture economical and favor cached reads. Use `bench-jobs` for a larger data volume per file.

## Combining saved roots

`make -s bench-compose` builds three synthetic snapshots in a different order from their final labels. Five roots contain entries. Two selected roots are empty, and one unselected root contains 18,000 entries. The selected data includes sparse paths, raw bytes, symlinks, repeated relative filenames and a simultaneous swap of two labels.

A 1.31 run composed the seven selected roots in **1,639.44 ms** with a peak RSS of **9,136 KiB** under a 48 MiB child address-space cap. A separate generator verified every one of the **29,517,953 output bytes**, including names, filter arrays, row count and final checksum. Time includes the native command's input reads, temporary storage, digest calculation and durable output. Fixture generation and independent verification are excluded.

File output keeps a byte range and checksum per selected root. Each input is opened once and read through its validated end. Temporary ranges are verified again in the new label order. Output to stdout instead retains the selected encoded rows in memory. Use `python3 -B examples/compose_bench.py ./pathquill --rows 5000 --limit-mib 0` for a quick run.

## Large live checks

`make -s bench-chunk-live` creates 100,000 regular paths in 100 groups of hard links, with different live and saved contents at every path. Both checks run with a 48 MiB child address-space limit and batches of 2,048. The second check also replays one saved edit and selects only that path for reporting.

| Saved result | Wall time | Peak RSS | Report bytes | Private file bytes |
| --- | ---: | ---: | ---: | ---: |
| Checkpoint with every edit visible | 4,154.06 ms | 10,180 KiB | 35,100,000 | 16,600,181 |
| Delta after one saved step with one edit visible | 5,954.76 ms | 10,172 KiB | 351 | 17,700,275 |

These figures come from a 1.29 run on the shared reference computer. Each check returned 1 and one scan metrics row. The harness derives expected reports from the fixture, consumes stdout in fixed-size blocks and compares the exact byte length and SHA-256. It validates every saved row, the header checksum, mode and size. The delta contains the one displayed edit and 99,999 hidden edits against the saved step's digest.

Times include reading stdout and saving the file. Generating the fixture, computing expected report digests and verifying saved files are outside the timed region. The runs exercise different work and are not a speed comparison. Move pairing and long chains of dense input deltas can use more memory than this fixture. The destination filesystem needs space for staging.

For a smaller run use `python3 -B examples/chunk_live_bench.py ./pathquill --rows 5000 --chunk-entries 512 --limit-mib 0`.

## Busy-tree recovery

`make -s bench-busy` runs the ordinary CLI for six polls and appends 4 KiB chunks to a temporary 16 MiB file for about 165 ms after the first metrics row. This workload is separate from `make -s benchmarks` because scheduling affects overlap. It compares the last event digest and the saved checkpoint to a fresh scan. No minimum number of retries is required.

Two runs on the reference system each needed three retries on poll 2. That poll took 133.035 ms and 132.836 ms, including the failed attempts and scheduled waits. Both runs emitted one modification and saved a matching checkpoint. Stable polls in these runs took 13.889 to 31.068 ms. Timing and the number of intermediate observations vary with load.

`make -s demo-retries` provides a deterministic counterpart. A test executable links the same CLI objects with a short-read simulator. Three initial incomplete reads force the fourth attempt to recover. Its event and checkpoint are checked against the ordinary executable. The simulator is absent from `pathquill`.

## Dense delta chains

`make -s bench-stream-steps` generates a 100,000-entry base, three deltas and a separate expected inventory. Every surviving file changes at each step. Some names disappear and later return, including keys at the boundaries. A final raw-byte name sorts after the ordinary paths. The 300,010 operations yield 100,004 entries.

For an ordinary and streamed comparison on the same fixture, run `python3 -B examples/stream_steps_bench.py ./pathquill --compare`. Both modes must produce the exact expected receipt and all 15,550,810 replay bytes with mode `0600`.

| 1.33 command | Wall time | Peak RSS | Child address-space cap |
| --- | ---: | ---: | ---: |
| Ordinary verify | 1,603.56 ms | 76,216 KiB | Off |
| Streamed verify | 1,437.59 ms | 8,948 KiB | 48 MiB |
| Ordinary saved replay | 1,566.02 ms | 76,412 KiB | Off |
| Streamed saved replay | 1,587.88 ms | 8,948 KiB | 48 MiB |

The streamed commands read all open inputs twice, sharing one compiled filter set across the reconstructed states. Their memory use is sensitive to the number of steps and the longest row in each input. The ordinary method keeps a map of touched paths and handles one delta file at a time. It can be a better fit for sparse edits or a large number of short deltas.

These are individual child timings on warm local storage, with ordinary commands first. They exclude fixture creation and output validation. The main difference in this run was resident memory. Use `--rows 5000 --limit-mib 0` for a smaller workload without the streamed process cap.

## Compacting dense deltas

`make -s bench-stream-squash` adds a fourth step to the 100,000-entry workload above. Both variants rewrite every key. The first retains changes at the beginning, middle and raw-byte end of the sorted data. The second returns exactly to the base. A separate endpoint generator supplies the expected sealed delta for each variant.

| 1.34 streamed squash | Input operations | Net operations | Saved bytes | Wall time | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| Dense endpoint | 400,014 | 100,002 | 16,650,498 | 3,614.60 ms | 9,176 KiB |
| Full rollback | 400,014 | 0 | 270 | 2,903.19 ms | 9,180 KiB |

Each child ran once with a 48 MiB address-space cap. Timing includes all three validated passes and atomic publication. It excludes generation, the byte comparison and the mode `0600` check. The rollback still has to verify each intermediate state and write a checksummed header. A smaller run is available via `python3 -B examples/stream_squash_bench.py ./pathquill --rows 5000`.

## Compacting a recorded window

`make -s bench-squash-window` compares each compact delta byte for byte with an independent result. Every 1.57 command below uses `--stream-steps` with a private destination under a 48 MiB address-space limit. Times are individual runs and include validation and publication.

| Direction | Operations | Output bytes | Wall time | Peak RSS |
| --- | ---: | ---: | ---: | ---: |
| Scan 5 to 20 | 40,004 | 6,660,942 | 2,287 ms | 11,168 KiB |
| Scan 20 to 5 | 40,004 | 6,660,716 | 2,270 ms | 11,040 KiB |
| Scan 11 to 20 | 0 | 270 | 2,637 ms | 11,040 KiB |
| Scan 11 to base | 40,004 | 6,660,490 | 2,498 ms | 11,040 KiB |

The rollback from 11 to 20 produced only a header. Verification still covered every earlier step through scan 20. For a smaller exercise, run `python3 -B examples/squash_window_bench.py ./pathquill --rows 1500 --limit-mib 0`.

## History from deltas

`make -s bench-history-steps` adds an unchanged step and a rollback to the sparse fixture used by `bench-chain`. A separate timeline describes the four affected names. It specifies their first and last transitions, event counts and net classifications. All 11 changes cancel at the endpoints. One path was restored and three were transient. The command has to validate all six inventories, even for the selection that matches nothing.

| Query on 150,000 baseline entries | Wall time | Peak RSS |
| --- | ---: | ---: |
| Full path histories | 2,286.71 ms | 8,920 KiB |
| Per-root summary | 1,766.07 ms | 8,920 KiB |
| Empty selection with `--check` | 2,779.87 ms | 8,924 KiB |

These are individual 1.32 runs with a 48 MiB virtual address-space cap on each native child. The process keeps the original snapshot open and reads it again to validate each reconstructed state. This fixture has very few touched names. High edit counts use more memory and longer chains require more passes. Use `python3 -B examples/history_steps_bench.py ./pathquill --rows 5000 --limit-mib 0` for a smaller exercise.

## History of a dense rollback

`make -s bench-stream-history` uses the full rollback from the dense compaction workload. Five observations yield 100,000 restored paths and four transient names. The independent checker derives each path's first and last steps, event counts and endpoints from its expected presence across the observations. It verifies all 42,850,832 detail bytes, mode `0600` and three exact summaries, including a quiet label.

| 1.35 streamed history | Wall time | Peak RSS |
| --- | ---: | ---: |
| 100,004 saved rows | 3,534.37 ms | 9,204 KiB |
| Three summary rows | 4,482.84 ms | 9,208 KiB |

Each child ran once with a 48 MiB address-space cap. These individual timings include input validation and report delivery. Both commands reconstruct and check every intermediate inventory. The variation in wall time on this shared machine makes the numbers unsuitable for ranking the two modes. A smaller run is available via `python3 -B examples/stream_history_bench.py ./pathquill --rows 5000`.

## Storage queries on recordings

`make -s bench-recorded-storage` generates a three-step packaging regression. Scan 8 contains 60,000 paths. The queries use `--stream-steps` and disk batches of 1,875 entries. Each native child runs under a 48 MiB address-space limit. Timings cover validation, querying and publication. Independent byte checks run afterwards.

| Report | Wall time | Peak child RSS | Saved bytes |
| --- | ---: | ---: | ---: |
| 45,000 changed directories between scans 5 and 8 | 3,021.83 ms | 11,424 KiB | 7,471,916 |
| 59,999 paths in 12,002 groups at scan 8 | 4,531.80 ms | 11,300 KiB | 10,969,832 |
| No repeated payloads after cleanup at scan 11 | 3,140.67 ms | 11,428 KiB | 0 |

The first two reports selected a sealed prefix through scan 10. The final report covered the complete recording. All three reports matched the independent model, including the empty detail file with status 0.

## Comparing recorded states

`make -s bench-recorded-diff` generates 50,000 base paths, seven recording steps and three labels. Each comparison uses `--stream-steps --check --output` under a 48 MiB child address-space cap. An independent model checks all saved bytes after timing. The bounds fall in gaps between observations.

| Selected scans | Result | Wall time | Peak child RSS | Saved bytes |
| --- | --- | ---: | ---: | ---: |
| 5 to 20 | 50,002 modifications and two additions | 2,184.87 ms | 11,196 KiB | 17,026,136 |
| 5 to 8 | Three summary rows | 1,404.86 ms | 11,068 KiB | 661 |
| 11 to 20 | 783 edits rolled back | 1,909.16 ms | 11,068 KiB | 0 |

The empty report exited 0. Both reports with remaining changes exited 1. Each measurement includes validating the entire selected prefix and publishing the new report. There are no intermediate snapshot files.

## Ordering changes by step

`make -s bench-transition-order` compares 75,018 transitions from a six-step recording in two orders. Two smaller queries restrict the recording window and apply whole-path and event filters. Each 1.59 command uses `--stream-steps` and a private output file under a 48 MiB address-space limit. A separate model checks every row in sequence after timing.

| Report | Events | Output bytes | Wall time | Peak RSS |
| --- | ---: | ---: | ---: | ---: |
| By path | 75,018 | 27,837,492 | 1,486 ms | 11,244 KiB |
| By step, batches of 468 | 75,018 | 27,837,492 | 3,042 ms | 11,244 KiB |
| Restored and transient paths by step, in memory | 707 | 262,301 | 888 ms | 11,244 KiB |
| Modified paths by step, batches of 468 | 39,933 | 14,821,797 | 1,797 ms | 11,244 KiB |

These are single runs. The default path order follows the streamed input. The chronological sort also writes and merges private runs. For a smaller workload, run `python3 -B examples/transition_order_bench.py ./pathquill --rows 1500 --limit-mib 0`.

## Ranking frequent changes

`make -s bench-history-rank` generates 50,000 paths across five recorded steps, including identical raw names in different roots. All three 1.58 commands use `--stream-steps` under a 48 MiB address-space cap. A separate generator enumerates the expected score groups in order and verifies the output bytes.

| Selection | Rows | Wall time | Peak RSS |
| --- | ---: | ---: | ---: |
| Top seven to stdout | 7 | 1,856 ms | 11,356 KiB |
| External ranking, batches of 1,024 | 48,438 | 4,306 ms | 11,228 KiB |
| One label, filtered scan window | 7,503 | 3,064 ms | 11,228 KiB |

These individual runs exclude fixture generation and independent comparisons. The external ranking wrote 20,756,480 bytes and split a tie at the cutoff. The filtered window wrote 3,211,284 bytes. A smaller run is available via `python3 -B examples/history_rank_bench.py ./pathquill --rows 1500 --limit-mib 0`.

## Individual history transitions

`make -s bench-history-transitions` generates a six-step recording with 30,000 initial paths and three labels. Each query groups changes by path using `--stream-steps` and saves a verified private report. The native process has a 48 MiB address-space cap. The benchmark checks every event and both metadata values after timing.

| View | Rows | Saved bytes | Wall time | Peak child RSS |
| --- | ---: | ---: | ---: | ---: |
| All transitions | 150,018 | 55,669,992 | 2,709.70 ms | 11,308 KiB |
| Selected rollback window | 1,409 | 522,860 | 2,222.31 ms | 11,308 KiB |
| Hide all 30,004 permission-only changes | 0 | 0 | 1,279.94 ms | 11,308 KiB |

The two visible reports exited 1 under `--check`. The suppressed report exited 0. Compact output saves disk space. Prefix verification still reads the selected inputs.

## Filtering repeated changes

`make -s bench-history-filter` generates 240,014 edits across 60,004 paths. The query requests `--net restored --net transient --min-changes 4` with `--stream-steps` under a 48 MiB child address-space limit. It verifies every byte against an independently generated result.

| View | Wall time | Peak child RSS | Result |
| --- | ---: | ---: | --- |
| Details | 1,663.35 ms | 11,296 KiB | 402,983 saved bytes |
| Summary | 2,708.64 ms | 11,296 KiB | 570 saved bytes |
| By step | 1,941.86 ms | 11,296 KiB | 15 rows, status 1 |
| Shorter window by step | 1,827.24 ms | 11,296 KiB | 12 quiet rows, status 0 |

The filter matched 939 restored and three transient paths with 3,768 transitions. Starting one observation later left no path with four changes. Each time is from one run. All inputs still have to validate.

## Measuring a history window

`make -s bench-history-window` builds a recording with 50,000 base paths, six steps and a three-step window. It verifies every saved byte and each reported step under a 48 MiB child address-space limit. Corruption in the setup prefix must still fail validation.

| Report | Wall time | Peak child RSS | Verified file size |
| --- | ---: | ---: | ---: |
| All 50,004 changed paths | 1,981.54 ms | 11,384 KiB | 21,426,260 bytes |
| 783 paths restored in the window | 1,593.90 ms | 11,388 KiB | 335,518 bytes |
| Window summary | 2,146.02 ms | 11,388 KiB | 566 bytes |
| Window by step | 1,910.22 ms | 11,388 KiB | stdout |
| Empty window | 1,587.12 ms | 11,388 KiB | stdout |

The full path report was 63.9 times larger. Reading and verifying the complete selected prefix accounts for much of the work in every case. These are single runs with other local work in progress.

## History by step

`make -s bench-history-by-step` begins with 100,000 paths and applies five deltas, including a rollback and an unchanged step. Each command uses `--by-step --stream-steps --check` under a 48 MiB address-space cap. The benchmark checks all 15 full-report rows or all five quiet rows against a separate model. The quiet label still requires validation of the entire chain.

| 1.41 history input | Wall time | Peak RSS | Status |
| --- | ---: | ---: | ---: |
| Explicit deltas | 3,438.02 ms | 9,328 KiB | 1 |
| Recording | 3,419.27 ms | 9,328 KiB | 1 |
| Recording, idle label | 2,875.42 ms | 9,328 KiB | 0 |

These are individual runs. Time excludes fixture preparation. For a smaller run, use `python3 -B examples/history_by_step_bench.py ./pathquill --rows 1500 --limit-mib 0`.

## Large manifests

The 200,000-row test writes canonical NDJSON incrementally and checks seven query results. Each input contains one logical root and 200,000 one-byte regular files. The two manifests occupy 61,600,342 bytes. A 48 MiB child-only `RLIMIT_AS` cap allowed verification, detailed comparison, summary comparison, delta generation and three inventory queries to finish. In a 1.47 run, saving all 200,000 tied files in rank order took 1,674.53 ms with batches of 2,048. All 36,800,000 output bytes matched the input entries with the additional report schema field.

One 1.9 run of this fixture completed `inspect --summary` in 320.37 ms and `inspect --largest 10` in 353.12 ms. Both read and validated all 200,000 metadata rows. Summary stores counters per selected root. Ranking maintains a fixed-size heap and exercises the tie-breaker on every row after the tenth. The timer includes process launch and captured output.

| Command | Wall time in a capped run | Version 1.5 peak RSS | Version 1.6 peak RSS |
| --- | ---: | ---: | ---: |
| verify | 273 ms | 70,156 KiB | 15,104 KiB |
| diff | 682 ms | 135,836 KiB | 15,104 KiB |
| diff --summary | 585 ms | 135,884 KiB | 15,104 KiB |
| delta | 724 ms | 135,828 KiB | 15,104 KiB |

The peak resident set figures come from a separate uncapped comparison of the same workload, measured with Linux `wait4` in version order 1.5, 1.6, 1.6, 1.5. The table reports the higher peak for each version. The child high-water mark includes process launch overhead. All four output comparisons were byte-identical. The low-memory result applies to sparse changes. A detailed diff with many changes must buffer them until both checksums have been verified. Move inference checks full inventories in a second pass when a potential pairing needs confirmation.

For another size, run `python3 examples/large.py ./pathquill --rows 100000 --limit-mib 64`. Use `--limit-mib 0` with sanitizers that reserve a large virtual address space.

## Saving inventory and link queries

`make -s bench-saved-queries` generates 36 roots with 5,000 paths apiece and one empty root. It repeats the same source names in different labels. The expected destination is a file in some labels, a directory in others and absent in the rest. Of 108,000 selected links, 60,000 resolve, 36,000 are missing and 12,000 need a directory where the snapshot has a file. The queries examine the complete inventory and return 1 for the three link checks.

A 1.46 run used a 48 MiB address-space limit on each child. Timings include opening inputs and syncing saved outputs. Python verifies every byte outside the timed interval.

| Query | Elapsed | Peak RSS | Bytes |
| --- | ---: | ---: | ---: |
| Saved inventory | 624.16 ms | 9,336 KiB | 25,704,000 |
| Saved link detail | 1,394.53 ms | 9,336 KiB | 20,028,000 |
| Saved link summary | 907.77 ms | 9,336 KiB | 6,620 |
| Link summary on stdout | 1,168.63 ms | 9,336 KiB | 6,620 |

Saved plain listings keep no result vector. The link queries above release completed label indexes, so the largest selected root determines the index cost. A single large root can still require substantial memory. These single runs do not establish a speed advantage for either destination.

## Tracing shared link targets

`make -s bench-link-trace` exercises 30,000 public shortcuts across four active labels and an empty label. The same intermediate names appear in multiple labels. A release present in three is absent from the fourth. Routes include completed aliases visited again, cycles, a successful 40-hop chain and a failed attempt to expand once more.

| Saved query | Time | Peak RSS | Bytes | Exit |
| --- | ---: | ---: | ---: | ---: |
| Unresolved trace | 182.14 ms | 9,640 KiB | 17,931,750 | 1 |
| Unresolved summary | 145.62 ms | 9,640 KiB | 875 | 1 |
| Missing or cyclic summary | 115.23 ms | 9,640 KiB | 845 | 1 |
| Resolved summary | 99.45 ms | 9,640 KiB | 845 | 0 |

A 1.48 run applied a 48 MiB address-space cap to each child and used `--check`. The fixture verifies output bytes and private file permissions after timing. The resolver retains up to 40 references to expanded links for the current source and formats them only if that source passes the status filter. Filtering may save considerable output even though all selected sources still need resolution.

## Sparse move inference

`make -s bench-moves` generates 200,000 distinct eight-byte payload digests and two manifests totaling 62,000,344 bytes. Only the last name changes. The benchmark verifies an inferred move, a summary of one move with no byte delta and an addition when only the destination is selected.

For the memory comparison, run `python3 examples/move_bench.py ./pathquill --limit-mib 0`. Each version ran twice, in order 1.11, 1.12, 1.12, 1.11. The maximum of each run's three fresh child processes comes from Linux `getrusage(RUSAGE_CHILDREN)` and includes process startup overhead.

| Version | First run peak RSS | Second run peak RSS |
| --- | ---: | ---: |
| 1.11.0 | 157,924 KiB | 157,812 KiB |
| 1.12.0 | 12,544 KiB | 12,544 KiB |

The higher peak fell by roughly 92% on this sparse workload. Output digests matched across versions. A separate run of the 1.12 binary also passed the 48 MiB virtual-memory cap. The two measurements use different memory accounting. Address space includes mappings even when pages are not resident.

A second pass trades additional input reads for memory savings. When no selected addition and removal share a unique candidate signature, the first pass suffices. With many changed paths the number of staged rows still grows. These numbers describe a single rename with many unchanged names.

## Dense move inference

`make -s bench-external-moves` changes every name in a pair of 80,000-file inventories. One label reverses the old ordering and another rotates it. A third label stays empty. The fixture includes raw path bytes, quoted names and 26,667 permission changes. An independent expected stream verifies the order, original and destination metadata and all report bytes.

| 1.44 command | Wall time | Peak RSS | Saved bytes |
| --- | ---: | ---: | ---: |
| Batched move detail | 2,238.34 ms | 9,252 KiB | 32,600,241 |
| Batched move summary | 1,999.56 ms | 9,300 KiB | 657 |

These are single runs with 2,048-record batches and a 48 MiB address-space limit. Time includes both verified inventory reads, private external sorts and output publication. The fixture generator and expected-stream checks run outside the timer. Both commands return 1 with `--check`. Repeat both with `python3 -B examples/external_moves_bench.py ./pathquill --also-summary`. Add `--rows 1500 --chunk-entries 47 --limit-mib 0` for a small run.

## Chain verification, replay and compaction

`make -s bench-chain` verifies three transitions with 2, 3 and 3 operations, then replays them into a new private file. The final 200,002-entry snapshot matched all 30,800,479 independently generated bytes. One capped run took 1,755 ms for verification and 1,812 ms for replay. Each child peaked at 8,640 KiB of resident memory.

Since 1.17 the benchmark also compacts all three deltas under the same cap and checks the output against a direct delta from the independently sealed endpoints. Eight input operations totaling 1,906 bytes became three operations in 765 bytes. In one run `squash` took 2,116 ms with a peak RSS of 8,760 KiB. Direct `delta` took 803 ms and required the final snapshot as input. Compaction used only the base and deltas.

An uncapped comparison used `python3 examples/chain_bench.py ./pathquill --replay-only --limit-mib 0` in order 1.15, 1.16, 1.16, 1.15. Linux `wait4` provides per-process peak RSS, including launch overhead.

| Version | First peak RSS | Second peak RSS | First wall time | Second wall time |
| --- | ---: | ---: | ---: | ---: |
| 1.15.0 | 70,520 KiB | 70,532 KiB | 1,978 ms | 1,657 ms |
| 1.16.0 | 8,516 KiB | 8,516 KiB | 1,737 ms | 1,604 ms |

The private replay path retains the latest operation per unique edited path and the current delta. It checks each reconstructed state in order, rereading the open base. Long chains or many distinct edited paths can increase that cost. A periodic full snapshot limits how many deltas are needed.

## Checking a live root against the last step

`python3 -B examples/step_bench.py ./pathquill --rows 25000 --runs 6` used the chain generator with three deltas totaling 1,906 bytes. The live directory was empty so the expected report contained 25,002 removals and a decrease of 25,020 bytes. All 18 comparisons produced that exact report and exited 1. Every explicit replay matched the predicted inventory byte for byte.

| Method | Median wall time | Intermediate file written per round |
| --- | ---: | ---: |
| `check BASE --step ONE --step TWO --step THREE` | 256.71 ms | 0 bytes |
| `replay --output NEW` followed by `check NEW` | 449.17 ms | 3,850,478 bytes |
| `check` against an existing endpoint snapshot | 107.91 ms | 0 bytes |

Each time includes process startup. The two-command measurement sums both processes and excludes the separate reference comparison. The test rotates their order and excludes generating the inputs. The shared host also ran a separate instrumented test suite during this measurement.

A direct check keeps one complete baseline and the current delta in memory while validating each state. Its following live scan must also fit. The separate private replay keeps a sparse overlay, rereads the base and writes a complete intermediate file. An existing verified endpoint is cheaper to reuse when it is already available.

## Searching by file digest

`make -s bench-digest` creates a recording with a 50,000-entry baseline and no deltas. Each command supplies 192 mixed-case digest selectors to a single native process. The matching set covers 396 files. The absent set produces three quiet summaries and exits 0. The duplicate queries omit a subset of paths and sort in batches of 31. All five runs verify exact saved bytes under a 48 MiB process address-space cap.

| 1.60 query | Wall time | Peak RSS | Output bytes |
| --- | ---: | ---: | ---: |
| Matching summaries | 386 ms | 11,268 KiB | 456 |
| Largest 17 | 329 ms | 11,140 KiB | 3,138 |
| Absent summaries | 249 ms | 11,140 KiB | 442 |
| Duplicate rows | 735 ms | 11,140 KiB | 67,419 |
| Duplicate totals | 430 ms | 11,268 KiB | 133 |

Each command ran once. Search time includes reading and validating the saved inventory and writing the private report. It excludes fixture generation and the independent comparison. Use `python3 -B examples/digest_bench.py ./pathquill --rows 1500 --limit-mib 0` for a smaller run.

## Duplicate grouping

`make -s bench-duplicates` generates a 47,439,073-byte inventory of 300,000 regular-file paths, including a non-UTF-8 path. The fixture supplies independently computed expectations for five groups, eleven members, six extra paths and 786,436 extra logical bytes. Both commands passed under a 48 MiB child address-space limit. One run measured these wall times and peak resident sizes with Linux `wait4`. Fixture creation is outside the measured interval.

| Eligible paths | Detail | Detail peak RSS | Summary with check | Summary peak RSS |
| ---: | ---: | ---: | ---: | ---: |
| 200,000 | 903 ms | 19,228 KiB | 610 ms | 19,376 KiB |
| 300,000 | 3,902 ms | 19,324 KiB | 2,238 ms | 19,408 KiB |

For the smaller case, run `python3 examples/duplicates_bench.py ./pathquill --rows 200000`. Up to 262,144 eligible signatures fit in one block. The summary then needs one pass, and details need one extra pass when there are matches. With more paths, each block requires a collection pass and a recount across all eligible paths. Detail output adds one validated pass per block containing matches. This favors bounded memory and predictable ordering at the cost of more reads on large inputs. Detailed mode also retains its matching rows, which can dominate memory when most files are duplicates.

## Saving dense duplicate reports

The fixture for `make -s bench-external-duplicates` has 36,002 repeated signatures. One group has 60,000 members interleaved with other groups. Only one of 180,000 selected file paths is a singleton. The expected output is checked incrementally. Each child runs with a 48 MiB address-space cap and publishes a private file without console output.

| 1.45 saved output | Wall time | Peak RSS | Verified bytes |
| --- | ---: | ---: | ---: |
| Detail, ordinary | 1,227.78 ms | 19,568 KiB | 31,109,832 |
| Detail, 2,048 per batch | 2,159.36 ms | 9,520 KiB | 31,109,832 |
| Summary, ordinary | 517.18 ms | 19,592 KiB | 151 |
| Summary, 2,048 per batch | 1,919.93 ms | 9,520 KiB | 151 |

Each timing is a single run including startup and publication. This inventory fits in one ordinary grouping block. The external algorithm spends extra time sorting and merging temporary runs. It bounds both the signature batch and the number of matching positions kept in memory. Rerun all four with `python3 -B examples/external_duplicates_bench.py ./pathquill --also-summary --also-ordinary`. Add `--rows 1500 --chunk-entries 47 --limit-mib 0` for a small test.

## Saving dense changes

`make -s bench-dense` generates 61,800,980 input bytes across two sorted inventories. Every one of 200,000 regular files has changed content. Some grow or change permissions. The fixture includes raw and escaped names and an empty root. The program verifies each record against an independent generator, plus the delta header and checksum, private permissions, stdout and exit status. Fixture creation and independent verification are outside the measured times.

| Command | Version | Virtual memory cap | Peak RSS | Wall time | Result |
| --- | --- | ---: | ---: | ---: | --- |
| `delta --output` | 1.26.0 | None | 78,308 KiB | 1,626.10 ms | 33,100,579 bytes |
| `delta --output` | 1.26.0 | 48 MiB | 38,296 KiB | 867.42 ms | Allocation failure with status 2 |
| `delta --output` | 1.27.0 | 48 MiB | 8,608 KiB | 2,936.46 ms | 33,100,579 bytes |
| `diff --output --check` | 1.27.0 | 48 MiB | 8,596 KiB | 1,599.29 ms | 67,900,304 bytes and status 1 |

These are individual measurements. The new writer traded extra input reads for a smaller peak. The first pass counts operations. If more than 1 MiB of encoded operations would be buffered, a second pass computes the checksum and a third emits the private delta. Each pass checks both digests. Ordinary file reports stream directly to private staging. Detailed stdout and move pairing can still require memory proportional to the selected changes.

For a previous binary, use `python3 examples/dense_bench.py ./old-pathquill --mode delta --limit-mib 0`. Removing the cap permits comparison with the older buffered writer. Cap values limit the native subprocess, and Linux `wait4` reports its peak resident memory.

## Directory sizes

`make -s bench-footprint` creates a synthetic recording with all seven entry kinds and sparse parent directories. It checks every byte of each saved report against an independent model. Each child ran with a 48 MiB address-space limit. The 1.65 measurements include process startup, reading, grouping, ranking and publication. Fixture creation and result validation run outside the timer.

| Query | Wall time | Peak RSS | Saved bytes |
| --- | ---: | ---: | ---: |
| 59,990 groups, batches of 1,024 | 1,150.94 ms | 11,452 KiB | 11,248,043 |
| Largest 47,992 groups, batched | 1,288.87 ms | 11,324 KiB | 9,004,420 |
| Largest 17 groups, heap | 447.88 ms | 11,324 KiB | 3,132 |
| Root groups at depth 0 | 302.76 ms | 11,324 KiB | 397 |

The larger ranking ends inside a zero-byte tie. A separate depth-512 check tests shallow and deep parents in the same group traversal. For a small run, use `python3 -B examples/footprint_bench.py ./pathquill --rows 1500 --limit-mib 0`.

## Directory growth

`make -s bench-growth` generated two inventories totaling 61,400,403 bytes, each with 200,000 file entries across two labels. Every directory changed. The fixture includes newly added and removed directories, multiple files in a directory and four equal magnitudes at ranks 9 through 12. The parent directories are absent from both captures.

On the reference run, `growth before after --largest 10` returned all ten expected records byte for byte in 1,110.62 ms, with a peak resident size of 8,544 KiB under a 48 MiB address-space cap. The timer excludes generating the fixture and includes process startup, both checksum validations and writing results. Linux `wait4` supplied peak RSS.

The sorted merge visits each file once per side. Direct files can sort on either side of nested directories. Keeping ancestor totals open until the merge leaves their subtrees avoids prematurely closing a group. Without batching, the ranking heap holds up to the requested number of completed groups. An unranked report stages every nonzero group passing the selection until validation completes.

## Sorting many directory groups

`make -s bench-external-growth` generates 180,000 changed groups. Parent and child groups close in a different order from their path order. The same path can grow under one label and shrink under another. The 113,217th largest absolute change shares its magnitude of 12 bytes with other groups on both sides of the cutoff. The fixture checks every output byte, the private mode, stdout silence and the expected status 1 from `--check`.

| 1.47 result with 2,048 groups per batch | Saved bytes | Time | Peak RSS |
| --- | ---: | ---: | ---: |
| Full directory order | 30,155,860 | 2,303.46 ms | 9,516 KiB |
| Largest 113,217 | 19,005,731 | 2,434.74 ms | 9,520 KiB |

Both processes ran under a 48 MiB address-space cap. These times include temporary file I/O and publication. Each sorted run has a count and checksum. A pairwise merge verifies both inputs as it goes. The last pass checks the entire result, including any unreported tail. With a small rank limit, the default heap avoids temporary storage.

## Parallel hashing

The descriptor test in `tests/jobs.py` runs ordinary builds with room for `2 × jobs + 24` descriptors, including 88 at 32 workers. When the build flags include `-fsanitize=`, `make test` reserves two more descriptors per worker for concurrent runtime checks. A separate, synchronized test exercises 32 workers and 1,024 independent results and exceptions in both builds.

This distinction matters on the GCC 14.2 Linux test host. Under descriptor pressure, UndefinedBehaviorSanitizer reported an invalid virtual call even on a standalone, live derived object. Independent thread-local C++ tasks also reproduced the warning at the same library call. The extra allowance is restricted to the instrumented test process. Production limits, ordinary test caps and all sanitizer checks stay in place.

On a generated 64 MiB tree of 32 equally sized files, all 15 measured processes and the single-worker warm-up produced byte-identical snapshots. The benchmark rotates the worker count between runs. Wall time includes process startup, scanning, hashing, serialization and stdout capture. Scan time comes from the built-in metrics.

| Workers | Median wall time | Median scan time |
| ---: | ---: | ---: |
| 1 | 59.72 ms | 55.32 ms |
| 2 | 37.73 ms | 31.71 ms |
| 4 | 26.00 ms | 19.91 ms |

The measured wall-time ratio for one versus four workers was 2.30 on this workload. A different storage device, smaller files or a busier machine can change that result. Content reads are parallel across files, never split inside a file.
