# Pathquill command guide

[Build and try it](../README.md) · [NDJSON reference](format.md) · [Measured workloads](performance.md)

Run the shell examples in order from the extracted project directory. They use new temporary directories and reuse the variables `work` and `pair` in the same shell. `make -s walkthrough` checks the CLI examples in a fresh workspace. The `make -s demo-…` commands are independent examples that create their own data.

| Start here | Continue with |
| --- | --- |
| [Record and compare](#record-and-compare) | [Live pairs](#compare-two-trees-directly), [scan limits](#bound-a-live-scan), [batching](#capture-a-large-tree-in-batches) and [parallel hashing](#parallel-file-hashing) |
| [Inspect a saved tree](#inspect-an-inventory-offline) | [Growth](#find-where-a-build-grew), [duplicates](#find-repeated-payloads-across-roots), [symlinks](#audit-symbolic-links-without-opening-targets) and [private reports](#save-an-offline-review) |
| [Focus a comparison](#focus-a-comparison) | [Move detection](#recognize-moves-and-summarize-impact), [event selection](#report-selected-events) and [checkpoints](#save-the-observation-behind-a-live-report) |
| [Keep a compact history](#keep-a-compact-local-history) | [Reverted edits](#find-reverted-edits-and-temporary-paths), [dense histories](#save-large-history-reports) and [live checks](#check-the-end-of-a-delta-chain-against-live-files) |
| [Watch for settled changes](#watch-for-settled-changes) | [Resume](#resume-after-downtime), [record](#record-a-watch-for-later-replay), [seal](#detect-a-missing-final-step) and [recover](#recover-a-state-before-a-rollback) |
| [Filter rules](#filter-rules) | [Profiles](#reuse-filter-profiles), [preview decisions](#preview-a-capture-policy) and [operating limits](#boundaries-and-trade-offs) |

## Choose a command

Use `./pathquill help COMMAND` or `./pathquill COMMAND --help` for examples, valid flags and exit codes. For all generated examples, run `make -s demos`. For the [timing and memory workloads](performance.md), run `make -s benchmarks`.

| Task | Command |
| --- | --- |
| Preview capture decisions | `explain [FILTERS] PATH...` |
| Capture explicit local directories | `snapshot --root NAME=DIR --output NEW` |
| Combine, split or rename saved roots | `compose SNAPSHOT... [--label NAME] [--rename OLD=NEW]` |
| Compare two local trees directly | `compare --left NAME=DIR --right NAME=DIR` |
| Compare saved states | `diff BEFORE AFTER [--output NEW]` |
| Rank directories by net byte change | `growth BEFORE AFTER [--depth N] [--largest N]` |
| Compare a saved state with a live tree | `check BASE --root NAME=DIR` |
| Observe settled edits or compact per-root counts | `watch --root NAME=DIR [--summary]` |
| Keep intermediate settled states | `watch --root NAME=DIR --record-steps DIR` |
| Read a recorded session | `verify --recording DIR` or `history --recording DIR --summary` |
| Check a copy for lost or altered steps | `seal --recording DIR --output NEW` then `verify --recording COPY --expect-seal NEW` |
| Query files or links at an earlier scan | `inspect --recording DIR --through-scan N` or `links --recording DIR --through-scan N` |
| Recover the state at an earlier scan | `replay --recording DIR --through-scan N --output NEW` |
| Resume a saved session | `watch --recording DIR --root NAME=DIR` or `check --recording DIR --root NAME=DIR` |
| Catch up and stop when all edits settle | `watch --from BASE --root NAME=DIR --wait-settled --checkpoint NEW` |
| Explain a quiet watch | `watch --root NAME=DIR --debounce-stats` |
| Refuse large watch batches | `watch --root NAME=DIR --limit-pending N --limit-settled N` |
| See activity at each saved scan | `history --recording DIR --by-step` |
| Explain a recorded size increase | `growth --recording DIR` and `duplicates --recording DIR --through-scan N` |
| Compare two states in a session | `diff --recording DIR --after-scan A --through-scan B` |
| Audit part of a recorded session | `history --recording DIR --after-scan A --through-scan B` |
| Read all changes in observation order | `history --recording DIR --transitions --order step` |
| Read every edit to one path | `history FIRST MIDDLE LAST --transitions --only config.txt` |
| Find frequent edits that were later reversed | `history FIRST MIDDLE LAST --net restored --min-changes 2` |
| Find reverted edits or temporary files | `history FIRST MIDDLE LAST` or `history BASE --step DELTA` |
| Count files, rank large entries or export globs | `inspect SNAPSHOT` |
| Rank directory sizes | `inspect SNAPSHOT --summary --depth 1 --largest 10` |
| Find a specific payload | `inspect SNAPSHOT --sha256 HEX --check` |
| Group matching file contents | `duplicates SNAPSHOT [--summary] [--check] [--output NEW]` |
| Audit recorded symbolic links | `links SNAPSHOT [--status NAME] [--trace] [--check]` |
| Check a snapshot or chain offline | `verify SNAPSHOT [DELTA...]` |
| Save metadata changes | `delta BASE TARGET --output NEW` |
| Reconstruct an inventory | `replay BASE DELTA... --output NEW` |
| Compact a chain into one delta | `squash BASE DELTA... --output NEW` |

## Record and compare

These commands use a new temporary directory and leave the example snapshots there for inspection. Save snapshots and logs **outside** the input trees. A shell opens and truncates a redirection target before launching the program.

```sh
work=$(mktemp -d)
mkdir "$work/build" "$work/assets"
printf 'debug\n' > "$work/build/config.txt"
printf 'ignore\n' > "$work/assets/output.tmp"

./pathquill snapshot --root "app=$work/build" --root "art=$work/assets" \
  --exclude '**/*.tmp' --output "$work/before.ndjson"
./pathquill verify "$work/before.ndjson"

printf 'final\n' > "$work/build/config.txt"
./pathquill snapshot --root "art=$work/assets" --root "app=$work/build" \
  --exclude '**/*.tmp' --output "$work/after.ndjson"
./pathquill diff "$work/before.ndjson" "$work/after.ndjson"
./pathquill check "$work/after.ndjson" --root "app=$work/build" --root "art=$work/assets"
```

Each root needs a unique 1–64 character ASCII label containing letters, digits, `.`, `-` or `_`. The labels `.` and `..` are reserved. The part after the first equals sign is the directory. Only logical labels and relative paths enter the snapshot. A link's target string may itself contain an absolute path, so handle snapshots as private data.

- `snapshot` records all selected paths. Roots themselves are omitted. Without `--output` it writes NDJSON to stdout.
- `verify FILE` validates schema, ordering, tree structure, filters, entry count and checksum offline.
- `diff [--check] BEFORE AFTER` checks both saved inputs before emitting changes. They must have the same root labels and filter strings after sorting and deduplication.
- `check FILE --root NAME=DIR ...` rescans the provided roots with the saved filters. Bind all the saved labels, in any order, to the original directories or relocated copies. No directory path from a snapshot is opened.
- `watch` begins with a silent baseline unless `--from` or `--recording` supplies a previous state. It prints `pathquill: ready` on stderr at startup. With `--stats` or `--debounce-stats`, the first metrics row replaces that message.

Exit status is **0** on success. Live `check`, `watch --check`, `compare --check`, `diff --check` and `history --check` return **1** when they report changes. `links --check` returns **1** if any selected link cannot be resolved from the snapshot. `inspect --check` returns **1** for any matching entry. `duplicates --check` returns **1** for at least one matching group. `growth --check` returns **1** for at least one matching size change. `explain --check` returns **1** if any candidate would be omitted. Invalid arguments, mismatched policies, corrupt input and I/O failures return **2**. Diagnostics go to stderr unless it aliases a protected input or the stream has failed. Check the status before consuming redirected output. A failed write can leave an incomplete stream.

### Compare two trees directly

Use `compare` to check a staged build against its release copy. Bind the same labels on each side, in any order. The left side is the earlier state. The right side is the later state.

```sh
pair=$(mktemp -d)
mkdir "$pair/staged" "$pair/release"
printf 'setup\n' > "$pair/staged/install.txt"
printf 'setup\n' > "$pair/release/setup.txt"
./pathquill compare --left "docs=$pair/staged" --right "docs=$pair/release" \
  --include '**/*.txt' --moves --summary --output "$pair/result.ndjson"
cat "$pair/result.ndjson"
make -s demo-compare
```

The summary has one move and zero net bytes. Both directory sets are pinned before reading files. Pathquill scans left, then right, so use quiet trees if you need a consistent comparison. The two observations happen at different times. By default both inventories stay in memory. Use `--output NEW` to save only the report in a private file outside **both** sets of roots, including excluded folders.

- `--include`, `--exclude` or `--filters-from` determine what gets captured on both sides. Excluded copies have no effect on move inference.
- `--only`, `--omit`, `--label`, `--event`, `--kind` and `--ignore-mode` select the report. A captured copy hidden by `--omit` still counts when establishing uniqueness.
- `--stats` writes two records to stderr after both walks succeed. Scan 1 is left and scan 2 is right. The entry and byte limits apply independently to each side.

For a large pair of trees, use `--chunk-entries N` with `--output NEW`. This example reuses the temporary directories above.

```sh
./pathquill compare --left "docs=$pair/staged" --right "docs=$pair/release" \
  --include '**/*.txt' --moves --summary --chunk-entries 2048 \
  --output "$pair/batched.ndjson"
cmp "$pair/result.ndjson" "$pair/batched.ndjson"
make -s demo-compare-chunks
```

Each capture sorts batches of 1 to 1,000,000 entries. The destination filesystem needs `O_TMPFILE` support and free space for two inventories, intermediate merges and the final report. Both temporary inventories are anonymous and released on close. Ordinary changes stream into the private report as the inventories are validated. `--moves` also uses sorted batches and needs disk space for a file signature list and a move index. Pairing still checks all captured names, even across batch boundaries. Run `make -s bench-compare-chunks` for an [80,000-path test](performance.md#comparing-in-batches).

### Bound a live scan

Use per-scan limits when an unexpected build output would make the capture too large. These options apply to `snapshot`, `compare`, `check` and `watch`. An exact match to a limit succeeds. Exceeding one stops the command with status 2.

```sh
./pathquill snapshot --root "app=$work/build" --root "art=$work/assets" \
  --exclude '**/*.tmp' --limit-entries 10000 --limit-bytes 104857600 \
  --limit-file-bytes 16777216 --output "$work/bounded.ndjson"
make -s demo-budget
```

| Option | What counts |
| --- | --- |
| `--limit-entries N` | Captured names of every kind, including directories and links |
| `--limit-bytes N` | Sum of the logical lengths of captured regular files across all roots |
| `--limit-file-bytes N` | Length of each captured regular file |

Each option accepts an unsigned decimal integer from 0 to 18,446,744,073,709,551,615. Each hard-link path counts separately. Cached files count in full. Unselected names, omitted parent directory rows and the roots themselves do not count. A symlink consumes one entry and zero file bytes. The limits reset for each attempt and each watch poll. They apply to the whole live capture, even when reporting a single root.

These are inventory limits. They leave the saved filter policy unchanged and do not bound traversal time, resident memory, bytes in an existing snapshot, or physical I/O across failed attempts. A failed scan emits no changes or metrics for that observation. It publishes no new snapshot, checkpoint or delta. Earlier watch events may already be visible.

The demo starts with two hard-link names for a 1 KiB file and one symlink. Adding a single byte under another root pushes the logical total over 2,048. A scoped check refuses the new checkpoint. Raising the limit to 2,049 preserves all four entries in the next observation.

### Capture a large tree in batches

Use `snapshot --chunk-entries N --output NEW` when keeping every selected entry in memory would be expensive. A batch holds 1 to 1,000,000 entries. Ordinary snapshots remain the default. On the same quiet tree both methods write identical NDJSON, including the ordering and checksum.

```sh
./pathquill snapshot --root "app=$work/build" --root "art=$work/assets" \
  --exclude '**/*.tmp' --chunk-entries 2048 --jobs 2 --output "$work/batched.ndjson"
./pathquill diff --check "$work/after.ndjson" "$work/batched.ndjson"
make -s demo-chunks
```

Pathquill finishes outstanding hashes before writing each sorted batch. It merges batches in unnamed temporary files on the destination filesystem, which must support Linux `O_TMPFILE`. Keep roughly twice the final snapshot size free, plus filesystem overhead. Smaller batches need more merging and can limit worker parallelism. The entry limit bounds one batch. Memory also depends on name lengths, directory depth, filters and workers.

The scanner applies scan limits across all batches. An unstable read discards the entire attempt. Each merge verifies its inputs and the final writer checks ordering, hierarchy and integrity before publication. A failed write or corrupted batch leaves no new baseline.

The demo packs 99 regular files and one symbolic link from two roots into batches of 17. Three paths contain raw bytes outside UTF-8. It checks all 15,422 output bytes and compares the baseline with the live trees. Run `make -s bench-chunks` for a 150,000-path [memory comparison](performance.md#large-live-captures).

### Parallel file hashing

`snapshot`, `compare`, `check` and `watch` support `--jobs N` with 1 to 32 workers. One is the default. The caller opens every file through the same descriptor and symlink checks as in a serial scan. Workers receive open descriptors, each with its own read buffer. Only the scanning thread commits results, counts and cache updates. It limits uncollected file reads to twice the worker count and waits for them before validating each directory.

```sh
./pathquill check "$work/after.ndjson" --root "app=$work/build" \
  --root "art=$work/assets" --jobs 4 --stats
```

Use `make -s bench-jobs` to compare one, two and four workers over a 64 MiB example. Extra workers help most when multiple files have enough content to hash concurrently. Small files, little CPU capacity or storage that favors sequential reads can make the serial default faster.

## Combine or split saved roots

Use `compose` to assemble separate captures into one offline baseline, extract just the roots needed for a check, or rename labels after a build is relocated. It reads saved metadata only. It keeps the exact capture filters, every selected relative path and the original symlink target strings. The result can be verified, checked against live directories or used in a delta chain.

```sh
./pathquill compose "$work/after.ndjson" --label app --rename app=service \
  --output "$work/service.ndjson"
./pathquill compose "$work/after.ndjson" --label art --output "$work/art.ndjson"
./pathquill compose "$work/art.ndjson" "$work/service.ndjson" --rename service=app \
  --output "$work/joined.ndjson"
./pathquill diff --check "$work/after.ndjson" "$work/joined.ndjson"
make -s demo-compose
```

- Supply one or more snapshots. Every input must have the same sorted include and exclude strings. All entries and checksums are validated, including hidden roots.
- By default all original labels are selected. Repeat `--label NAME` to choose a subset. Each chosen label must appear in exactly one input. Empty roots stay in the header. Different roots may have identical relative filenames.
- `--rename OLD=NEW` uses the original selected label. Renames happen simultaneously, so `--rename left=right --rename right=left` swaps labels. Each original may be renamed once. Final names must be unique. To combine two snapshots with the same original label, first rename that root in one input in a separate command.
- Stdout holds the selected rows in memory until all inputs pass. `--output NEW` uses one anonymous file on the destination filesystem. Allow roughly twice the size of the result, plus filesystem overhead. Inputs are opened one at a time. The output is sorted by final label and raw relative path.

A composed snapshot combines observations made at potentially different times. Any selected symlink still contains its recorded target. Removing a label does not redact text that appears inside a retained link target.

The demo combines a frontend and backend, leaves out test logs and checks the result against their relocated directories. The baseline matches a direct four-file capture byte for byte. Editing one configuration file then yields a single change under the new label `api`. Run `make -s bench-compose` for a [large composition](performance.md#combining-saved-roots).

## Inspect an inventory offline

Look up saved entries even when the original tree is unavailable. The commands below use the inventory from the recording example.

```sh
./pathquill inspect "$work/after.ndjson" --summary
./pathquill inspect "$work/after.ndjson" --label app --only '**/*.txt' --largest 5
./pathquill inspect "$work/after.ndjson" --kind file --min-bytes 1 --max-bytes 1024
```

`--label` restricts roots. `--only` includes matching paths. `--omit` removes a matching path and all its descendants, even when the capture filters left its directory row out. `--kind` selects `file`, `dir`, `symlink`, `fifo`, `socket`, `block` or `char`. Repeat these filters to combine values within the same option. All four conditions must hold. An unknown root label or kind is an error.

The byte bounds are inclusive. Each bound selects regular files and rejects conflicting kinds. File ranking does the same. `--largest` accepts 1 to 1,000,000 and ranks all selected roots together by descending size, then ascending label and raw path bytes. It retains at most N rows. `--summary` counts each kind and sums regular-file bytes per selected root, including empty roots. For a ranked summary, add [a grouping depth](#find-the-largest-folders). An unranked listing preserves manifest order. On stdout it holds all matching rows until verification completes. With `--output NEW` those matches go straight into private staging.

Run `make -s demo-inspect` to query a temporary build after its input tree is gone. Excluding a debug directory leaves four files totaling 70,144 bytes. Two tied 32 KiB files appear in path order.

### Find the largest folders

Use `inspect --summary --depth 1 --largest 10` to find the largest top-level folders in a saved tree. The dot group holds entries directly under the root. Empty roots produce no groups. This example has one file directly under `app` and an empty `art` inventory.

```sh
./pathquill inspect "$work/after.ndjson" --summary --depth 1 --largest 10
./pathquill inspect "$work/after.ndjson" --summary --depth 1 \
  --chunk-entries 256 --output "$work/folders.ndjson"
cat "$work/folders.ndjson"
make -s demo-footprint
```

The demo shows why size and growth answer different questions. The largest folder, `assets`, holds 64 KiB and stays unchanged. Only `symbols` grew, adding 24 KiB. Its final size is 28 KiB.

| Selected entry | Depth 0 | Depth 1 | Depth 2 |
| --- | --- | --- | --- |
| `assets` directory | `.` | `.` | `.` |
| `assets/readme` | `.` | `assets` | `assets` |
| `assets/icons/home.svg` | `.` | `assets` | `assets/icons` |

Each selected entry contributes exactly once to its parent group. For a path with fewer parent components than requested, Pathquill uses all available parents. This works even in a sparse inventory where a parent has no directory record. Depth ranges from 0 to 512.

By default groups appear in label and path order. With `--largest N` they appear by descending logical regular-file bytes, with ties in label and path order. The ranking spans all selected labels and includes zero-byte groups. Filters apply to individual entries before grouping. Each hard-link name contributes its full file length. Links and special entries contribute counts only.

For many groups, use `--chunk-entries N --output NEW` to sort in batches. See [the full and ranked benchmark](performance.md#directory-sizes).

### Find files by content digest

Use `inspect --sha256 HEX` to find every saved path with a known file digest. This can locate obsolete assets even when a build renames them. The digest below identifies the six-byte file containing `debug` followed by a newline in the first example.

```sh
./pathquill inspect "$work/before.ndjson" \
  --sha256 99c39ef24f13344f477d1d797cb4e70c55b27770d5880f8c1f9d93684bcf2f80
./pathquill inspect "$work/after.ndjson" --check --summary \
  --sha256 99c39ef24f13344f477d1d797cb4e70c55b27770d5880f8c1f9d93684bcf2f80
./pathquill duplicates "$work/before.ndjson" --check --summary \
  --sha256 99c39ef24f13344f477d1d797cb4e70c55b27770d5880f8c1f9d93684bcf2f80
make -s demo-digest
```

The first command lists `app/config.txt`. The second shows zero matching entries in both roots after the rewrite. The last command reports a single eligible file and zero duplicate groups. Both checks exit 0.

- Copy the file’s `sha256` field from an entry row. The header digest covers the inventory. Use exactly 64 hexadecimal characters. Uppercase and lowercase both work on the command line.
- Repeat `--sha256` to include any listed digest. It selects regular files only. A size bound, path filter or label further narrows the result. A recorded query can use `--through-scan` to search an older inventory.
- Use `inspect --check` for the presence of any selected entry, including one copy. Use `duplicates --check` for two or more selected paths with the same size and digest. To include empty files in the latter query, add `--min-bytes 0`.

The demo finds two obsolete logos at three paths. Only one logo appears twice. A new capture after replacement has zero matching entries in each build. Saved inventories describe what was captured. Recheck a live tree or take a new snapshot when the current contents matter. See [digest search timings](performance.md#searching-by-file-digest).

## Find where a build grew

`growth` compares two verified snapshots without opening the original directories. It reports the net change in regular-file bytes per directory. The two snapshots need identical root labels and capture filters.

```sh
make -s demo-growth
./pathquill growth "$work/before.ndjson" "$work/after.ndjson" --largest 10
./pathquill growth "$work/before.ndjson" "$work/after.ndjson" \
  --depth 2 --direction increase --min-bytes 4096 --check
```

In the demo, a new font adds 5,120 bytes to `data` and a smaller executable saves 4,096 bytes in `bin`. Use `--depth 2` to locate `data/fonts` and `--depth 0` to see the net increase of 1,024 bytes. The earlier two-root shell example rewrites six bytes with six bytes, so its growth reports are empty.

| Depth | Files counted at `.` | Files counted at `data` | Files counted at `data/fonts` |
| --- | --- | --- | --- |
| 0 | Every file in the root | None | None |
| 1 (default) | Root-level files | Everything under `data/` | None |
| 2 | Root-level files | Direct children only | Everything under `data/fonts/` |

Each regular-file name counts once. A move between directories shifts bytes between groups. Hard-link names count separately. Totals describe logical file sizes and can differ from disk space used. Unchanged files contribute to the totals. Groups with zero net change disappear. Use `diff` to detect a rewrite with no size change.

Select files with `--label`, `--only`, `--omit` or `--filters-from` before grouping. Apply `--direction increase` or `--direction decrease` and an inclusive `--min-bytes` threshold to the resulting changes. `--largest N` ranks the remaining groups by absolute change, breaking ties by label and raw path. Without it, results use label and path order. The default ranking heap retains at most N completed groups. Run `make -s bench-growth` to exercise this on 200,000 directories.

### Sort many directories or large rankings in batches

For a full report with many directory groups, add `--chunk-entries N --output NEW` to `growth` or `inspect --summary --depth N`. It also works with `--largest` on both `growth` and `inspect`. For a small top ten, the default heap needs little memory. For a plain inventory without ranking, `inspect --output NEW` already streams the rows.

```sh
./pathquill growth "$work/before.ndjson" "$work/after.ndjson" --depth 2 \
  --chunk-entries 2048 --output "$work/by-directory.ndjson"
./pathquill inspect "$work/after.ndjson" --largest 100000 \
  --chunk-entries 2048 --output "$work/by-size.ndjson"
```

Each batch holds 1 to 1,000,000 completed directory groups or selected files. A ranking considers every candidate before applying the cutoff. Private temporary files on the output filesystem hold the rows and their sort keys. Allow room for two copies of those records plus the finished report. The writer validates the complete final run even when only the first few rows will be saved.

`make -s demo-external-growth` shows how two builds can have the same byte total while `assets` grows by 8 KiB and `bin` shrinks by 8 KiB. The third position is a tie. Path order chooses `docs` ahead of `locales`. For a [larger ranking](performance.md#sorting-many-directory-groups), run `make -s bench-external-growth`.

## Find repeated payloads across roots

`duplicates` groups regular-file paths from one verified snapshot by their exact size and SHA-256 digest. It compares all selected roots together and ignores mode. A group requires at least two eligible paths after selection.

```sh
make -s demo-duplicates
./pathquill duplicates "$work/after.ndjson" --summary
./pathquill duplicates "$work/after.ndjson" --only '**/*.txt' --min-bytes 1024 --check
```

The demo stores an 8 KiB catalog under three paths across two roots. One pair shares a hard link. The report lists all three paths with `copies` equal to 3. Restricting the report to the source root leaves a single catalog path and no duplicates.

Use `--label`, `--only`, `--omit` or `--filters-from` to select paths. The minimum defaults to one byte. Use `--min-bytes 0` to include empty files. `--max-bytes` sets an optional upper bound. Both bounds are inclusive.

`--summary` reports one total across the selection. For three 8 KiB paths, two paths and 16 KiB are extra relative to one copy. These are **logical bytes counted by name**. A snapshot cannot distinguish hard links, shared extents or compressed storage. The result carries no recommendation to delete any particular copy.

The default grouping index uses at most 262,144 eligible signatures per block. Larger inventories require additional validated passes over the open snapshot. Console detail reporting retains matches until the final checksum succeeds. Use `--output NEW` for private staging or `--summary` for totals. Run `make -s bench-duplicates` for a two-root, 300,000-entry workload.

### Save a large duplicate report

`--output NEW` writes the same rows to a private mode `0600` file. Add `--chunk-entries N` for external sorting with 1 to 1,000,000 selected files per batch. This mode needs an output filesystem supporting `O_TMPFILE`. It works even if one group spans every batch.

```sh
./pathquill duplicates "$work/after.ndjson" --chunk-entries 2048 \
  --output "$work/copies.ndjson"
make -s demo-external-duplicates
```

Pathquill sorts signatures and counts each group. For a detailed report it sorts matching positions back into the original order, then reads the same open snapshot again to obtain the paths. Temporary space includes sorted signatures, counts, matching positions, merges and output. The summary needs only the signature sort.

The demo checks two bundles with three copies of a license and two matching logos. The five matching names account for 91 extra logical bytes. On the [180,000-file benchmark](performance.md#saving-dense-duplicate-reports) the default saved report ran faster and the batched one used about half the peak resident memory.

## Audit symbolic links without opening targets

Use `links` to check whether shortcuts inside an archived tree can be resolved from its saved entries. A typical release might have a `current` link pointing at a second link under `releases`. Resolve that chain even after the original directory has gone.

```sh
make -s demo-links
./pathquill links "$work/after.ndjson" --summary
./pathquill links "$work/after.ndjson" --label app --only 'current' --check
```

The demo resolves `current` through two links to `releases/v2.txt`. It also distinguishes a missing release from a draft deliberately omitted at capture. The earlier two-root example contains no links, so it gives two zero-count summaries and an empty detail stream.

`--label`, `--only`, `--omit` and `--filters-from` choose source links. A target outside that report selection can still resolve. Every lookup stays within one saved root. The command reads the manifest and any explicit filter file. It never opens a recorded target. A saved report or summary indexes one selected label at a time. Detailed stdout holds all selected roots until the checksum passes.

| Status | What the saved tree establishes |
| --- | --- |
| `resolved` | A captured entry, implied directory or the logical root was reached |
| `missing` | The capture policy would have recorded the first absent name in a known directory |
| `unrecorded` | Filters or format limits prevent a conclusion about an absent name |
| `absolute` | The target starts with `/` |
| `escape` | A `..` step would move above the root |
| `not_directory` | Traversal requires a directory at a file or other non-directory, including a trailing slash |
| `cycle` | Expansion reached a link still being resolved |
| `depth_limit` | Another expansion would exceed 40 links |

Use `--summary` for counts per selected root, or `--check` to return 1 for any reported unresolved outcome. An unresolved outcome can indicate incomplete evidence. A resolved path says nothing about current availability or access permissions.

### Trace an unresolved link

`--status` keeps results with the requested outcome. Repeat it to accept any of several outcomes. `--status unresolved` covers the seven outcomes other than `resolved`. The filter applies after expanding targets, before counting, tracing and deciding the exit status. A filtered summary still includes a row with zero counts for each quiet label.

```sh
./pathquill links "$work/after.ndjson" --status missing --status cycle --summary --check
./pathquill links "$work/after.ndjson" --status unresolved --trace \
  --output "$work/link-steps.ndjson"
make -s demo-link-trace
```

`--trace` emits one `pathquill.link-step.v1` row per expansion before the usual result for that source. Choose either trace detail or a summary. The earlier two-root sample has no links, so its trace file is empty. The demo shows a real chain in a generated release tree.

| Hop | Link expanded | Target text |
| ---: | --- | --- |
| 1 | `public/current` | `../aliases/stable` |
| 2 | `aliases/stable` | `candidate` |
| 3 | `aliases/candidate` | `stable` |

The next link is already being expanded, so the result is `cycle` after three hops. Rebuilding the candidate with target `../releases/v2.txt` resolves the same public shortcut. A follow-up summary finds zero unresolved links. Traces expose target strings outside the source selection. Keep them private. Run `make -s bench-link-trace` to [measure a larger graph](performance.md#tracing-shared-link-targets).

## Save a baseline safely

`snapshot --output FILE` creates one new file with mode `0600`. It writes nothing to stdout. The parent directory must already exist, be writable and readable, and lie outside every input root, including excluded subtrees. Symlink components and existing destinations are refused. Separate writers racing for a name cannot overwrite each other.

Pathquill writes to a private staging file in that directory, syncs the data, then publishes with `renameat2(RENAME_NOREPLACE)` and syncs the parent directory. Use a trusted, stable local directory on a filesystem that supports these operations. If the final directory sync fails, the diagnostic says the finished file was already published. A crash or SIGKILL before publication may leave a hidden `.pathquill-*.tmp` file. Normal write failures clean up the staging file. Shell redirection remains available for pipelines, but it does not provide these safeguards.

## Save an offline review

`inspect`, `verify`, `growth`, `links` and `explain` accept `--output NEW` with the same private creation rules. Each saved report has exactly the bytes the command would write to stdout. Stdout stays empty. A completed report can have zero bytes or a successful `--check` finding with status 1. A late checksum error prevents publication. Save a recording receipt outside the recording directory.

Use the two snapshots from [Record and compare](#record-and-compare).

```sh
./pathquill verify "$work/after.ndjson" --output "$work/receipt.ndjson"
./pathquill inspect "$work/after.ndjson" --output "$work/inventory.ndjson"
./pathquill growth "$work/before.ndjson" "$work/after.ndjson" --output "$work/growth.ndjson"
./pathquill links "$work/after.ndjson" --summary --output "$work/links.ndjson"
./pathquill explain --filters-from "$work/after.ndjson" config.txt output.tmp \
  --output "$work/rules.ndjson"
```

The saved inventory contains one file. A same-size edit yields an empty growth report. The last command explains the exclusion of `output.tmp`. To see how a filtered draft can also affect link resolution, run `make -s demo-saved-queries`. It verifies a sealed release, finds 21 extra bytes in the documentation and explains a preview link after the generated directories are gone. Run `make -s bench-saved-queries` for a [37-root example](performance.md#saving-inventory-and-link-queries).

## Save a comparison as a private file

Use `diff --output NEW` to store a finished report next to the snapshots. It accepts report globs, event selection, move detection, summaries and `--check`. The new mode `0600` file contains the same NDJSON as stdout would receive. Standard output stays empty. An empty detailed report creates a zero-byte file.

```sh
./pathquill diff "$work/before.ndjson" "$work/after.ndjson" \
  --output "$work/changes.ndjson"
./pathquill diff "$work/before.ndjson" "$work/after.ndjson" \
  --summary --output "$work/totals.ndjson"
```

With `--check`, status 1 means a selected change was found and the report was published. Status 0 can still produce a nonempty summary. A checksum error, invalid hierarchy or incomplete write prevents publication of a partial report. Existing files and symbolic path components are refused.

Run `make -s demo-report-file` to report 100 selected edits from a 512-file rewrite, capture all changes in a metadata delta and verify that a truncated input leaves no report. Keep the difference between these two files in mind. A saved report is for reading or downstream processing. A delta can reconstruct the complete inventory when combined with the verified baseline.

## Recognize moves and summarize impact

```sh
./pathquill diff --moves "$work/before.ndjson" "$work/after.ndjson"
./pathquill check --summary --moves "$work/after.ndjson" \
  --root "app=$work/build" --root "art=$work/assets"
```

By default, a rename appears as two events. With `--moves`, a removal and addition in the same root pair only if the regular file's size and SHA-256 occur exactly once on each side. Both the source name and the destination name must be unoccupied on the opposite side. An unchanged duplicate prevents pairing. Overwrites, swaps, symlinks, directories and cross-root copies stay separate. A mode change on an otherwise unique moved file is retained in its before and after metadata. This is a content-based inference. An independent deletion and creation of matching bytes can produce the same evidence.

For `diff`, `compare` and `check`, `--summary` replaces the individual changes with one record per selected root, including empty and unchanged roots. It reports event counts, regular-file path counts, byte totals and the signed change in bytes. Exit codes are unchanged. Use both flags to count paired moves once. In the demo, four default changes become three reported changes and the regular-file byte total stays at ten. Run `make -s demo-moves` for individual changes or `make -s demo-summary` for the totals. `watch --summary` groups each poll separately. Live rename endpoints still settle independently.

### Handle large reorganizations

Add `--chunk-entries N` to `diff --moves --output NEW` for a high-volume rename. This uses anonymous files on the destination filesystem. Choose 1 to 1,000,000 rows per sorting batch. The same method runs automatically when combining `--moves` and `--chunk-entries` in `compare` or `check`.

```sh
./pathquill diff "$work/before.ndjson" "$work/after.ndjson" \
  --moves --chunk-entries 2048 --output "$work/paired.ndjson"
make -s demo-external-moves
```

Pathquill sorts regular-file occurrences by root, digest and size. A second sort puts confirmed move endpoints into path order. The report then reads both inventories again, using the original descriptors and verifying their checksums. Memory grows with a batch, the length of its paths and the number of open runs. Allow temporary space for file signatures, the two endpoint rows per inferred move, merges and the staged report. No file contents are copied.

The demo relocates a setup guide and a footer. An internal copy of the footer makes that move ambiguous, even for a public-only report. The guide produces one move with mode `0640` at its source and `0644` at its destination. The footer produces an addition and a removal. For timing and memory figures run `make -s bench-external-moves` or see the [80,000-move workload](performance.md#dense-move-inference).

## Focus a comparison

Use `--label`, `--only` and `--omit` with `diff`, `compare`, `check` and `history` to narrow the report.

```sh
./pathquill diff --label app --only '**/*.txt' --omit '**/drafts' \
  "$work/before.ndjson" "$work/after.ndjson"
./pathquill check "$work/after.ndjson" --root "app=$work/build" --root "art=$work/assets" \
  --label art --summary
./pathquill history --only 'config.txt' "$work/before.ndjson" "$work/after.ndjson"
```

Only selected paths contribute to the report and change exit status. A summary includes every selected label, even if no path matches. A live check still requires all root bindings and scans the full saved policy. Every saved input must pass integrity and compatibility checks. Use capture-time `--include` and `--exclude` to control what gets read and retained.

With `--moves`, a rename entirely inside the selection can be paired. Moving out of the selection appears as a removal and moving into it as an addition. An unselected duplicate in the same saved root still prevents an ambiguous pairing.

`make -s demo-select` checks a release folder during three observations. Writing a scratch file keeps the selected check quiet. An edited index and an archived file then produce the same two records from live and saved checks.

### Report selected events

```sh
./pathquill diff --moves --event removed --event replaced \
  "$work/before.ndjson" "$work/after.ndjson"
./pathquill diff --event modified --ignore-mode \
  "$work/before.ndjson" "$work/after.ndjson"
```

`diff`, `compare` and `check` accept `--event added`, `removed`, `modified`, `replaced` or `moved`. Repeat `--event` to combine choices. Use `--moves` to pair eligible names before filtering. It is required for `--event moved`. A move that is filtered out contributes no separate addition or removal.

`--ignore-mode` drops differences limited to permission bits. Content edits, changed link targets, replacements and moves keep the original mode metadata. Event selection controls the reported changes and the change exit status. Summary file and byte totals still describe **all selected paths** on each side. A removal-only report can therefore show zero matching events alongside a positive byte delta. Run `make -s demo-events` for an example that distinguishes a rename from a deletion and an edit from a mode change.

### Detect changes by entry kind

Select `--kind symlink` to find a link creation, removal, target change or replacement. Add `--event replaced` to focus on paths that changed type. A regular file replaced by a link matches `--kind file` as well. Naming both kinds still gives one event.

```sh
./pathquill diff "$work/before.ndjson" "$work/after.ndjson" --kind file
./pathquill diff "$work/before.ndjson" "$work/after.ndjson" \
  --kind symlink --event replaced --check
make -s demo-kind-events
```

The first command reports the changed configuration. The second exits quietly because it remained a file. The separate demo replaces a regular copy of a guide with a symbolic link to identical content. It reports the replacement, checks the rollback and saves two unrelated edits in the watch checkpoint.

- `diff`, `compare`, `check`, `watch` and `history --transitions` accept `file`, `dir`, `symlink`, `fifo`, `socket`, `block` and `char`. Repeat `--kind` to match any of them. A moved pair is always a regular file.
- Path and event selectors still apply. Selecting a directory kind tests the directory entry itself. Use a path glob to include its contents.
- Hidden edits still contribute to inventory totals and saves. On `inspect` the same flag matches one stored entry.

## Save the observation behind a live report

`check` can advance a baseline without a second scan. Choose `--checkpoint NEW` for a standalone snapshot or `--delta-output NEW` to retain only a metadata delta against the input. Both use a new private file outside every live root. The original snapshot remains unchanged.

```sh
./pathquill check "$work/after.ndjson" --root "app=$work/build" --root "art=$work/assets" \
  --checkpoint "$work/observed.ndjson"

./pathquill check "$work/observed.ndjson" --root "app=$work/build" --root "art=$work/assets" \
  --label app --delta-output "$work/observed.delta"
./pathquill replay "$work/observed.ndjson" "$work/observed.delta" \
  --output "$work/replayed.ndjson"
```

The saved state covers **every path in the capture policy**. Report selection, move pairing and summaries affect only stdout and change status. An unchanged selection can yield status 0 alongside a delta containing changes elsewhere. A reported difference yields status 1 and a valid saved result. Status 2 indicates an error. In shell scripts that stop on nonzero status, handle the difference status separately.

Pathquill validates the destination and flushes the report before publishing. A failed report or requested metrics write prevents publication. A failure while saving can occur after the report is visible, so check the final status. The data comes from one complete filesystem walk, with the same consistency limits as any live scan.

Run `make -s demo-capture` to report one app edit while recording two changes across 41 files. The example edits the app again after capture and confirms that replay still describes the earlier reported state.

### Check a large tree in batches

Use `check --chunk-entries N` when saving a complete observation with `--checkpoint NEW` or `--delta-output NEW`. It uses the same batch range and destination filesystem requirements as a [batched snapshot](#capture-a-large-tree-in-batches). A check without a saved result uses the ordinary in-memory path.

```sh
./pathquill check "$work/after.ndjson" --root "app=$work/build" --root "art=$work/assets" \
  --chunk-entries 2048 --only '**/*.txt' --delta-output "$work/batched.delta"
./pathquill verify "$work/after.ndjson" "$work/batched.delta"
make -s demo-chunk-live
```

The command validates the saved state before scanning. It keeps the same open baseline for the comparison, even if its filename changes. The full live observation and the selected report stay in private temporary files. Publication waits for the report to flush. Files edited after the scan do not change the saved observation.

Allow room on the output filesystem for temporary merges, the live inventory, a reconstructed baseline when using `--step`, the report and the requested result. A dense report can exceed the size of both inventories together. Ordinary detailed and summary reports need no in-memory list of changes. Batched move pairing needs extra disk space for file signatures and matched endpoints. Replaying steps can still require memory proportional to the number of edited paths. Use `--stream-steps` on a batched check to reduce that memory for dense inputs.

In the 64-file demo an internal version edit produces an empty public report. The next check resumes from that edit, reports a public edit and rename, and saves all four operations, including an internal log update. Replaying both steps yields an exact match to a fresh snapshot. Run `make -s bench-chunk-live` for a [100,000-edit comparison](performance.md#large-live-checks).

## Keep a compact local history

Save one full inventory and a sequence of metadata deltas when most paths stay unchanged. Use the two snapshots from the earlier example.

```sh
./pathquill delta "$work/before.ndjson" "$work/after.ndjson" --output "$work/edit.delta"
./pathquill verify "$work/before.ndjson" "$work/edit.delta"
./pathquill replay "$work/before.ndjson" "$work/edit.delta" --output "$work/rebuilt.ndjson"
cmp "$work/after.ndjson" "$work/rebuilt.ndjson"
```

A delta contains changed metadata, the expected base and target snapshot digests, and a checksum. It stores no regular-file content. Replay reconstructs an **inventory** and never creates, deletes or restores files in a scanned tree. Neither command requires access to the original trees. Both write NDJSON to stdout by default and support atomic `--output NEW`.

Supply multiple deltas to `replay` in chronological order. Each step checks the base, canonical operation list, integrity, final tree structure and target digest before the next. No reconstructed bytes are emitted on an invalid step. Keep the initial snapshot and every required delta. A later delta depends on its exact predecessor. Use occasional full snapshots to bound replay work. The checksum detects accidental changes and does not identify a trusted sender.

Use `verify BASE STEP1 STEP2` to validate a chain without creating a reconstructed file. Its receipt includes the delta count, final entry count and endpoint digests. Even a damaged intermediate state that would be repaired by a later step fails the entire command.

By default, chain verification, `squash` and `replay --output NEW` keep a map of touched paths and the current delta. Compaction also retains the net operations. They read the same open base once per delta plus a final pass, which trades additional reads for lower memory on sparse changes. File output stays private until the full chain validates. Standard-output replay keeps a complete inventory and validates it before emitting the first byte. A failed output stream can still leave a partial stream. `make -s bench-chain` checks a three-step sparse chain starting with 200,000 entries.

`make -s demo-delta` captures three versions of a 250-file tree, removes the temporary input tree and reconstructs the final snapshot from the first and two deltas. In this fixture, the three full inventories occupy 115,250 bytes. The baseline and two deltas occupy 39,333 bytes, and the replayed result is byte-identical to the final inventory. Large rewrites may produce deltas as large as a full inventory.

### Verify or replay a dense chain

A rebuild can rewrite most files at every step. Add `--stream-steps` to `verify`, `replay --output NEW` or `squash --output NEW` when the edits themselves would require too much memory. The option also works with `check --step` when saving a batched observation.

```sh
./pathquill verify "$work/before.ndjson" "$work/edit.delta" --stream-steps
./pathquill replay "$work/before.ndjson" "$work/edit.delta" \
  --stream-steps --output "$work/streamed.ndjson"
cmp "$work/after.ndjson" "$work/streamed.ndjson"
./pathquill check "$work/before.ndjson" --step "$work/edit.delta" --stream-steps \
  --root "app=$work/build" --root "art=$work/assets" \
  --chunk-entries 2048 --checkpoint "$work/streamed-check.ndjson"
make -s demo-stream-steps
```

Pathquill reads the open base and deltas together in sorted key order. The first pass validates the input documents and counts the entries at every step. The second checks each reconstructed hierarchy and digest. Compaction adds a third pass to write the net operations under their checksum. Pathquill releases the receipt or publishes the new file only after the entire chain passes.

This option keeps a current row, read buffer and one open descriptor per input, including repeated deltas. Each step also needs a small hierarchy and checksum state. Memory depends on the number of inputs, filters and row lengths. The ordinary mode opens one delta at a time and is useful for long, sparse histories or a low descriptor limit.

The demo rewrites all 128 modules twice, with a preview file included only in the middle release. Both deltas have 129 operations. A batched live check then captures one hotfix. Replaying all three steps matches a fresh scan. Run `make -s bench-stream-steps` for the [300,010-operation benchmark](performance.md#dense-delta-chains).

### Reduce a history to one transition

When only the initial and final state matter, combine the deltas in chronological order. The example below adds a second edit to the preceding history and checks that the combined delta reconstructs the final inventory.

```sh
printf 'ready\n' > "$work/build/config.txt"
./pathquill snapshot --root "app=$work/build" --root "art=$work/assets" \
  --exclude '**/*.tmp' --output "$work/last.ndjson"
./pathquill delta "$work/after.ndjson" "$work/last.ndjson" --output "$work/last.delta"
./pathquill squash "$work/before.ndjson" "$work/edit.delta" "$work/last.delta" \
  --output "$work/combined.delta"
./pathquill replay "$work/before.ndjson" "$work/combined.delta" \
  --output "$work/combined.ndjson"
cmp "$work/last.ndjson" "$work/combined.ndjson"
```

`squash` checks every intermediate state and emits the exact result of a direct endpoint `delta`. It leaves its inputs untouched. Keep the original steps if you need intermediate observations. Run `make -s demo-squash` for a temporary history with a reverted setting, a scratch file and a retained edit. The two original deltas contain six operations in 1,380 bytes. The combined delta contains one operation in 429 bytes.

For a dense rebuild, use `--stream-steps` with a new output path. It keeps one row per input while it counts, hashes and writes the net changes in three passes. All original inputs stay open. The result is the same even if every operation cancels.

```sh
./pathquill squash "$work/before.ndjson" "$work/edit.delta" "$work/last.delta" \
  --stream-steps --output "$work/compact.delta"
cmp "$work/combined.delta" "$work/compact.delta"
make -s demo-stream-squash
```

The demo rebuilds a 128-page manual and rolls back most of it. Of 258 edits, only the retirement of `legacy.txt` and a correction to `page-042.txt` survive. The two deltas take 42,884 bytes. Their 485-byte replacement reconstructs the final snapshot exactly. Run `make -s bench-stream-squash` to measure [a dense edit and a full rollback](performance.md#compacting-dense-deltas).

### Check the end of a delta chain against live files

Use `--step DELTA` once for each saved change, in order. Both `check` and `watch --from` validate the base, each operation and every intermediate state before starting the live scan. The baseline for reporting is the **last verified state**. This avoids writing a reconstructed snapshot solely to compare it with live files.

```sh
./pathquill check "$work/before.ndjson" \
  --step "$work/edit.delta" --step "$work/last.delta" \
  --root "app=$work/build" --root "art=$work/assets" --summary

./pathquill watch --from "$work/before.ndjson" \
  --step "$work/edit.delta" --step "$work/last.delta" \
  --root "app=$work/build" --root "art=$work/assets" \
  --scans 1 --debounce-ms 0 --delta-output "$work/live-next.delta"

./pathquill verify "$work/before.ndjson" "$work/edit.delta" \
  "$work/last.delta" "$work/live-next.delta"
```

The preceding example ended at `last.ndjson`. If the live roots still match it, the new delta has a header and no operations. Subsequent edits appear relative to that same endpoint. Append the new delta to the entire chain for the next run. A `--checkpoint` instead saves a standalone snapshot. Keep all earlier steps until a replacement baseline has been verified.

No input filename order is inferred. A missing, reversed or damaged step can invalidate the chain, even if later changes would repair the resulting tree. Every root label from the original capture still needs an explicit binding. Ordinary live checks and resumed watches keep a complete baseline in memory. They read and apply one delta operation at a time, then validate the complete state before proceeding.

Run `make -s demo-steps` to build three steps from a 128-file tree. The last check detects a return to the original notes, a resumed watch stays silent, and offline replay matches the final checkpoint. The three metadata steps total 1,300 bytes. The final inventory uses 20,143 bytes. Run `make -s bench-steps` to compare direct checks and explicit replay.

## Find reverted edits and temporary paths

`history` compares consecutive observations in command-line order. Supply at least two compatible snapshots, or one baseline and one or more `--step DELTA` arguments. Explicit inputs follow argument order. A third form, `history --recording DIR`, follows the recorded scan numbers. The result has one row per path that changed at any step, including its first and last affected step, event counts and original and final metadata.

```sh
./pathquill history --summary "$work/before.ndjson" "$work/after.ndjson" "$work/before.ndjson"
make -s demo-history
```

A `restored` path starts and ends with matching metadata after intermediate changes. A `transient` path appears between two absent endpoints. Other net classifications match `diff`. The demo changes a configuration, creates a temporary marker and then restores the initial tree. The endpoint diff is empty. History records four transitions across two paths. `history --check` exits 1 for this activity even when the first and last snapshots match.

Use `--summary` for counts per root. Each path is tracked independently, so a move contributes a removal and an addition. The snapshot form opens two manifests at a time, checks every intermediate digest for consistency on reread, and retains one history per selected changed path. It emits nothing if a later input is incompatible or corrupt. It cannot infer changes between observations.

### Find paths that changed repeatedly

Use `--net` to select the outcome for a whole path. Repeat it to include several outcomes. Combine it with `--min-changes N` to require at least N transitions on that path.

```sh
./pathquill history --net restored --min-changes 2 \
  "$work/before.ndjson" "$work/after.ndjson" "$work/before.ndjson"
./pathquill history --net restored --net transient --min-changes 3 \
  --by-step --check "$work/before.ndjson" "$work/after.ndjson" "$work/before.ndjson"
make -s demo-history-filter
```

The first query finds `app/config.txt`. The second requires three changes, so both steps report zero for each root and `--check` exits 0. The demo follows a longer build where `flags.txt` returns to its original contents and `work.tmp` appears, changes and disappears. The two paths account for six events. An ordinary release-note edit stays changed and a brief lock appears only twice. Both are left out.

| Outcome | Starting and ending states |
| --- | --- |
| `added` | Absent, then present |
| `removed` | Present, then absent |
| `modified` | Same entry kind with different metadata |
| `replaced` | Different entry kinds |
| `restored` | Present with the same metadata after changes |
| `transient` | Absent at both endpoints after appearing in between |

A file removed and later recreated as a link counts as `replaced` overall. Its two events are one removal and one addition. Summary and step reports include **all** transitions of matching paths, including the changes before a threshold was reached. A [history window](#isolate-changes-between-scans) resets both the starting observation and the change count.

A filtered step report retains the contributing events until each path's outcome is known. For a dense recording, use `--stream-steps --by-step` to complete one path at a time. See the [filter workload](performance.md#filtering-repeated-changes).

### Rank paths by change count

Use `--most-changed N` to find the busiest paths across all selected roots. The example ranks a sequence of snapshots and then compares the result with one computed from deltas. Both identify `app/config.txt` with two changes.

```sh
./pathquill history --most-changed 1 "$work/before.ndjson" "$work/after.ndjson" \
  "$work/last.ndjson" --output "$work/top-path.ndjson"
./pathquill history --most-changed 1 "$work/before.ndjson" \
  --step "$work/edit.delta" --step "$work/last.delta" --stream-steps \
  --chunk-entries 1 --output "$work/top-from-steps.ndjson"
cmp "$work/top-path.ndjson" "$work/top-from-steps.ndjson"
cat "$work/top-path.ndjson"
make -s demo-history-rank
```

The demo compares six builds. The web build ID changes five times. Two API settings and the web banner change four times each before returning to their original contents. `--most-changed 3` lists the build ID and both settings because `api` sorts before `web`. Adding `--net restored` drops the ID and brings the banner into view.

Select a limit from 1 to 1,000,000. The recording window and all path filters apply before ranking. Equal counts use ascending root and raw path bytes. `--check` returns 1 when at least one path qualifies.

For a short list from a dense recording, combine `--most-changed` with `--stream-steps` to keep at most N candidates plus the current path and input state. This can write to stdout after validation. For a large result, `--chunk-entries N --output NEW` sorts candidates in anonymous batches on the destination filesystem. The batch limit counts rows. It cannot reduce the path map used by ordinary snapshot comparisons. See [ranking performance](performance.md#ranking-frequent-changes).

### Read changes in observation order

Use `history --transitions --order step` to follow a sequence across paths. This example reuses the staged and release directories from [the direct comparison](#compare-two-trees-directly). A file is renamed for a release and then renamed back. Both reports describe the same four changes.

```sh
./pathquill snapshot --root "docs=$pair/staged" --output "$pair/staged.pq"
./pathquill snapshot --root "docs=$pair/release" --output "$pair/release.pq"
./pathquill delta "$pair/staged.pq" "$pair/release.pq" --output "$pair/rename.delta"
./pathquill squash "$pair/staged.pq" "$pair/rename.delta" --reverse --output "$pair/revert.delta"
./pathquill history --transitions --order step "$pair/staged.pq" "$pair/release.pq" \
  "$pair/staged.pq" --output "$pair/timeline.ndjson"
./pathquill history --transitions --order step "$pair/staged.pq" \
  --step "$pair/rename.delta" --step "$pair/revert.delta" --stream-steps \
  --chunk-entries 1 --output "$pair/timeline-from-steps.ndjson"
cmp "$pair/timeline.ndjson" "$pair/timeline-from-steps.ndjson"
cat "$pair/timeline.ndjson"
make -s demo-transition-order
```

| Step | First row | Second row |
| --- | --- | --- |
| 1 | `install.txt` removed | `setup.txt` added |
| 2 | `install.txt` added | `setup.txt` removed |

Each step represents an observation. Within that step the root and raw path determine row order. The report cannot establish which file changed first between observations. Quiet or hidden steps retain their numbers. Use `--order path` or omit `--order` to follow a single path through all its revisions.

The demo follows a maintenance banner at scan 5, a failed release at scan 8, the rollback at scan 11 and a return to normal at scan 15. A build ID kept advancing. Selecting only restored and transient paths leaves eight edits across two roots.

Chronological order buffers visible rows. Use `--chunk-entries N --output NEW` for private sorted batches on disk. When reading deltas, add `--stream-steps` to limit the history state to one path’s revisions at a time. The batch size counts visible rows. See [chronological sort timings](performance.md#ordering-changes-by-step).

### Follow every edit to a path

Use `history --transitions` to see the original before and after metadata for each edit. By default, rows are grouped by root and path, then ordered by local step within that path. This keeps all revisions of a file together.

```sh
./pathquill history --transitions --only config.txt --net restored \
  "$work/before.ndjson" "$work/after.ndjson" "$work/before.ndjson"
./pathquill history --transitions --event removed --check \
  "$work/before.ndjson" "$work/after.ndjson" "$work/before.ndjson"
make -s demo-history-transitions
```

The first command shows the forward edit at step 1 and its reversal at step 2. The second finds no removals, so it exits 0. A recording also supplies the original scan number. A saved report can use `--stream-steps --output NEW` with a recording or explicit deltas to keep only one path’s revision list at a time.

The demo follows two paths during a deployment. At scan 8 the `current` link points to `preview.txt` and the permissions on `deploy.cfg` change from `0600` to `0644`. The link is restored at scan 13. The configuration content changes at scan 13 and returns to its original state at scan 19. A comparison of the endpoints is empty.

- `--net restored --min-changes 3` selects the configuration using all three edits.
- `--event modified --ignore-mode` then suppresses its permission-only change. The two visible edits still show the actual permissions at each step.
- `--kind` tests either endpoint of each transition after the path qualifies. Earlier hidden edits still count toward `--min-changes`.
- Repeat `--event` to include several of `added`, `removed`, `modified` and `replaced`. `--check` reflects only the rows that pass every filter.

Choose one view per command. `--transitions` lists individual events, `--by-step` totals each step, `--summary` totals each label and `--most-changed` ranks paths. The default reports a single row per changed path. See the [transition benchmark](performance.md#individual-history-transitions).

### See when a rollback happened

Use `history --by-step` to show the sequence of changes. Each transition has one row per selected label. Quiet rows preserve the timeline even if `--only` hides all changes for one label. A session with only a baseline produces no step rows.

```sh
./pathquill history --by-step "$work/before.ndjson" \
  "$work/after.ndjson" "$work/before.ndjson"
make -s demo-history-by-step
```

The demo records a preview deployment followed by a hold and rollback. At scan 2 a banner and channel edit add 14 bytes to the web root. At scan 7 an operations lock adds 7 bytes. Scan 11 reverses both. The endpoints match and history still reports six changes. `--check` returns 1 for any selected activity. `--summary` gives one total per label across the whole history and cannot be combined with `--by-step`.

The `step` field is a consecutive one-based transition number. `scan` is the original number from a recording filename or `null` for snapshots and explicit deltas. File and byte differences count selected regular file paths. A rename appears as a removal and addition. A file replaced by a directory subtracts one file and its old length. For a larger example, run `make -s bench-history-by-step`.

### Inspect the original steps of a compact history

When you kept a baseline and deltas, pass each original delta with `--step`. No intermediate snapshot files are required. A repeated unchanged step still counts toward the observation numbers.

```sh
./pathquill history "$work/before.ndjson" \
  --step "$work/edit.delta" --step "$work/last.delta" --summary
make -s demo-history-steps
```

The command verifies the base, each delta and each reconstructed state before releasing any records. It uses the same open base for all comparisons. By default it retains the latest edit per touched path, the current delta and the selected path histories. An invalid intermediate state fails even when it is hidden by report selection or repaired later.

The demo starts a preview release, waits through two unchanged observations and rolls back. The setting `channel.txt` is restored. The temporary `deploy.lock` disappears. Their first and last changes are at steps 1 and 4. The original deltas reveal four events across five observations. Squashing the chain leaves zero operations and discards the evidence of that activity. Run `make -s bench-history-steps` for a [large sparse history](performance.md#history-from-deltas).

### Save large history reports

Add `--output NEW` to any form of `history` to create a private mode `0600` report. This preserves the stdout format and `--check` status. An empty detail report creates a zero-byte file. Summaries include quiet selected labels.

For dense delta chains, add `--stream-steps` with `--summary`, `--by-step`, `--most-changed` or `--output`. Pathquill reads every input twice, keeping one open descriptor and current row per input. It groups changes to each path in order and keeps only one selected path history at a time. Summary counts go to stdout after verification. The chronological view keeps counters for each step and label with activity. It fills in the quiet rows at the end. Unranked detail rows need a private file so a bad final step cannot release earlier results.

```sh
./pathquill history "$work/before.ndjson" \
  --step "$work/edit.delta" --step "$work/last.delta" \
  --stream-steps --output "$work/history.ndjson"
./pathquill history "$work/before.ndjson" "$work/after.ndjson" "$work/last.ndjson" \
  --output "$work/expanded-history.ndjson"
cmp "$work/history.ndjson" "$work/expanded-history.ndjson"
make -s demo-stream-history
```

The demo rolls back a preview of a 96-page guide. Comparing the guide before and after shows no differences. Its history reveals 194 changes, including a temporary review note. The complete report also includes the status file that changed outside the guide. Run `make -s bench-stream-history` for a [100,004-path rollback](performance.md#history-of-a-dense-rollback).

## Watch for settled changes

```sh
./pathquill watch --root "app=$work/build" \
  --include '**/*.txt' --exclude 'vendor/**' \
  --interval-ms 100 --debounce-ms 300 --scans 50
```

Use the same shell as the preceding example. A quiet run exits without events. For an interactive experiment, edit `config.txt` from a second terminal and restore the original contents before continuing. Each poll starts after the preceding scan finishes and the interval elapses. The default interval is 500 ms. Each path must remain unchanged across successful observations covering the quiet period, 250 ms by default. An edit restarts that path's timer. Returning to the last settled value cancels the pending change. A zero debounce emits changes on the first poll that sees them.

Quiet, maximum-delay and idle timers use the time each scan finished. A blocked metrics pipe may delay the next scan, but it cannot turn an earlier observation into a later one.

The first scan counts toward `--scans`. Without an explicit stop condition, the watch continues until Ctrl-C or SIGTERM. Pending changes remain unpublished on exit. Events include a one-based poll number. No timestamps or PID values enter the stream. Polling can miss short-lived states between observations. By default it rereads selected file content on each pass, so budget the interval for your tree size.

### See which changes are still waiting

Use `--debounce-stats` to tell whether an apparently quiet watch has seen any edits. It writes one [debounce metrics row](format.md#debounce-metrics) per accepted poll to stderr. This example resumes with one known edit and a long quiet period. The maximum delay forces that change to settle at the second observation.

```sh
./pathquill watch --root "app=$work/build" --root "art=$work/assets" \
  --from "$work/before.ndjson" --scans 2 --interval-ms 40 \
  --debounce-ms 60000 --max-delay-ms 1 --debounce-stats 2> "$work/debounce.ndjson"
cat "$work/debounce.ndjson"
make -s demo-debounce-stats
```

| Poll | Started | Pending | Settled | Forced | Selected |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 1 | 1 | 0 | 0 | 0 |
| 2 | 0 | 0 | 1 | 1 | 1 |

The demo begins with five pending edits. One is canceled and one changes again. Four settle at the deadline. Two reach the report because a permission edit and another label are hidden. The summary prints a single row for the two visible changes.

- `started`, `updated` and `canceled` count new candidates, revisions to pending candidates and returns to the last settled value.
- `pending` counts paths still waiting. `settled` counts this poll’s completed changes. `forced` is the part that reached the maximum delay before becoming quiet.
- `selected` counts individual changes eligible for stdout after report filters. A positive count does not certify publication. Check the exit status before using a saved result.

Add `--stats` for a scan record immediately before each debounce row. A scan can finish successfully and still exceed a [watch limit](#refuse-an-oversized-watch-poll). Such a poll can have scan statistics but no debounce row. On failure, stderr may include a plain diagnostic. Metrics contain no filenames, digests or link targets. See [measurements with counters enabled](performance.md#debounce-counters).

### Stop after a selected change

Use `--until-change` to wait for the first poll that produces a matching, settled change. This example waits for edits or replacements of text files under the app label. It returns the entire matching batch in path order, then exits. The scan cap also ends the wait if no match arrives.

```sh
./pathquill watch --root "app=$work/build" --root "art=$work/assets" \
  --label app --only '**/*.txt' --omit 'drafts' --ignore-mode \
  --event modified --event replaced --until-change --check \
  --interval-ms 100 --debounce-ms 200 --scans 50
make -s demo-watch-report
```

`--check` returns 1 at successful exit if any events were printed, even when later polls were quiet. Without `--check` a successful watch returns 0 either way. Errors take priority and return 2. A resumed watch can match on poll 1 with zero debounce.

`--label`, `--only`, `--omit`, `--event`, `--kind` and `--ignore-mode` act on settled events. Repeat `--event` to accept any combination of `added`, `removed`, `modified` and `replaced`. Rename endpoints settle independently. Use `diff --moves` on snapshots for moved-file inference.

Hidden changes still advance the settled baseline. They reset the idle clock, appear in a full checkpoint and can affect the `before` metadata of a later visible change. A pending edit anywhere in the capture prevents a checkpoint, even on a successful match. The demo resumes after a hidden mode edit and an unrelated log change, publishes only the subsequent content edit, then checks that an unfiltered restart is silent.

### Wait for a complete checkpoint

Add `--wait-settled` when resuming from a snapshot, delta chain or recording. The watch stops at the first observation with no pending changes. In this example the old snapshot has one edit to catch up on. The first watch takes two polls, saves the complete inventory and exits. Resuming from that checkpoint takes just one poll.

```sh
./pathquill watch --root "app=$work/build" --root "art=$work/assets" \
  --from "$work/before.ndjson" --wait-settled --scans 8 --interval-ms 40 \
  --debounce-ms 60000 --max-delay-ms 1 --checkpoint "$work/fully-settled.pq"
cmp "$work/last.ndjson" "$work/fully-settled.pq"
./pathquill watch --root "app=$work/build" --root "art=$work/assets" \
  --from "$work/fully-settled.pq" --wait-settled --scans 3 --interval-ms 40 \
  --stats 2> "$work/quiet-resume.ndjson"
make -s demo-wait-settled
```

For a fresh watch, pair `--wait-settled` with `--until-change` or `--max-events N`. You can also use these combinations on resume. Pathquill remembers when the selected event threshold is reached. It continues publishing whole polls until all pending changes have settled or reverted, even on hidden paths. In the demo the edited page appears on poll 2. A hidden build ID finishes on poll 3 and both edits reach the checkpoint.

Use a scan or duration bound on busy roots. An independent stop can still end the watch early. If any edits are pending, saving the final checkpoint or delta fails. Choose a new output name on every run.

### Bound a watch by time or event count

For a short observation window, set `--duration-ms N`. To stop once enough matching changes have arrived, add `--max-events N`. A time or scan bound always applies. An event threshold can optionally [wait for pending edits](#wait-for-a-complete-checkpoint).

```sh
./pathquill watch --root "app=$work/build" --root "art=$work/assets" \
  --duration-ms 50 --interval-ms 60000 --max-events 10 --check
./pathquill watch --root "app=$work/build" --root "art=$work/assets" \
  --from "$work/before.ndjson" --summary --debounce-ms 0 \
  --max-events 1 --duration-ms 2000
make -s demo-watch-bounds
```

The first command captures a baseline, waits 50 ms and exits quietly without waiting for the full one-minute interval. The second finds the edit to `config.txt` while resuming and stops after that first report.

- The duration is 1 to 86,400,000 ms, measured by a monotonic clock from the completion of the first live scan. Once the deadline is reached the watch starts no further poll. A scan already in progress finishes, including retries and output. Startup, slow I/O and final saves can extend process time.
- The event limit counts selected, settled changes across all polls, including a resumed first poll. It counts individual changes in a summary. An entire poll is published together, so the last batch may exceed the threshold. Use either `--max-events` or `--until-change`.
- A time limit never forces a pending change to settle. A pending path still blocks a requested checkpoint, delta or complete recording, even if that path is hidden from the report.

In the demo, three deployed pages changed while the watch was offline. A two-event threshold returns all three edits. The saved checkpoint also contains a new page and a build ID excluded from the report. See [the timing measurement](performance.md#watch-duration).

### Refuse an oversized watch poll

A deployment expected to change one file might instead remove a whole directory. Set `--limit-settled N` to reject a poll before any of its newly settled events reach a consumer. Set `--limit-pending N` to limit how many paths can still be waiting for a quiet observation. The two limits apply independently to every poll.

```sh
./pathquill watch --root "app=$work/build" --root "art=$work/assets" \
  --from "$work/before.ndjson" --debounce-ms 0 --scans 1 \
  --limit-pending 0 --limit-settled 1 --checkpoint "$work/accepted.pq"
cmp "$work/last.ndjson" "$work/accepted.pq"
make -s demo-watch-capacity
```

The current `config.txt` edit settles immediately and the one-change limit accepts it. In the demo, an incoming build lacks eight files and has a changed build ID. A report restricted to removed HTML pages would show two events. The capacity checks still count nine changes, including the hidden ones. A limit of eight rejects the entire poll. After reviewing the full change summary, the demo accepts nine and saves the complete state.

| Option | What counts | At the limit | Above the limit |
| --- | --- | --- | --- |
| `--limit-pending N` | Paths waiting after this observation | Accept | Fail the poll |
| `--limit-settled N` | Paths newly settled this poll | Accept | Fail the poll |
| `--max-events N` | Selected events over the whole watch | Stop after publishing | Stop after publishing |

A hard limit accepts zero through 18,446,744,073,709,551,615. It counts all captured paths, including directories and links, before label, path, mode and event selection. It leaves the size of the starting inventory unrestricted. Combine it with [scan limits](#bound-a-live-scan) to constrain the captures themselves. These counts do not bound total process memory.

An excessive poll exits 2. Earlier output and complete recording steps remain available. There is no saved step for the rejected observation and no final checkpoint or delta. Run `check --summary` against the previous inventory to review the live changes before resuming. See [backlog timings](performance.md#watch-capacity).

### Watch counts and byte totals

Use `watch --summary` to get one line per label that has at least one matching settled event in a poll. A quiet label produces no row. The rows contain label names and totals, with no changed paths, digests or link targets. The `scan` number groups simultaneous reports. Labels are sorted within each poll.

```sh
./pathquill watch --root "app=$work/build" --root "art=$work/assets" \
  --from "$work/before.ndjson" --summary --only '**/*.txt' --event modified \
  --debounce-ms 0 --until-change --interval-ms 100 --scans 5
make -s demo-watch-summary
```

Event counts reflect `--event`, `--kind` and `--ignore-mode`. File and byte totals include every settled regular file in the selected labels and paths, including unchanged files. A hidden addition can change the next report's starting total. A pending file only counts once it settles. The check status, idle timers and save rules are the same as for individual events.

The demo reports two modified text files from a release. The `docs` summary goes from 12 to 20 bytes because a guide grew by four bytes and a new note added four more. The `web` total falls from eight to five bytes. A separate log root has no modified file and stays silent. The saved checkpoint contains all six files, including the new log and a stylesheet outside the text selection.

Run `make -s bench-watch-summary` to [compare report sizes](performance.md#watch-summary-output) for 10,000 edits.

### Limit a burst or stop on idle

```sh
./pathquill watch --root "app=$work/build" --interval-ms 100 \
  --debounce-ms 300 --max-delay-ms 2000 --idle-ms 3000 --scans 100
```

`--max-delay-ms` limits how long a path can keep changing without a report. Each path has two clocks. A new candidate restarts its quiet clock. Its burst starts when it first differs from the published state. The first complete poll to reach either threshold emits the current value and starts over. Reverting to the published state cancels the burst. These events can show intermediate content while writing continues.

`--idle-ms` ends the watch after an interval with no pending paths or newly settled events. A canceled burst also restarts the idle clock. The first silent scan starts it. The watch still obeys `--scans` as a hard limit and refuses a checkpoint with pending changes.

Both limits are optional and accept 1 to 86,400,000 milliseconds. Their clocks use monotonic time and are checked only at successful polls. Scan time and interval determine actual latency. Neither limit changes the default poll rate. `make -s demo-limits` resumes from a saved state, publishes a change on scan 2, exits idle on scan 3 and verifies the checkpoint.

### Survive a short burst of writes

A file that changes during a read can invalidate a scan. By default, Pathquill attempts the whole scan up to three times. For build directories where a write burst can last longer, opt into a bounded recovery budget.

```sh
./pathquill watch --root "app=$work/build" --unstable-retries 4 \
  --stats --interval-ms 100 --scans 10
make -s demo-retries
```

`--unstable-retries N` accepts 0 through 32 extra attempts, with 0 the default. The first two retry delays are 10 ms. Additional attempts wait 50, 100, 200, 400 and then 800 ms each. A budget of four therefore permits seven attempts and at most 770 ms of scheduled backoff per poll, in addition to the time spent scanning.

Recovery applies only to unstable reads, changed metadata and transient lookups. With a positive budget the scanner pins all bound roots up front and checks their identities before and after waiting. Missing, replaced or inaccessible roots, symlink traversal, permission errors and ordinary I/O failures stop the watch. Exhaustion returns 2 without publishing a checkpoint.

Failed attempts contribute no events, successful poll numbers or cache updates. On the fourth or later attempt every selected file is rehashed. A recovered observation restarts the idle and quiet clocks. A pending path keeps its original maximum-delay deadline, so its latest observed value may be published immediately. An interruption during opted-in recovery returns the signal status without saving.

`make -s demo-retries` compares a separate short-read simulator with the ordinary binary. `make -s bench-busy` uses the production CLI alone while appending to one generated 16 MiB file. The latter is an optional timing experiment. The [measurements](performance.md) explain why retry counts can vary.

### Resume after downtime

Supply an earlier snapshot with `--from`. Watch validates it, restores the saved filters, and compares its entries with the first live scan. Bind all the same labels to explicit directories. Omit `--include` and `--exclude` when resuming. With zero debounce, edits made while the watcher was stopped appear on scan 1. A positive quiet period requires later observations even when resuming.

```sh
./pathquill watch --root "app=$work/build" --root "art=$work/assets" \
  --from "$work/before.ndjson" --checkpoint "$work/resumed.ndjson" \
  --scans 1 --debounce-ms 0
./pathquill verify "$work/resumed.ndjson"
```

`--checkpoint NEW` requests a private snapshot of the last fully settled observation on clean exit. It works with either a fresh baseline or `--from`. The destination must be new and outside all roots. The writer pins its directory and checks it again before publication. No checkpoint is written after a failed scan, failed startup message, broken event stream or unsettled final observation. In those cases the command returns 2. If the initial scan is interrupted before startup completes, it returns the conventional signal status. A second interrupt can abort the final save.

A checkpoint records observed filesystem state. It provides no acknowledgement from a downstream consumer. On failure, retain the previous baseline and expect possible repeat events when replaying from it. Edits after the last complete scan are discovered on the next resume. `make -s demo-resume` creates a checkpoint, changes two files while offline, recovers the one matching the saved filters and confirms that another restart stays silent.

### Save only the net changes from a resumed watch

When most of a build stays the same, keep the original baseline and write one compact metadata delta. Supply `--from` with the original snapshot and choose either `--delta-output` or `--checkpoint`. Both require a new off-tree destination and a fully settled final observation.

```sh
./pathquill watch --root "app=$work/build" --root "art=$work/assets" \
  --from "$work/before.ndjson" --delta-output "$work/watched.delta" \
  --scans 1 --debounce-ms 0 --label app
./pathquill verify "$work/before.ndjson" "$work/watched.delta"
./pathquill replay "$work/before.ndjson" "$work/watched.delta" \
  --output "$work/watched.ndjson"
```

The report and the saved delta answer different questions. `--check` returns 1 if the watch emitted any selected event. The delta describes every net change since the baseline, even for a path that was hidden from the report. Two opposite edits can produce two events and a header-only delta. A pending edit anywhere prevents the save.

The watch remembers the baseline digest and the initial value of each path that still differs. It drops that extra record when a path returns to its initial value. Neither the original file nor a fresh live scan is needed at shutdown. Keep the exact baseline and any supplied steps for later replay.

Run `make -s demo-watch-delta` for a generated 256-file build. A public page and an internal state file both change. The report shows the page. Replay reconstructs both edits byte for byte after the build directory is gone. The next full inventory uses 40,395 bytes and the delta uses 608 bytes. Both histories keep the baseline.

### Record a watch for later replay

Use `--record-steps DIR` when a build can roll back between the first and last observations. Give each recording its own existing, empty directory outside all roots. The directory and its ancestors must be free of symlinks. Use one writer and leave the directory and its files in place. Choose one of `--record-steps`, `--checkpoint` or `--delta-output`.

```sh
mkdir -m 700 "$work/session"
./pathquill watch --root "app=$work/build" --root "art=$work/assets" \
  --from "$work/before.ndjson" --record-steps "$work/session" \
  --scans 1 --debounce-ms 0 --summary
./pathquill verify --recording "$work/session"
make -s demo-watch-record
```

This example uses the edits made since the earlier baseline. A fresh watch starts `base.pq` at its first live scan. A resumed watch saves its fully verified starting inventory, including all `--step` inputs, so changes during downtime can form step 1. A session with no changes contains only `base.pq`.

Each `step-*.delta` uses the 20-digit poll number in its name. Process these files in filename order. Quiet polls leave gaps. Report selectors never remove entries from the saved observations. While any path is pending, the recorder accumulates all settled edits. Once the whole observation settles it saves their net effect. Changes that cancel before that point leave no step.

Each file is private, synced and published separately. A failed report write prevents the current step. A later failure or an exit with pending paths leaves earlier complete observations intact. An unsettled exit returns 2. Use a new directory for the next session. The recording contains metadata and digests only. It cannot restore file contents or establish that no later step was lost.

The demo reports a banner edit and its rollback. The recording also captures a temporary backup hidden from the live report. Replaying both steps reproduces the original inventory. `make -s bench-watch-record` measures [recording overhead on 10,000 files](performance.md#recording-a-settled-observation).

### Read a recorded session

Pass `--recording DIR` to `verify`, `inspect`, `links`, `diff`, `growth`, `duplicates`, `history`, `replay` or `squash` to use every recorded step. This replaces the positional files and any `--step` list. No live root is needed. Keep reports and other output outside the session directory.

```sh
./pathquill history --recording "$work/session" --summary
./pathquill replay --recording "$work/session" --output "$work/session-final.pq"
./pathquill squash --recording "$work/session" --output "$work/session-net.delta"
make -s demo-recording
```

A session with only `base.pq` is valid. Its chain receipt shows zero deltas, its history has one observation and no changes, and its compact delta is empty except for the sealed header. In a longer session the recorded files might come from polls 7 and 81. History assigns them step numbers 1 and 2.

Use a finished, stable directory containing only `base.pq` and its `step-*.delta` files. The reader rejects unexpected entries, symlinks and nonregular files. It opens the members relative to the original directory handle and checks membership, identities and metadata again before releasing results. If a crash left unrelated temporary files, select the complete files explicitly in chronological order with the ordinary commands.

The ordinary reader uses one delta descriptor at a time. The `--stream-steps` option retains a descriptor per step and suits large rewrites in shorter sessions. Both modes index the filenames and metadata. Run `make -s bench-recording` for a [1,200-step session with a low descriptor limit](performance.md#long-recorded-sessions).

### Detect a missing final step

An interrupted copy can contain an internally valid history while missing its last rollback. Once a recording is complete, use `seal` on the original. Keep the result outside the recording in a trusted location. Later, check a copy against that reference. These commands use the previous example's session and exercise both creation and verification.

```sh
./pathquill seal --recording "$work/session" --output "$work/session.seal"
./pathquill verify --recording "$work/session" --expect-seal "$work/session.seal"
./pathquill history --recording "$work/session" --expect-seal "$work/session.seal" --by-step
make -s demo-seal
```

The demo copies only the first two of three deltas. Ordinary verification succeeds because both copied steps are valid. The complete seal catches the missing rollback and prevents publication of a misleading replay. A separately saved seal through scan 7 matches the intended earlier copy.

- `seal` verifies the selected chain and emits one [recording seal](format.md#recording-seals). Add `--stream-steps` for a dense chain. Relocating a recording leaves its seal unchanged.
- `--expect-seal FILE` works with `verify`, `inspect`, `links`, `diff`, `growth`, `duplicates`, `replay`, `squash`, `history`, `check` and `watch` when using `--recording`. A mismatch exits 2 before live work, reports or saved outputs. A match still requires full verification of the selected contents.
- A cutoff must select the same files used to make the seal. An additional final step changes a full seal. A cutoff can still check the earlier prefix.
- A seal cannot establish who made the recording, detect losses that predate it or protect against replacement of both the archive and its reference. It contains no file contents or local directory paths.

Run `make -s bench-seal` for [verification timings](performance.md#checking-recording-seals).

### Recover a state before a rollback

Add `--through-scan N` to any command using `--recording DIR`. The command uses the base plus every persisted step whose original scan number is at most N. This is an inclusive cutoff. It accepts integers from 0 to 18,446,744,073,709,551,615.

```sh
./pathquill history --recording "$work/session" --by-step
./pathquill verify --recording "$work/session" --through-scan 0
./pathquill replay --recording "$work/session" --through-scan 0 \
  --output "$work/session-start.pq"
make -s demo-through-scan
```

The example recovers the base. In the demo a preview was saved at scan 2, a deployment hold at 7 and a rollback at 11. A cutoff of 9 returns the hold. Comparing that inventory to the current build reveals two removals and a channel edit. A cutoff before the first saved step selects the base. After the final step it selects the latest saved inventory. A missing scan has no independent observation, so this cannot recover temporary or unsettled content.

A successful `verify` with a cutoff covers **only the selected prefix**. Later file contents may still be corrupt. The command checks names, file types, redirected streams and directory stability across the entire recording. To validate all stored contents, omit the cutoff.

`check` and `watch` can use the same cutoff. A saved live delta then starts at that earlier state, and an independent continuation starts its own numbering at 1. The input recording remains unchanged. Run `make -s bench-through-scan` for the [long-session prefix workload](performance.md#selecting-an-earlier-state).

### Reconstruct an earlier inventory

Keep a later snapshot and a small reverse delta when you need to reproduce an earlier file list. This recovers the inventory, including digests and link targets. File contents require a separate backup. Neither command changes the live tree.

```sh
./pathquill squash --recording "$work/session" --after-scan 0 --through-scan 1 \
  --expect-seal "$work/session.seal" --reverse --stream-steps --output "$work/undo.delta"
./pathquill replay "$work/session-final.pq" "$work/undo.delta" --output "$work/recovered-start.pq"
cmp "$work/session-start.pq" "$work/recovered-start.pq"
./pathquill squash "$work/before.ndjson" "$work/edit.delta" "$work/last.delta" \
  --reverse --output "$work/reverse-chain.delta"
cmp "$work/undo.delta" "$work/reverse-chain.delta"
make -s demo-squash-window
```

Both `cmp` commands should be silent. The recording and the explicit chain took different routes between the same endpoints, so their reverse deltas match byte for byte.

For a recording, use the last inventory through each bound. In the demo, bounds 5 and 14 pick scans 3 and 13. The preview changed 48 pages and then restored them. The reverse delta needs just three operations to change the index, restore the legacy entry and drop the release entry. Omit `--reverse` for a forward delta. Keep explicit input deltas in their original order in either direction.

Verification always begins at the base and continues through the upper bound. Any requested seal must cover that prefix. See [timings for both directions](performance.md#compacting-a-recorded-window).

### Explain a recorded size increase

Start with `growth` to locate the largest directory changes between two states. Then use `duplicates` at the upper scan to find repeated file contents. These commands read the recording directly and work after the build directories are gone.

```sh
./pathquill growth --recording "$work/session" --after-scan 0 --through-scan 1 \
  --expect-seal "$work/session.seal" --largest 10 --check
./pathquill duplicates --recording "$work/session" --through-scan 1 \
  --stream-steps --summary --check
./pathquill duplicates --recording "$work/session" --stream-steps \
  --chunk-entries 8 --output "$work/recorded-copies.ndjson"
make -s demo-recorded-storage
```

The earlier example changes six bytes to six different bytes. `growth` produces no rows and the duplicate summary reports one file with no extra copies. The demo shows a different outcome.

| Scan | Build state | Bundle size | Extra runtime paths |
| ---: | --- | ---: | ---: |
| 4 | Shared runtime and a bundle manifest | 3 bytes | 0 |
| 11 | Two copies accidentally added to the bundle | 65,539 bytes | 2 |
| 16 | Copies removed | 3 bytes | 0 |

For that demo, `growth --after-scan 6 --through-scan 12` selects the states at scans 4 and 11. `duplicates --through-scan 12` then explains the entire 65,536-byte increase with two extra copies of a 32 KiB file. The totals are logical bytes across paths. Filesystem sharing can change the physical cost.

Only `growth` takes a lower bound. Duplicate detection examines a single inventory and may read the selected recording several times. For large reports use `--stream-steps --chunk-entries N --output NEW`. See the [measured storage queries](performance.md#storage-queries-on-recordings).

### Compare two recorded states

Use `diff --recording DIR` for the changes that remain at the end of a session. By default the initial state is `base.pq` and the final state includes every step. Choose two earlier states with `--after-scan A --through-scan B`. Each bound selects the last saved state at or before its scan number.

```sh
./pathquill diff --recording "$work/session" --after-scan 0 --through-scan 1 \
  --expect-seal "$work/session.seal" --moves
./pathquill diff --recording "$work/session" --stream-steps --moves \
  --chunk-entries 8 --output "$work/recorded-changes.ndjson"
./pathquill diff --recording "$work/session" --after-scan 1 --through-scan 1 \
  --stream-steps --summary --check
make -s demo-recorded-diff
```

The first two commands find the same change to `config.txt` in the single-step session. The third compares scan 1 with itself. Each root has zero changes and `--check` exits 0.

In the demo a guide moves from `install.txt` to `setup.txt`. The banner switches to a preview and back. A temporary review file appears and disappears. A direct `diff --moves` reports one move. [History](#isolate-changes-between-scans) shows all six transitions, including the removal and addition that make up the move.

The command validates every selected step, including setup before the lower bound. It builds the report directly from the recording. No replay files or live roots are needed. With `--stream-steps` the reader tracks one starting value at a time across all open inputs. Use `--output` to stream a large report into private staging. With `--moves`, add `--chunk-entries` to sort likely pairs on disk. See [the comparison workload](performance.md#comparing-recorded-states).

### Isolate changes between scans

Use `history --recording DIR --after-scan A --through-scan B` for a specific period. The starting inventory is the last one at or before A. Only transitions with `A < scan ≤ B` count toward the report. Omit the upper bound to include the rest of the session.

```sh
./pathquill history --recording "$work/session" --after-scan 0 \
  --through-scan 1 --by-step --expect-seal "$work/session.seal"
./pathquill history --recording "$work/session" --after-scan 1 \
  --through-scan 1 --stream-steps --summary --check
make -s demo-history-window
```

In the earlier one-step example, the first query includes the edit at scan 1. The second has equal bounds. It reports one starting observation and zero changes for each root, then exits 0.

The demo isolates a preview and rollback in a longer deployment. The requested window is after scan 5 through scan 14. Setup at scan 3 establishes the starting state. A patch at scan 21 comes later.

| Local step | Original scan | Result | Net bytes at this step |
| ---: | ---: | --- | ---: |
| 1 | 8 | Switch to preview and add a lock | +8 |
| 2 | 13 | Restore stable and remove the lock | −8 |

The endpoints match. Four events affected two paths in the meantime, so `history --check` returns 1. The channel is `restored` and the lock is `transient` relative to this window.

The recording seal and validation still cover the base and **every** step through the upper bound, including setup. The lower bound changes only reporting. Skipping earlier output can save disk space. Verification still reads the earlier steps. See the [window benchmark](performance.md#measuring-a-history-window).

### Query an earlier inventory directly

Use `inspect --recording DIR` or `links --recording DIR` when you need a report from a recorded session. Add `--through-scan N` to examine the last saved state through scan N. Neither command needs live directories or writes a reconstructed snapshot.

```sh
./pathquill inspect --recording "$work/session" --through-scan 0 --kind file
./pathquill inspect --recording "$work/session" --stream-steps \
  --expect-seal "$work/session.seal" --largest 100 --chunk-entries 32 \
  --output "$work/session-ranking.ndjson"
./pathquill links --recording "$work/session" --status unresolved --trace --check
./pathquill inspect --recording "$work/session" --filters --output "$work/session-filters.json"
make -s demo-recorded-queries
```

The first query finds the original `config.txt`. The ranking shows the changed file at the final saved scan. The two-root example has no links. The demo examines a release where a shortcut changes before its target arrives.

| Scan | Files in `releases/` | Result for `public/current` |
| ---: | --- | --- |
| 4 | `v1.txt` | `missing` after two hops, exit 1 with `--check` |
| 9 | `v1.txt` and `v2.txt` | `resolved` to `releases/v2.txt`, exit 0 |

Even a query with zero matches or `--filters` verifies the full selected chain. `--expect-seal` must cover that same prefix. Save reports outside the recording directory. Each recorded query checks its inputs again before publishing the result.

Ordinary mode retains touched paths and one delta at a time. For dense sessions, `--stream-steps` uses two passes and keeps each selected input open. On a large ranking, `--chunk-entries` controls the separate sorting cost. Link queries still need an index of captured targets. See the [100,000-path workload](performance.md#querying-an-earlier-inventory).

### Resume a completed session

`check --recording DIR` and `watch --recording DIR` start at the last fully verified inventory. Supply exactly the same labels with explicit local roots. The paths may be different. Omit the positional base, `--from` and `--step`. A resumed watch restores capture filters, while a live check can still apply `--filters-from` to its report.

The next `check` intentionally returns 1 for a new file. In a shell with `set -e`, handle this expected status before continuing to the watch.

```sh
printf 'maintenance window\n' > "$work/build/notice.txt"
./pathquill check --recording "$work/session" \
  --root "app=$work/build" --root "art=$work/assets" \
  --chunk-entries 2048 --stream-steps --delta-output "$work/downtime.delta"
mkdir -m 700 "$work/continuation"
./pathquill watch --recording "$work/session" \
  --root "app=$work/build" --root "art=$work/assets" \
  --record-steps "$work/continuation" --debounce-ms 0 --scans 1
./pathquill verify --recording "$work/continuation"
make -s demo-live-recording
```

The check returns 1 for the new notice. Its saved delta starts at the final state of the original session. The resumed watch writes a separate `base.pq` with that same state, then records the notice on its own scan 1. It leaves the input directory intact. Once startup completes, later polls no longer need the original session. Keep all new outputs outside the input recording and the live roots.

The demo verifies that a release edit already in the first session stays silent, an ignored cache remains excluded and the standalone continuation still verifies after the first recording is gone. Run `make -s bench-live-recording` for a [batched check from a dense recording](performance.md#checking-a-dense-recording).

### Measure work and reduce repeat reads

```sh
./pathquill watch --root "app=$work/build" --scans 5 --interval-ms 100 \
  --stats --hash-cache --rehash-every 3 2> "$work/scans.ndjson"
```

`--stats` adds one scan record per successful observation to **stderr**. It works with `snapshot`, `compare`, `check` and `watch` and leaves stdout and snapshot bytes untouched. On watch, the first metrics row is the ready signal. A scan with no matches still emits a row. If requested metrics cannot be written, the command returns 2 and skips any pending snapshot or checkpoint publication. On errors, stderr can also contain a diagnostic, so inspect the exit status.

`--hash-cache` is an opt-in watch optimization for ordinary local filesystems with reliable high-resolution timestamps. Each launch, including a resumed watch, begins with full reads. A selected file can reuse its last digest only if the same root label and path were present on the preceding successful poll, and device, inode, mode, size, nanosecond modification time and change time all agree. The file is still opened safely for read access and checked again. Failed scan attempts do not advance the cache. The cache exists in process memory only and costs extra memory per selected file.

Metadata can be stale or too coarse to reveal some edits. Use the default full reads for strict content comparisons. With caching enabled, Pathquill forces a full read every 60 intervals. `--rehash-every N` changes that cadence. The example hashes everything on scans 1 and 4 and can reuse matching digests in between. A forced read can recover a persistent edit missed by metadata, but a transient edit that disappears before a full read might never be seen.

## Reuse filter profiles

`--filters-from FILE` reads a saved snapshot or an editable JSON profile. It loads only the include and exclude patterns. Each live scan still needs explicit root bindings. To create a portable file, export the original filters from a snapshot.

```sh
./pathquill inspect --filters "$work/after.ndjson" --output "$work/filters.json"
./pathquill snapshot --root "relocated=$work/build" --filters-from "$work/filters.json" \
  --output "$work/relocated.ndjson"
./pathquill inspect --filters-from "$work/after.ndjson" --summary "$work/relocated.ndjson"
```

A hand-edited profile can look like this.

```json
{
  "schema": "pathquill.filters.v1",
  "include": ["**/*.md", "src/**"],
  "exclude": ["**/private", "**/*.tmp"]
}
```

- `snapshot`, `compare` and a fresh `watch` use imported patterns for capture. Use a profile or inline `--include` and `--exclude` flags. A resumed watch uses the saved policy from `--from` or `--recording` and refuses new capture filters. Both `compare` and `watch` accept independent report options such as `--only` and `--omit`.
- `inspect`, `links`, `duplicates`, `growth`, `diff`, `check` and `history` use the profile for report selection. The two lists act like `--only` and `--omit`. You can also use `--label`. Mixing inline path globs with an import is an error.
- `inspect --filters` exports the entire original capture policy, with no root bindings or entry rows. Literal globs might reveal names. The exported JSON is editable and has no checksum. Store it with appropriate permissions.
- Specify one regular file without symlink components. Snapshot imports validate every record before live work begins. A fresh watch reads its profile once on startup. There is no automatic configuration discovery.

`make -s demo-profiles` removes the input tree after capture, exports its rules, applies them under a new label and verifies a saved report.

## Filter rules

Patterns are quoted, case sensitive, anchored at **each** root and evaluated against raw relative path bytes. Dotfiles participate normally. Use UTF-8 patterns with forward slash separators. Pass an option-like value with an equals sign, such as `--exclude=--stats`. Use `--` before a positional filename beginning with a dash.

| Pattern | Meaning |
| --- | --- |
| `*.txt` | Text files or directories directly below the root |
| `**/*.txt` | Names ending in .txt at any depth |
| `src/**/test?.cc` | Exactly one byte after test, at any depth below src |
| `cache/**` | The cache directory and all descendants |
| `**/.git` | Any path component named .git at the end of the candidate |

Within a component, `*` consumes zero or more bytes and `?` one byte. A whole `**` component consumes zero or more components. All other bytes are literal, including brackets and backslashes. Empty components, `.`, `..` and embedded `**` are errors. Include patterns form a union. With no includes, everything is selected. Exclusions win and prune matching subtrees. A nonmatching parent may still have included descendants. Pathquill skips descending into a directory only when no include can match a child or an exclusion prunes the directory. Pattern order and duplicates do not affect snapshot bytes. Compatibility still requires the same saved rule strings. For example, `src/**` and `src/**/**` select the same paths but produce different policies. Use `--filters-from BEFORE` on the next capture to reuse the original spellings.

### Preview a capture policy

Run `explain` on normalized, root-relative names. These names are hypothetical, so you can check a policy before a directory exists. The command opens only a filter source you explicitly provide. Passing a snapshot validates the entire file, then uses its patterns. A selection result makes no claim that the name was present in that snapshot.

```sh
./pathquill explain --include 'src/**/*.txt' --exclude '**/drafts' \
  src src/doc.txt src/drafts/idea.txt tests/data.txt
./pathquill explain --filters-from "$work/before.ndjson" config.txt output.tmp
make -s demo-explain
```

| Candidate | Decision | Reason |
| --- | --- | --- |
| `src` | `unmatched` | The directory itself misses the include, but a child may match |
| `src/doc.txt` | `selected` | It matches `src/**/*.txt` |
| `src/drafts/idea.txt` | `excluded` | The exclusion blocks `src/drafts` |
| `tests/data.txt` | `pruned` | No descendant of `tests` can match the include |

`descend` predicts whether the scanner would enter the candidate **if it were a directory**. Future child exclusions can still block individual entries. The command preserves argument order and duplicates. Use `--` before flag-like names and `--check` to return 1 if any name would be omitted. Invalid paths or rules return 2 before the first result. The demo compares seven predictions to an actual generated capture and then repeats them using just the saved policy.

## Boundaries and trade-offs

- Root paths and saved input paths must have no symbolic components. The scanner uses Linux descriptor-relative lookups, refuses nested mount crossings and records symlinks without following them. Broken links and loops are valid entries. The initial directory identities stay pinned during a watch. A missing or replaced root stops the command with an error.
- A scan checks identity, mode, size, change time and modification time around reads. It allows three attempts by default. A watch can opt into extra retries for busy trees. This is a filesystem walk, so simultaneously changing files can still yield a mixed point in time. Use a quiescent tree or a filesystem snapshot for an atomic baseline.
- Entries compare type, permission bits, file size and SHA-256, or the raw link target. Timestamp-only touches are quiet. Owners, ACLs, extended attributes, device numbers and hard-link topology are outside this schema. Hard-linked files appear once per name. FIFOs, sockets and devices carry type and mode only.
- Traversal supports up to 512 subdirectory levels, subject to process descriptor limits. By default live scans and active watch state are held in memory. `snapshot`, `compare` and `check` can spill sorted batches to disk with `--chunk-entries`. See the large-inventory limits below. Paths must use components of at most 255 bytes. This tool is intended for ordinary local filesystems.
- Keep output off-tree. Pathquill compares the device and inode of regular stdout and stderr files against opened snapshots, profiles, deltas and files encountered during a live scan. As the parser recognizes each saved filename, it checks for collisions with a regular stderr file, including existing destinations. That includes hard links. A detected collision returns 2. If stderr points to a protected file, the program exits silently to avoid appending a diagnostic. A symlink in a saved path can also force silent failure when stderr is a regular file, since following the link to rule out an alias would violate the lookup policy.
- These checks cannot undo shell truncation, protect paths hidden by exclusions or cover errors before an input is identified. Direct logs and streams to separate files. Use `--output` for placement checks independent of the filters.
- Snapshots are integrity checked, with no signature or access control. Preserve the original bytes and store them appropriately. [The format reference](format.md) describes exact serialization and non-UTF-8 names.

## Verification and timing

`make test` runs a direct glob oracle, 10,000 simulated debounce observations, Python-generated multi-root fixture comparisons, black-box release checks and live watch integration tests. Reproduce a differential case with `python3 tests/oracle.py ./pathquill 0xc0ffee`. The suite uses only temporary fixtures.

`verify`, `diff` and `delta` process sorted manifests one row at a time. Verification keeps the filter policy, the previous path and the possible parent directory lengths. Summaries retain counts per label. Detailed diffs and deltas on stdout retain their changed rows until both files pass their final checksums. A corrupt last record therefore produces no partial diff. When most paths change, memory use grows with the output. Ordinary live `check` and standard-output `replay` retain full inventories. A live check saving an observation can opt into `--chunk-entries` to process sorted batches.

For a dense rewrite, `diff --output NEW` streams ordinary detail rows into private staging as the merge runs. With move pairing, use `--chunk-entries N` to bound the rows kept in memory. For `delta --output NEW` the first 1 MiB of operation data fits a single-pass buffer. When the limit is exceeded, the writer releases that buffer and makes two more validated passes on the same open files. One computes the checksum and one writes the result. This bounds the changed-row memory in exchange for extra input reads. `make -s bench-dense` checks both file outputs with 200,000 changed files under a 48 MiB child address-space cap.

Without `--chunk-entries`, `diff --moves` stages matching additions and removals and checks possible pairs against all captured file entries. It rereads the same open manifests if a pair needs confirmation, validating both checksums again before releasing output. No candidate means no second pass. `--summary --moves` keeps regular-file addition and removal candidates alongside its counters. A dense rewrite or mass rename can still need substantial memory.

`make -s bench-moves` compares 200,000 unique file entries with one rename in three ways. On the reference workload, peak resident memory dropped from 157,924 KiB in 1.11 to 12,544 KiB in 1.12. All three output streams matched byte for byte.

`make -s bench-large` verifies, diffs, summarizes and creates a delta for two synthetic 200,000-entry snapshots under a 48 MiB child address-space limit. One final-row change exercises both inputs to EOF. The two input files total 61,600,342 bytes. The workload also checks inventory totals and the ten largest files, including ties. A seventh query sorts all 200,000 tied file sizes into a saved report using batches of 2,048. [Performance measurements](performance.md) cover the workloads and limits of each benchmark.

## Install the CLI and manual

Running `./pathquill` directly is sufficient. To copy it together with its manual, use `make install PREFIX="$HOME/.local/pathquill"` in the project folder. Choose a writable prefix, preferably a new directory. Both the executable and manual names must be free. The installer leaves your shell configuration unchanged.

These commands exercise the installer directly using the temporary project from [Record and compare](#record-and-compare). The installed CLI validates the saved inventory while running independently of the source tree.

```sh
python3 -I -S -B tools/install.py --prefix "$work/local"
"$work/local/bin/pathquill" --version
"$work/local/bin/pathquill" verify "$work/after.ndjson"
```

| Path below the prefix | Mode | Use |
| --- | --- | --- |
| `bin/pathquill` | `0755` | Native CLI using the system C++ runtime and OpenSSL libcrypto |
| `share/man/man1/pathquill.1` | `0644` | Local reference for the 17 commands, filters, statuses and examples |

With a man reader installed, run `man -l "$work/local/share/man/man1/pathquill.1"`. Built-in help is always available through `pathquill help COMMAND`.

For package staging, supply `DESTDIR` as well. For example, `make install PREFIX=/usr/local DESTDIR="$work/package"` puts both files under `$work/package/usr/local`. The direct installer takes the same values via `--prefix` and `--destdir`. Both paths must be absolute, with no symbolic links or `..` components.

The installer opens the local build and manual as regular files, checks both destinations, prepares both copies, then publishes the manual followed by the executable. Each file appears atomically using a hard link on its own filesystem. A late failure can leave the first file installed. The diagnostic lists names already published. Empty directories may remain. Use a trusted parent directory. An existing name is always refused, even if its contents are identical. For an upgrade, choose a fresh versioned prefix.

## Build a source archive

`make dist` creates a mode `0600` source ZIP in `dist/`. It packages only paths listed in `tools/release-files.txt`, checks each member, extracts to a fresh directory, builds the native entry point, runs the tests and demos, then checks that the tested tree repacks to identical bytes. An existing identical archive with the same private mode can be reused. A different file at the same destination is never overwritten.

The verifier prints the native executable’s SHA-256 and checks that the binary stays unchanged through testing. This identifies the local build. Compiler versions, flags and platforms can produce different executables. A fresh extraction uses `-O2` by default. For a debug build, set `CXXFLAGS="-O0 -g3"` when invoking Make in a separate fresh extraction.

Use `python3 tools/release.py --verify --bench` to include all benchmark fixtures in this check or `python3 tools/release.py --output-dir DIR` to package only. Adding a new source file requires adding its path to the sorted release list. Packaging stays local. It has no upload, repository or deployment step.
