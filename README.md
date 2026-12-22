# Pathquill

Pathquill is a native Linux CLI that snapshots local directories, compares two saved states and reports settled edits while you work. It reads only the roots and files you supply. All operations run offline. The executable has no network client, background service or account setup.

## Build and try it

Use Linux 5.6 or later with `openat2` enabled, Linux development headers, GNU Make, a C++17 compiler and OpenSSL libcrypto development files. The build fetches no packages. Python 3.9+ runs the examples, tests, optional installer and source packager.

```sh
make -j2
./pathquill --version
./pathquill help snapshot
make -s demo
```

The demo captures a temporary tree twice and checks that live and saved comparisons agree. It reports four events in path order. A six-byte rewrite is `modified`, a link that becomes a directory is `replaced`, and a rename appears as `added` and `removed`. An edit to an excluded file stays quiet.

```json
{"schema":"pathquill.change.v1","root":"build","path":"current","event":"replaced","before":{"kind":"symlink","mode":"0777","target":"config.txt"},"after":{"kind":"dir","mode":"0755"}}
```

To use the executable outside this folder, install into a new prefix with `make install PREFIX="$HOME/.local/pathquill"`. This creates `bin/pathquill` and `share/man/man1/pathquill.1` below the prefix. Use the binary by its full path or add its `bin` folder to your own search path. See [installation and package staging](docs/guide.md#install-the-cli-and-manual).

## Catch a same-size edit

Run this block from the extracted `pathquill/` directory. It creates a temporary folder and leaves the two private inventories there for inspection.

```sh
demo=$(mktemp -d)
mkdir "$demo/project"
printf 'draft\n' > "$demo/project/banner.txt"
printf 'one\n' > "$demo/project/build.tmp"
./pathquill snapshot --root "site=$demo/project" --exclude '**/*.tmp' \
  --output "$demo/before.pq"

printf 'final\n' > "$demo/project/banner.txt"
printf 'two\n' > "$demo/project/build.tmp"
./pathquill snapshot --root "site=$demo/project" --exclude '**/*.tmp' \
  --output "$demo/after.pq"
./pathquill verify "$demo/after.pq"
./pathquill diff "$demo/before.pq" "$demo/after.pq"
./pathquill watch --root "site=$demo/project" --from "$demo/before.pq" \
  --interval-ms 40 --debounce-ms 100 --until-change --scans 10
./pathquill check "$demo/after.pq" --root "site=$demo/project"
```

Expect one verified file. Both `diff` and the resumed `watch` report `banner.txt` once. It still contains six bytes, but its SHA-256 digest changed. The watch waits for a stable observation across the quiet period and adds a poll number. The final `check` prints nothing and exits 0.

## Pick a workflow

| Goal | Commands and examples |
| --- | --- |
| Compare a saved build with another machine or a working tree | [snapshot, verify, diff and check](docs/guide.md#record-and-compare) |
| Compare two live directory trees | [compare](docs/guide.md#compare-two-trees-directly) |
| Suppress irrelevant paths or explain missing files | [glob rules and explain](docs/guide.md#filter-rules) |
| Refuse an unexpectedly large change batch | [Watch limits](docs/guide.md#refuse-an-oversized-watch-poll) |
| Stop once a checkpoint is ready | [Wait for pending edits](docs/guide.md#wait-for-a-complete-checkpoint) and [set a limit](docs/guide.md#bound-a-watch-by-time-or-event-count) |
| Understand why some edits stay quiet | [Debounce](docs/guide.md#watch-for-settled-changes) and [per-poll counters](docs/guide.md#see-which-changes-are-still-waiting) |
| Reconstruct edits in time order or by file | [Chronological history](docs/guide.md#read-changes-in-observation-order) and [path history](docs/guide.md#follow-every-edit-to-a-path) |
| Find the most frequently edited or restored files | [Rank](docs/guide.md#rank-paths-by-change-count) and [filter](docs/guide.md#find-paths-that-changed-repeatedly) history |
| Recover an earlier inventory from a later snapshot | [Reverse deltas](docs/guide.md#reconstruct-an-earlier-inventory) |
| Investigate growth and extra copies in a recorded build | [Storage reports](docs/guide.md#explain-a-recorded-size-increase) |
| Compare two recorded inventories directly | [Recorded diff](docs/guide.md#compare-two-recorded-states) |
| Isolate a rollback between two scans | [History windows](docs/guide.md#isolate-changes-between-scans) |
| Inspect files or trace a link at a past scan | [Recorded queries](docs/guide.md#query-an-earlier-inventory-directly) |
| Record intermediate states and investigate a rollback | [record, seal and replay](docs/guide.md#record-a-watch-for-later-replay) |
| Detect a file replaced by a symlink | [Filter changes by entry kind](docs/guide.md#detect-changes-by-entry-kind) |
| Find likely moves and count affected bytes | [move pairing and summaries](docs/guide.md#recognize-moves-and-summarize-impact) |
| Locate old file contents under a different name | [Search by SHA-256](docs/guide.md#find-files-by-content-digest) |
| Find which folders hold the most bytes | [Directory sizes and rankings](docs/guide.md#find-the-largest-folders) |
| Find large files, growth and repeated content | [inspect](docs/guide.md#inspect-an-inventory-offline), [growth](docs/guide.md#find-where-a-build-grew) and [duplicates](docs/guide.md#find-repeated-payloads-across-roots) |
| Diagnose a broken symlink without opening its target | [link tracing](docs/guide.md#trace-an-unresolved-link) |
| Combine saved roots or maintain a compact history | [compose](docs/guide.md#combine-or-split-saved-roots), [delta and squash](docs/guide.md#keep-a-compact-local-history) and [history](docs/guide.md#find-reverted-edits-and-temporary-paths) |
| Limit memory for large trees | [capture in batches](docs/guide.md#capture-a-large-tree-in-batches) and [benchmark results](docs/performance.md) |

Use `./pathquill help COMMAND` for options, examples and exit codes. The [complete guide](docs/guide.md) follows one generated project from capture through a recorded session.

## Use in a script

- **Exit codes** are 0 for success, 1 for differences from `check` or a requested `--check` finding, and 2 for invalid input or I/O failure. Inspect the status before using a report. Diagnostics and optional `--stats` go to stderr.
- **Stable output** uses one UTF-8 JSON object per LF. Names use raw-byte order. Invalid UTF-8 filenames have `path: null` and a lossless `path_hex`. See the [NDJSON reference](docs/format.md).
- **Private files** use `--output NEW` in an existing directory outside the scanned trees. The file is created with mode `0600` and an existing destination is refused. Avoid shell redirection into a root. Snapshots contain names, metadata, digests and literal link targets. They cannot restore file contents or authenticate their author.
- **Scope** requires explicit root labels. Pathquill rejects symlink components in root paths, records symlinks without following them and refuses nested mount crossings. Polls may miss short-lived states. Scans of busy trees can fail, and paired live scans run sequentially. Read the [operating limits](docs/guide.md#boundaries-and-trade-offs).

## Verify or package

```sh
make -s walkthrough
make test
```

`make -s walkthrough` replays the documented CLI examples in temporary folders. `make test` also runs native checks, randomized comparisons, live watches and failure injection. Test helpers need a linker supporting GNU `--wrap`. Batched operations and saved compositions require `O_TMPFILE` on the destination filesystem. Set `TMPDIR` to a suitable local directory for tests and demos.

Run `make -s demos` for generated examples or `make -s benchmarks` for larger workloads. [Build a reproducible source ZIP](docs/guide.md#build-a-source-archive) with `make dist`. See the [release notes](CHANGELOG.md).
