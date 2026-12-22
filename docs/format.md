# Pathquill NDJSON v1

Each record is a UTF-8 JSON object terminated by one LF, including the last record. There is no BOM or blank line. Split on byte 0x0a. Some filenames contain Unicode line separators. No whitespace appears between fields. Numeric fields use decimal integers. Modes are four-digit octal strings including set-id and sticky bits.

## Private query files

`--output NEW` on `inspect`, `growth`, `links`, `verify` and `explain` changes only the destination. Field order, row order, final LF and exit codes stay the same. A detail query with zero rows produces an empty file. A valid receipt covers the same inputs or recording prefix as the stdout query. It is an observation, without a signature. When verifying a recording, save the receipt outside that directory.

No saved result is published before validation finishes. Private `inspect` detail can write each match to staging as it arrives. Saved `links` detail can resolve a label as soon as its last entry is available. Input corruption in a later label invalidates that entire report.

## Snapshots

The first line contains these keys in order.

| Key | Type and semantics |
| --- | --- |
| schema | `pathquill.snapshot.v1` |
| roots | Nonempty sorted array of distinct ASCII root labels |
| include | Sorted, deduplicated UTF-8 pattern strings |
| exclude | Sorted, deduplicated UTF-8 pattern strings |
| entries | Number of following records |
| sha256 | Lowercase SHA-256 of the unsealed header and records |

To reproduce the checksum, remove the final `,"sha256":"…"` member from the first line, preserve its closing brace and LF, and hash the resulting header followed by every body line including its LF. The header is covered so altered filters are detectable. This checksum detects accidental edits and incomplete files. Anyone who can replace the file can also compute a new checksum.

All entries are sorted by the pair of unsigned byte strings `(root, path)`. No locale folding or Unicode normalization occurs. Relative paths never start with a slash and never contain empty components, a single dot or a double dot. A selected parent must appear as a directory before its descendants. Filtered-out directories can be absent.

Each entry begins with `root` and `path`. Metadata then follows in this order.

| Kind | Fields |
| --- | --- |
| file | kind, mode, size in bytes, sha256 in lowercase hexadecimal |
| symlink | kind, mode, target containing the link text verbatim |
| dir, fifo, socket, block, char | kind, mode |

Strings use normal JSON escaping for quote, backslash, tab, line feed, carriage return, backspace and form feed. Other control bytes below 0x20 are escaped with lowercase `\u00xx`. NUL is forbidden. If the raw bytes of a path or target are invalid UTF-8, its field is null and an immediately following `path_hex` or `target_hex` string stores **all** the raw bytes in lowercase hex. A valid UTF-8 name always uses the string representation.

The reader accepts this canonical encoding only. It rejects reordering, duplicate or unknown fields, noncanonical escape sequences, malformed digests, mismatched record counts, invalid hierarchies, and records outside the stated policy. The header limit is 16 MiB. The per-entry limit is 2 MiB. The reader does not dereference stored symlink targets or turn names from a snapshot into filesystem reads.

`snapshot --chunk-entries N --output NEW` uses the same header, entry rows and digest calculation. Batch boundaries, temporary-file names, worker counts and scan limits are absent from the wire format. A reattempt starts with an empty inventory.

`compose` emits a regular `pathquill.snapshot.v1` document. All donors must have identical canonical include and exclude arrays. Label selection refers to original names before simultaneous renaming. Empty selected roots are preserved. The output header lists final labels in byte order and counts the retained entries. Each output row replaces only the `root` value. The writer calculates a new checksum over the final header and rows. The command adds no provenance, placement or timestamp fields. Donor order does not affect a successful result.

## Portable filter profiles

A standalone `pathquill.filters.v1` profile is one UTF-8 JSON object of at most 16 MiB including whitespace. It must contain exactly `schema`, `include` and `exclude`. The last two fields are arrays of glob strings. Hand-edited input can use standard JSON whitespace, reordered fields, duplicate patterns and JSON Unicode escapes. Duplicate fields, trailing objects, NUL, malformed UTF-8, unpaired surrogate code units and invalid patterns fail. Empty arrays are permitted. A final LF is optional on import.

```json
{"schema":"pathquill.filters.v1","include":["**/*.md"],"exclude":["**/private"]}
```

`inspect --filters` emits one compact record in this field order with sorted, deduplicated lists and a final LF. An imported snapshot retains its normal record limits and checksum requirements. One open data descriptor serves the entire read. With stderr redirected to a regular file, a metadata probe of named input paths also protects later inputs from diagnostics. No label, directory binding or saved entry is used to derive an input directory.

## Capture explanations

`explain` emits one `pathquill.explain.v1` row per candidate in input order. Each normalized name has at most 513 components of up to 255 bytes. Empty names, absolute paths, repeated or trailing separators, `.` and `..` components fail the complete request. `path` and `blocked_at` use the ordinary raw-path encoding, including `_hex` when applicable.

```json
{"schema":"pathquill.explain.v1","path":"src/drafts/idea.txt","decision":"excluded","include_pattern":null,"blocked_at":"src/drafts","exclude_pattern":"**/drafts","descend":false}
```

Each prefix is tested in traversal order. An exclusion sets `decision` to `excluded`, `blocked_at` to that prefix and `exclude_pattern` to the first matching rule in canonical pattern order. An ancestor with no possible matching descendant yields `pruned` with that ancestor in `blocked_at`. Both outcomes have `descend` false. When no prefix blocks traversal, `decision` is `selected` or `unmatched`. `include_pattern` names the first matching rule when there is one. Unrestricted selection leaves it null.

`descend` uses the same conservative include-prefix test as a live walk. It assumes the candidate is a directory and makes no assertion about object type, permissions, mount boundaries, actual descendants or later exclusions. A null `blocked_at` without hex means no blocking prefix.

## Inventory queries

Each `inspect` detail row has `schema` set to `pathquill.entry.v1` followed by the canonical fields from a snapshot entry, including the same raw-byte escapes. Reports use root and path order unless `--largest` requests descending file size across selected roots. Ties preserve root and byte-path order. These rows are for reporting and carry no snapshot header.

Without `--depth`, `inspect --summary` emits one `pathquill.inventory.v1` record per selected label in label order. `entries` counts matching paths and equals the sum of the seven kind counts. `bytes` sums logical regular-file lengths per path. Hard links and equal contents count separately. A sum above 2⁶⁴ − 1 fails before any output.

```json
{"schema":"pathquill.inventory.v1","root":"assets","entries":4,"files":4,"dirs":0,"symlinks":0,"fifos":0,"sockets":0,"blocks":0,"chars":0,"bytes":70144}
```

`inspect --check` returns 1 if at least one entry passed selection and 0 otherwise. Quiet summary rows remain visible. The check works for any entry kind and all listing destinations. It is unavailable for filter export.

`inspect` and `duplicates` accept repeated `--sha256 HEX` values. Each must contain exactly 64 ASCII hexadecimal digits. The command normalizes the values to lowercase and matches regular files whose stored digest belongs to the resulting set. Duplicate values add no weight. The restriction intersects the other filters before ranking or grouping. A file digest is independent of the inventory header digest. The wire encoding of both remains lowercase.

All inventory queries validate every row, including omitted labels and paths. No rows are released until the checksum passes. Empty detail selections produce zero lines and status 0.

### Directory sizes

`inspect --summary --depth N` emits one `pathquill.footprint.v1` row per nonempty group. The location uses up to N parent components with `.` denoting the root group. Each entry, including a directory, belongs to its parent group. The normal raw path encoding applies. `depth` is the requested value from 0 through 512.

```json
{"schema":"pathquill.footprint.v1","root":"app","path":"assets","depth":1,"entries":3,"files":2,"dirs":1,"symlinks":0,"fifos":0,"sockets":0,"blocks":0,"chars":0,"bytes":65536}
```

Kind counts and byte totals have the same meaning as in an inventory summary. A byte sum above 2⁶⁴ − 1 in any selected group fails the entire query, even if a ranking would omit it. Empty selections emit no records. Order by label then raw group path, including the literal dot, or use `--largest N` for descending bytes with the same tie breaker. The rank limit counts groups.

## Directory growth

`growth BEFORE AFTER` emits `pathquill.growth.v1` rows only for groups whose logical byte totals differ. For a selected regular-file path, take at most the requested `depth` components of its parent. Use `.` when the result is empty. The group key is the label and this relative directory path. Sparse parents work even if the directory entry itself is absent. The normal raw path encoding applies.

```json
{"schema":"pathquill.growth.v1","root":"build","path":"data","depth":1,"files_before":2,"files_after":3,"bytes_before":2048,"bytes_after":7168,"bytes_delta":5120}
```

`depth` is the requested limit (0 to 512, default 1). Counts and bytes on each side include unchanged selected regular files and each hard-link path. A file replaced by another kind counts on the original side only. The signed decimal `bytes_delta` is `bytes_after` minus `bytes_before`. A selected group total above 2⁶⁴ − 1 on either side fails the entire command, even for a group that would be filtered from the report. Separate group totals have independent limits.

`--min-bytes` accepts absolute changes from 1 through 2⁶⁴ − 1 inclusive. `--direction` restricts output to `increase` or `decrease`. The default is both. `--largest` takes 1 to 1,000,000 and orders results by descending absolute change. Ties and unranked reports sort by label then raw path, including the literal dot for the root group. Both inputs must pass validation before any rows appear.

`growth`, `inspect --summary --depth N` and `inspect --largest` accept `--chunk-entries N` with `--output NEW`. Batch boundaries have no effect on grouping, sort order or serialization. Growth batches contain completed groups that passed filtering. Inventory batches contain matching regular files or completed directory groups. Sorting uses full unsigned magnitudes or sizes and the original label and raw path. Private sort keys never appear in the NDJSON.

## Duplicate file groups

`duplicates` emits one `pathquill.duplicate.v1` record per matching path in root and raw path order. Group by the pair `size` and `sha256`. Each member has the same `copies` count. `root`, `path` and optional `path_hex` follow the usual location encoding. Only selected regular files within the inclusive size bounds contribute.

```json
{"schema":"pathquill.duplicate.v1","root":"linux","path":"alias.txt","size":8192,"sha256":"fff3c53e4f1a12e5d3a7d5320097f37f3c6bb58969f7ef3b4f9f5f53157093c9","copies":3}
```

`duplicates --summary` emits exactly one `pathquill.duplicates.v1` record across all selected labels. `files` and `bytes` include eligible singletons. `groups` counts distinct size and digest pairs with two or more paths. For a group of n paths of size s, the contributions to `duplicate_paths`, `extra_paths` and `extra_bytes` are n, n − 1 and (n − 1) × s. Hard links count as separate paths. Sums over 2⁶⁴ − 1 fail the summary before emission. Detail rows do not need a byte sum.

```json
{"schema":"pathquill.duplicates.v1","files":4,"bytes":24590,"groups":1,"duplicate_paths":3,"extra_paths":2,"extra_bytes":16384}
```

`duplicates --output NEW` preserves the detail and summary schemas, path ordering and exit status. Adding `--chunk-entries N` puts the grouping passes on private external storage. Eligibility is established before grouping across roots. Each path has the number of matching selected names across all batches. The program rereads the same verified inventory when collecting matching paths. Any failed validation prevents publication.

## Symbolic link audits

`links` emits `pathquill.link.v1` rows in source label and raw path order. The fields are `schema`, `root`, `path`, `target`, `status`, `hops`, `resolved_path` and `resolved_kind`. The three path-like fields use the snapshot raw-byte encoding, with a matching `_hex` key immediately after any invalid UTF-8 value. For an unresolved link, both result fields are null with no associated hex. The root resolves as `.` of kind `dir`.

```json
{"schema":"pathquill.link.v1","root":"release","path":"current","target":"releases/latest","status":"resolved","hops":2,"resolved_path":"releases/v2.txt","resolved_kind":"file"}
```

Each link target starts in its own containing directory. Evaluation follows components in order, including `.` and `..` after nested expansion. Repeated interior separators collapse. A final separator requires a directory. The first missing component is `missing` only when the original capture policy would record it under an established directory. Missing components beyond 255 bytes or 513 levels are `unrecorded`. An omitted ancestor of any captured entry is known to be a directory.

`hops` counts expansions including the source. Re-entry into an active expansion yields `cycle` before the hop counter advances. A completed link can be expanded again. Attempting expansion 41 otherwise yields `depth_limit` with 40 hops. An absolute target counts as one expansion even though it terminates evaluation.

`links --summary` emits one `pathquill.links.v1` row per selected root. The eight outcome counts sum to `links`. The example comes from `make -s demo-links`.

```json
{"schema":"pathquill.links.v1","root":"release","links":9,"resolved":2,"missing":1,"unrecorded":1,"absolute":1,"escape":1,"not_directory":1,"cycle":2,"depth_limit":0}
```

### Link outcomes and expansion steps

`--status NAME` takes a literal status or `unresolved`. Repeated values form a union. Resolution considers every available target in the selected root. Only matching sources contribute to detail, trace, summaries and `--check`. Summaries retain all eight fields and count every omitted status as zero.

With `--trace`, each reported `pathquill.link.v1` result is immediately preceded by exactly `hops` records of the form below. The first expansion is always the selected source.

```json
{"schema":"pathquill.link-step.v1","root":"app","path":"public/current","hop":2,"link":"aliases/stable","target":"candidate"}
```

`root` and `path` identify the source. `hop` starts at 1 and resets for each source. `link` is the root-relative name of the expanded symlink and `target` is its literal target. Each of `path`, `link` and `target` can independently use the null and hexadecimal representation. Completed expansions can repeat. A cycle detection or attempted 41st expansion emits no additional step. An absolute target is expanded once. A trace and a summary cannot be combined.

## Reporting scope

`--label`, `--only` and `--omit` apply to the output of `inspect`, `links`, `duplicates`, `growth`, `diff`, `compare`, `check`, `watch` and `history`. They leave the capture policy intact. Each requested label must appear in the saved header or the bindings of a fresh watch or direct comparison. Omitted ancestors suppress all descendants even in a sparse inventory. With no matches a detailed stream is empty. Per-label summaries include zero-count rows for selected labels except in `watch`, which emits only labels with matching settled events. The duplicate summary always uses one global row. Original history step numbers are preserved.

## Changes

Each difference is a single independent record, with no header. Keys appear as `schema` (`pathquill.change.v1`), optional `scan` for watch, `root`, `path`, optional `path_hex`, `event`, `before` and `after`. The two values have the metadata shape above, or null for an absent side.

| Event | Before | After |
| --- | --- | --- |
| added | null | present |
| removed | present | null |
| modified | present | same kind, different metadata |
| replaced | present | different kind |

By default a renamed file produces an addition and a removal. Changes are sorted by root and path within each poll. `scan` is one-based and resets at each launch. The earliest change is on scan 2 for a fresh watch or on scan 1 with `--from` and zero debounce. Checkpoints use the ordinary snapshot schema and carry no process state or timing data. An empty diff is zero bytes. The watch and diff streams have no final summary on stdout.

The optional `--kind` list matches any present endpoint of an event. A replacement can match either kind and contributes just once. An addition has only an after kind and a removal has only a before kind. Both ends of a move are regular files. Other filters apply independently. No entry or event schema changes.

In `watch`, `--event` accepts `added`, `removed`, `modified` and `replaced`. Selection and `--ignore-mode` apply after settlement. Suppressed changes advance the underlying state, so `before` can include a settled change absent from stdout. `--until-change` preserves every selected row with the first matching `scan` number. `--check` changes only the final status. There is no synthetic exit row. Metrics and checkpoints describe the full capture.

An optional `--max-delay-ms` publishes a still-changing path using its most recent complete observation. This uses the same change schema and the last settled value as `before`. An idle exit adds no synthetic event. Deadlines are local to one watch process and are absent from checkpoints.

`--event`, `--kind` and `--ignore-mode` select rows from `diff`, `compare` and `check` without adding fields. Move pairing runs before event selection, using all captured names for uniqueness. Event totals reflect the resulting rows. Regular-file counts and byte totals are computed from path selection alone. A mode-only change has the same kind, size, file digest or link target, with different permission bits.

### File reports

`compare` emits the same rows as `diff` on a pair of matching captures. Left supplies `before` and right supplies `after`. Root bindings, scan times and temporary locations stay out of the report.

`diff --output NEW` or `compare --output NEW` uses the same serialization and ordering as the corresponding standard-output command. A private file receives either the selected change records or one summary per selected label. An empty detail report consists of zero bytes. A summary with zero changes can still contain records. `--check` reports findings independently of byte count. The destination appears only after full input validation and successful staging.

`compare --chunk-entries N --output NEW` preserves the same wire format and statuses. Each temporary inventory uses the ordinary snapshot schema. The merge validates both, including any repeated reads for move inference. No temporary inventory name or batch boundary appears in the report.

### Optional move pairing

With `--moves`, a paired change uses `event` set to `moved`. Its destination is in `path`. The event field is followed by `from_path`, optional `from_path_hex`, and `basis` set to `unique-file-content`. Both metadata objects are present. Sorting uses the destination. Pairing requires a unique regular-file digest and size in each complete captured inventory for that label, an unused destination in the previous inventory and an absent source in the new one. Both names must pass the report selection. When exactly one matches, only the selected addition or removal is emitted.

With `--chunk-entries N` the same move rules apply across batches. Every regular-file occurrence in both captured inventories contributes to the uniqueness test. Occupied names and hidden copies can invalidate a pair. Only selected additions and removals qualify as endpoints. Each pair suppresses the source. Event filters then determine whether to emit the move at the destination. Both inventory checksums and all private runs must validate before publication. No sort key or temporary path appears in the output.

### Summary records

With `--summary` the schema is `pathquill.summary.v1`. For `diff`, `compare` and `check`, one row per selected label is emitted in byte order. `changes` sums `added`, `removed`, `modified`, `replaced` and `moved`. The latter is zero unless move pairing is enabled. `files_before`, `files_after`, `bytes_before`, `bytes_after` and `bytes_delta` describe all selected regular-file paths, including unchanged names. Each hard link counts as a separate path. Byte totals are unsigned 64-bit integers with overflow checked before output. The delta is a signed decimal integer equal to after minus before. Use a JSON reader that preserves large integers.

```json
{"schema":"pathquill.summary.v1","root":"build","changes":3,"added":0,"removed":0,"modified":1,"replaced":1,"moved":1,"files_before":2,"files_after":2,"bytes_before":10,"bytes_after":10,"bytes_delta":0}
```

A `watch --summary` row adds `scan` immediately after `schema`. The watch publishes one row for each selected root with at least one accepted settled event on that poll, in label order. The `moved` count is always zero. A rename can contribute an addition and a removal on the same or different polls.

```json
{"schema":"pathquill.summary.v1","scan":1,"root":"docs","changes":1,"added":0,"removed":0,"modified":1,"replaced":0,"moved":0,"files_before":2,"files_after":3,"bytes_before":12,"bytes_after":20,"bytes_delta":8}
```

The two sides of a watch summary describe the selected settled state immediately before and after that batch. They exclude pending values. File counts and sizes advance for changes hidden by event or mode selection, even on a poll with no output. Reports can therefore skip scans and their starting totals can differ from the previous visible row. The command checks all affected totals for overflow before emitting the first row of that poll. There is no final aggregate or heartbeat.

## Verification

A successful `verify SNAPSHOT` emits one record, for example `{"schema":"pathquill.verify.v1","valid":true,"entries":3}`. A failed verification returns 2 and emits a diagnostic when stderr is safe and writable. It opens only the named manifest file. It does not check that the tree still matches. Use `check` with explicit roots for a live comparison.

## Live scan limits

`--limit-entries`, `--limit-bytes` and `--limit-file-bytes` govern an individual live attempt. A successful scan produces the same records and checksums with or without these options. No limit field is stored in the manifest. A rejected attempt produces no successful poll row. A later resume must supply any desired limits again.

## Scan metrics on stderr

Successful scans with `--stats` emit `pathquill.scan.v1` on stderr. The first metrics record replaces the watch ready message. `compare` waits for both successful walks before emitting scan 1 for left and scan 2 for right. No metrics enter snapshots, checkpoints, diffs or event data.

| Field | Meaning |
| --- | --- |
| scan | One-based live observation number |
| roots | Explicit root bindings |
| entries | All selected entry rows |
| files | Selected regular-file paths, counting hard-linked paths separately |
| hashed_files, bytes_hashed | Regular paths and bytes actually read for hashing |
| cache_hits | Times the immediately preceding successful scan supplied a reused digest |
| directories | Directories enumerated, including roots and unselected ancestors |
| pruned_dirs | Directories skipped because no include can match a descendant |
| excluded | Paths matching an exclusion before inspection, excluding unseen descendants |
| retries | Failed unstable attempts before the successful pass, including any opted-in watch retries |
| elapsed_us | Monotonic microseconds for the scan and retries, excluding final output and sleep between polls |

Work counters describe the successful attempt only. `files` equals `hashed_files + cache_hits`. Timing is deliberately separate from deterministic output. Watch timers use the instant the scan completes, before the metrics write. Delays flushing a metrics record can affect the next scan without changing the recorded observation time. With the cache enabled, a forced read at intervals of N occurs on polls 1, 1 + N, 1 + 2N and so on.

For `--chunk-entries`, the scan includes batch serialization and merges. In `snapshot` and `check`, the final readback, hierarchy check, checksum calculation and publication happen after the metrics row. `compare --chunk-entries` defers both metrics rows until the private report is staged and both temporary inventories have passed all checks. The counters describe the successful live walk and exclude temporary I/O. Verify the process exit status before using a saved output.

A successful poll with `retries` greater than 2 used extended watch recovery. Its file and byte counters cover the final successful attempt. `elapsed_us` includes all failed attempts and retry pauses. An exhausted or interrupted recovery produces no metrics row for that incomplete poll.

## Live baselines from ordered deltas

`check BASE --step A --step B` and `watch --from BASE --step A --step B` start from the same metadata as `replay BASE A B`. The input order is preserved, including repeated identity deltas. Every intermediate state must pass hierarchy, count, checksum and size checks. A broken chain emits no watch readiness, scan metrics or change records and produces no saved file.

With steps, `--delta-output NEW` uses the verified target digest of the last supplied step as its base. `--checkpoint NEW` stores a complete ordinary snapshot. Live scan numbering starts at 1 independently of the chain length. The capture policy and all original labels remain in effect.

`check --recording DIR` and `watch --recording DIR` read the base and sorted recording steps as a single starting inventory. A quiet recording starts at the base alone. These commands require explicit root bindings and reject additional starting files. Saved deltas are relative to the final verified state. A resumed watch recording is self-contained. Its base equals that starting inventory and its scan numbers start at 1. The prior recording is no longer needed by the watch after successful startup.

## Live check output

`check --checkpoint NEW` serializes the complete current inventory using the snapshot schema. `check --delta-output NEW` writes the same bytes as an offline `delta` between the last verified baseline and the current inventory. The full capture policy and all labels are retained. Neither option changes the ordinary stdout schema, including when a report selection hides changes.

`check --chunk-entries N` requires one of the two saved results. It validates the entire baseline, captures a full inventory in batches and stages every selected report byte privately before delivery. The saved result uses the same scan as the report. A failure to flush stdout prevents publication. A late failure can leave a partial stream, so consume results only after exit status 0 or 1. Batch size and scratch metadata never appear in the output.

## Debounce metrics

`watch --debounce-stats` emits `pathquill.debounce.v1` on stderr in place of the ready message. When both metrics options are active, `pathquill.scan.v1` precedes the matching debounce row. Each successful fresh watch starts with all counters zero at scan 1. A resumed watch immediately compares its first observation with the verified baseline.

```json
{"schema":"pathquill.debounce.v1","scan":2,"started":0,"updated":1,"canceled":1,"pending":0,"settled":4,"forced":4,"selected":2}
```

Counters are per poll, unsigned and measured in paths. A new departure from the last settled value increments `started`, including immediate settlements. Changing a prior candidate to a different unsettled value increments `updated`, even if it settles immediately. Returning to the settled value increments `canceled`. Retrying a scan without a value change never increments `updated`.

Across successful polls, previous `pending` plus `started` equals `canceled` plus current `pending` plus `settled`. The `forced` subset counts settlements where the quiet period had yet to elapse. The `selected` subset counts eligible individual paths after all report filters, including paths combined into one summary. Other counters cover all captured labels and entry kinds.

The counters describe an accepted observation before reporting its events. Failed scans and capacity rejections produce no debounce row. Failure to write the row prevents reporting or saving that poll. When resuming into a new recording, the already verified baseline can remain. A later save failure can also leave complete metrics rows on stderr.

## Watch stop limits

Neither `--duration-ms` nor `--max-events` adds fields to the stream. The event count is a positive unsigned 64-bit threshold. Each selected event contributes once. In summary mode sum `changes` across the emitted rows. A watch finishes the whole poll that reaches or exceeds the threshold. Selecting a duration stops new polls once that much monotonic time has passed since the first live observation. There is no additional scan or synthetic event at the deadline. Exit status and final save rules apply as usual.

With `--wait-settled` the event threshold is remembered across polls. The watch exits on the first fully settled observation at or after that threshold. Without a threshold, this option requires a saved baseline and takes effect on scan 1. Other stop conditions remain independent. The pending count includes changes hidden by report filters. There is no synthetic final event or extra poll after an independent stop.

`--limit-pending N` and `--limit-settled N` accept unsigned 64-bit counts, including zero. After classifying each departure from the last settled value, the watcher reserves a slot in either the next pending set or the current settled batch. Returning to the settled value cancels a pending path and takes no slot. A changed value still waiting consumes one slot. Pending and newly settled counts are disjoint.

Exceeding either limit rejects that entire poll before applying either set. This exits 2 regardless of earlier findings. No event, summary or recording step from that poll is published. Any final checkpoint or delta is withheld. The completed scan can still have a `pathquill.scan.v1` metrics record. A fresh initial baseline consumes neither allowance. A resumed first observation counts all changes, including those hidden by report selection.

## Watch output files

`watch --from BASE --delta-output NEW` writes the same `pathquill.delta.v1` bytes as a comparison between the last verified baseline and the final settled snapshot. It preserves the complete capture policy. The saved endpoint includes settled changes hidden by report filters and uses the same observations as the watch, subject to any enabled hash cache. A file that returns to its original metadata contributes no operation, even when the watch reported the intermediate activity.

Both `--checkpoint` and `--delta-output` require a settled state and a successfully flushed report. The flags are mutually exclusive. Of those two flags, only `--checkpoint` works without `--from`. The base digest is fixed when the starting inventory has been fully validated. The writer never reopens its path or consults the live trees to reconstruct file metadata.

### Recorded watch sessions

`--record-steps DIR` creates `base.pq` in snapshot format and zero or more deltas named `step-` followed by a 20-digit decimal scan number and `.delta`. Numbers are positive and increasing. A fresh watch saves scan 1 as the baseline. A resumed watch saves the last verified state as its baseline. Its first step may be scan 1. The filenames carry poll numbers independently of the ordinal step numbers in a history report.

A step connects the previous saved inventory to a complete, fully settled observation. It includes changes hidden by the output selection, leaves out reverted operations and is skipped entirely when its endpoint equals the last saved inventory. Quiet and pending scans can both leave gaps. A final pending state returns 2 with the completed prefix intact.

The startup message must flush before the baseline is published. Each later report must flush before the corresponding step is published. The writer pins the recording directory, rechecks placement outside the roots and refuses to replace an existing filename. Each file uses mode `0600`. There is no final marker or chain-length assertion. A valid prefix can still be missing its original tail.

### Reading recorded sessions

`--recording DIR` accepts one `base.pq` and zero or more step files. A step name uses exactly 20 ASCII digits for a positive unsigned 64-bit scan number. Sort by the encoded scan number. Gaps are allowed. Each member must be a regular file, and extra entries are errors. The command checks every intermediate inventory using the same rules as an explicit chain. The recording reader indexes the directory once, pins it, and checks its members again before publication.

`--through-scan N` keeps `base.pq` and exactly those numbered step files with scan values less than or equal to N. N can be any unsigned 64-bit decimal, including zero. The scan number is independent of the ordinal in the selected chain. The last included step determines the receipt, replay target, history endpoint and resumed baseline. A cutoff before the first step has the same results as a base-only recording. The wire schemas are unchanged.

Cutoff verification checks the contents of selected members only. Directory membership, file types, modification stamps and output aliases are checked for every member. A skipped suffix with damaged contents can coexist with a verified prefix. A later malformed name or symlink prevents any result.

A base-only recording verifies with `pathquill.chain.v1`, `deltas` equal to 0 and equal endpoint digests. Replay yields the initial inventory. Compaction yields a sealed zero-operation delta. A history summary has one observation and zero changes per selected root. History step numbers are one-based positions in the reported portion of the sorted delta list.

### Recorded storage reports

`growth --recording DIR` uses the same two states, bounds and prefix validation as [recorded comparisons](#recorded-comparisons). The counts include unchanged files in each selected bucket. A bucket with zero overall size difference produces no row, even after a content change.

`duplicates --recording DIR` examines the inventory through the upper bound. It accepts `--through-scan` and rejects `--after-scan`. All eligible paths across the selected labels can contribute to the same group. Each grouping pass verifies the selected prefix again. The schemas, row ordering, thresholds and exit codes match the corresponding queries on saved inventories.

### Recorded comparisons

`diff --recording DIR --after-scan A --through-scan B` emits the exact records and status of `diff` on the inventories through A and B. A defaults to 0, B to the last selected scan. Both bounds accept unsigned 64-bit decimals and A cannot exceed an explicit B. The selected prefix for verification and seals includes the base and all steps through B. Even a comparison with equal endpoints must validate the prefix.

The two selected inventories determine file totals, modified and replaced events, and the uniqueness of inferred moves. Unchanged copies and unselected paths still count as move witnesses. A copy present only between the endpoints has no effect. The report has no extra scan fields. `--stream-steps` supports both summary and detail output with a recording.

### History windows

`history --after-scan A` requires `--recording`. The lower bound A is an unsigned 64-bit decimal. When an upper `--through-scan B` is supplied, A must be at most B. Use the last state through A as the initial observation, then report transitions with scan numbers greater than A up to and including B. Zero includes all transitions from the base. An interval with no steps has one observation and no changes.

The selected prefix for `--expect-seal` and validation includes all steps through B, even those at or before A. `first_step`, `last_step` and `step` are consecutive local ordinals starting at 1 in the window. `scan` remains the original recording scan. `snapshots` is one plus the number of transitions in the window, including identity steps. Endpoint classes, activity and `--check` consider the window only.

### Direct queries on recorded states

`inspect --recording DIR` and `links --recording DIR` report the endpoint of the selected prefix. The order, bytes and status equal a query on a reconstructed endpoint snapshot. No scan number is inserted into the result. The query visits unchanged entries, replacements and surviving additions in root and raw path order. It skips deleted and transient entries. Link targets resolve in the same selected state, including targets that have changed while a source link remained identical.

`--stream-steps` requires a recording for these queries. All selected operations, intermediate states and endpoint checksums must pass. The reader rechecks the recording before releasing stdout. Saved reports, including a batched inventory ranking and exported filters, are staged outside the session and rechecked before publication.

### Recording seals

`seal --recording DIR` fully validates the selected chain first. It writes one canonical `pathquill.recording-seal.v1` record with fields in this order.

| Field | Meaning |
| --- | --- |
| `schema` | `pathquill.recording-seal.v1` |
| `deltas` | Number of included step files, including identities |
| `last_scan` | Original scan number of the last included step, or `null` if none |
| `sha256` | Lowercase 64-digit SHA-256 digest of the transcript below |

Begin with the ASCII string `pathquill.recording-seal.v1` and one LF. Visit `base.pq` first and then each included step in increasing scan order. Append each ASCII basename, an LF and that file's exact first line including its final LF. The first line includes the member checksum. Hash this byte sequence without any additional separator. The containing directory, filesystem metadata and cutoff argument are absent. Different cutoffs selecting the same members produce identical bytes.

`--expect-seal FILE` requires this exact canonical line plus its terminating LF with no additional data. It checks the selected header transcript before ordinary verification. A matching transcript alone cannot detect a changed body with its original header. The normal checksum and chain validation still run. Validation of a recording with a cutoff covers only the selected prefix.

## Metadata deltas

A delta has a canonical header followed by sorted operations. The header fields in order are `schema` (`pathquill.delta.v1`), `base`, `target`, `changes`, `sha256`. Base and target are the respective snapshot header digests. The snapshots have identical root labels and filters. The checksum uses the same rule as a snapshot, hashing the header before adding its last member, then every LF-terminated operation. An unchanged transition contains only its header.

For `delta --output NEW` the writer buffers at most 1,048,576 bytes of encoded operation lines, including each LF and excluding the header. Above that threshold the initial pass counts operations, a second pass computes the checksum, and a third writes the private result. Each additional pass reuses the open descriptors and requires the originally verified snapshot digests. This changes neither output bytes nor the delta schema.

An operation starts with `root`, `path` and the optional `path_hex` as in the snapshot. The next field is `op`. A `drop` ends the record immediately. A `put` includes all fields of the resulting entry beginning with `kind`. There is at most one operation per path. A rename therefore has separate operations for the source and destination, with no inference.

```json
{"root":"build","path":"current","op":"put","kind":"dir","mode":"0755"}
{"root":"build","path":"obsolete.txt","op":"drop"}
```

Applying an operation only changes the in-memory inventory. Dropping an absent name and putting an identical entry are errors. Hierarchy validation occurs after all operations in a step, since a directory can precede its children in a removal. The final inventory must match the declared target digest. A chain fails as a whole when any step is invalid. The sealed header at each intermediate state must fit the snapshot size limit, even if its record count returns to a shorter value later.

`squash BASE DELTA...` verifies the whole chain before emitting a standard `pathquill.delta.v1` stream. It produces exactly the bytes that `delta` would produce from the initial and final snapshots. The operations preserve only endpoint differences. A name added and dropped, or a value changed and restored, contributes no operation. Equal endpoints yield one checksummed header with `changes` set to 0. Original inputs remain intact.

`squash --recording DIR --after-scan A --through-scan B` encodes the changes from the last inventory through A to the last through B. The lower bound defaults to 0 and the upper bound defaults to the end. Both are unsigned 64-bit scan numbers with A ≤ B. Earlier steps still establish and validate the starting state.

`--reverse` switches the source and target inventory digests and computes the operations required in that direction. A removed entry needs a `put` of its original metadata. A newly added entry needs a `drop`. An updated entry needs a `put` of the earlier value. Validation and seal order stay chronological, including for explicit chains. The result is an ordinary delta that `replay` accepts only with its matching source inventory.

With `squash --stream-steps --output NEW` the writer counts endpoint differences during its first pass and hashes just those operations during its second. The third pass writes the sealed header and sorted rows privately. It checks every input digest again and compares the compacted count and digest with those calculated earlier. A failed check prevents publication.

## Chain receipts

`verify BASE DELTA...` verifies the original snapshot, each delta and every resulting inventory. It emits a single `pathquill.chain.v1` row on success. The fields in order are `schema`, `valid`, `deltas`, `entries`, `base` and `target`. The two digests identify the original and final snapshot headers. `entries` is the number of paths at the final step. An identity delta contributes one to `deltas` even when the endpoint digests match.

`verify SNAPSHOT` keeps its original receipt. An invalid chain emits no stdout and exits with status 2. A failed staged replay never publishes an invalid inventory.

`--stream-steps` on chain verification, saved replay, saved compaction or a batched check leaves these wire formats unchanged. It counts each state and verifies all input checksums on a first pass. It then requires the original input digests on the same open descriptors and validates the reconstructed hierarchy and checksum at every step. A later repair cannot make an invalid intermediate state pass. Each repeated filename is a separate chronological input.

## History

For N input snapshots in explicit order, one-based step i compares input i with input i + 1. Histories have no implied timestamps.

The form `history BASE --step D1 --step D2` represents three observations. It emits the same bytes as `history BASE FIRST SECOND` when `FIRST` and `SECOND` are the inventories reconstructed after D1 and D2. Each accepted delta occupies one step number, including a delta with zero operations. Summary counts include the starting observation. The command rejects a mix of additional positional snapshots and delta steps.

`--output NEW` preserves all history rows and exit statuses. The destination is private until verification succeeds. The `--stream-steps` form requires `--step` or `--recording` and one of `--summary`, `--by-step`, `--most-changed` or an output file. It processes transitions in key order, then in step order within each key. A removal counts even when no later observation contains that path. The selected view determines which rows are emitted.

`history --transitions` emits `pathquill.history-transition.v1` in ascending root, raw path and local step order by default. The keys are `schema`, `step`, `scan`, `root`, `path`, optional `path_hex`, `event`, `before` and `after`. Each row compares adjacent observations. An unchanged observation retains its step number but contributes no rows. `scan` is the original recorded scan number or `null` for explicit inputs. Absent metadata uses `null`.

Apply window, path, outcome and change-count selection before matching individual events. The optional event types form a union. Entry kinds form a separate union and match either endpoint of the individual transition. `--ignore-mode` drops permission-only changes. Earlier suppressed edits still determine the next event’s `before` value. Only emitted transitions count toward `--check`. With `--stream-steps`, transition output requires `--output NEW`.

`--order path` makes the default explicit. `--order step` sorts the same selected rows by increasing local step number, root and raw path. Gaps remain when a step is quiet or no event survives filtering. Original scan numbers, step labels, event metadata and exit status stay unchanged. Both orders require `--transitions`.

With step order, `--chunk-entries N --output NEW` batches up to N rows for private external sorting. Each row has a fixed-width ascending step prefix followed by its root and hex-encoded raw path. Prefixes stay private. A changed run prevents publication. Both orders require an output file when used with `--stream-steps`.

`history --by-step` emits `pathquill.history-step.v1` rows in increasing step order, then byte order of the selected root labels. Every selected label has a row at every transition, including identity steps. A baseline alone produces zero rows. A recording supplies the original positive poll number in `scan`. Other inputs have `scan` set to `null`, regardless of their filenames.

```json
{"schema":"pathquill.history-step.v1","step":1,"scan":2,"root":"web","changes":2,"added":1,"removed":0,"modified":1,"replaced":0,"files_delta":1,"bytes_delta":14}
```

The four event counts sum to `changes`. Signed `files_delta` and `bytes_delta` are the changes in logical regular-file path count and size. Only selected paths with an event contribute. The command accumulates old and new contributions separately. If either sum exceeds 2⁶⁴ − 1 within one step and label, the report fails before publication. A difference can reach ±(2⁶⁴ − 1). Read it with an exact integer type. Unchanged paths add nothing to either side.

`pathquill.history.v1` contains `root`, `path`, optional `path_hex`, `first_step`, `last_step`, `changes`, `added`, `removed`, `modified`, `replaced`, `net`, `before`, `after`. Only changed paths appear. Counts refer to adjacent observations. The two metadata objects describe endpoints. Equal present endpoints have net `restored`. Equal absent endpoints have net `transient`. Other net values use normal change semantics.

`history --most-changed N` uses `pathquill.history.v1` rows ordered by decreasing `changes`, then increasing root and raw path bytes. The limit is global and ranges from 1 to 1,000,000. All selection and lifetime filters apply before this cutoff. A tie at the boundary never increases the requested count. Ranking is exclusive with `--by-step`, `--summary` and `--transitions`. A ranked stream releases no results until all inputs verify.

With `--chunk-entries N --output NEW` a private sort holds up to N candidate rows in each batch. The private run format can accommodate two full entry values and the ordering prefix. Input entry limits and output bytes remain unchanged. Even entries below the cutoff are checked before publication.

`--net` accepts `added`, `removed`, `modified`, `replaced`, `restored` and `transient`. The union of requested outcomes intersects `--min-changes N`, a positive unsigned 64-bit integer with default 1. Selection is per root and path over the reported observations. Only matching histories contribute to any totals and to `--check`. Every event of a matching history contributes with its original step and event type. Unmatched paths still participate in input validation. Observation counts, quiet steps and selected root rows remain intact.

`pathquill.history-summary.v1` has one row for each selected root label. `paths` is the number of distinct paths that changed. `changes` is the sum of the four adjacent event counts, while `net_changes` equals `paths - restored - transient`.

```json
{"schema":"pathquill.history-summary.v1","root":"app","snapshots":3,"paths":2,"changes":4,"added":1,"removed":1,"modified":2,"replaced":0,"net_changes":0,"restored":1,"transient":1}
```
