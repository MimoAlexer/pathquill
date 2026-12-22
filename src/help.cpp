#include "help.hpp"
#include "format.hpp"

#include <ostream>

namespace pq {
namespace {

constexpr auto overview = R"(Pathquill - offline filesystem snapshots and change streams

Usage
  pathquill COMMAND [OPTIONS] [FILES...]
  pathquill help [COMMAND]
  pathquill COMMAND --help
  pathquill -h | --help | --version

Commands
  snapshot   Record a directory tree or several named roots.
  compose    Combine, select or rename roots from saved snapshots.
  check      Compare a saved snapshot with live roots in one scan.
  compare    Compare two sets of live roots directly.
  watch      Poll explicit roots and report changes after a quiet period.
  diff       Compare two saved snapshots.
  growth     Rank directories by their net change in regular-file bytes.
  history    Find changes across a sequence, including reverted edits.
  inspect    List, rank or summarize entries and export capture filters.
  explain    Show how capture globs would treat relative paths.
  links      Audit symbolic links offline using only the saved inventory.
  duplicates Find matching file sizes and digests across selected paths.
  verify     Check a snapshot or a chain of metadata deltas.
  seal       Save a reference for detecting missing or altered steps.
  delta      Save metadata changes between two snapshots.
  replay     Rebuild a snapshot from a base and ordered deltas.
  squash     Combine a validated chain into one endpoint delta.

Options by task
  Scan roots        --root NAME=DIR  --jobs N  --stats
  Pair live roots   --left NAME=DIR  --right NAME=DIR
  Bound a scan      --limit-entries N  --limit-bytes N  --limit-file-bytes N
  Sort in batches   --chunk-entries N  (snapshot, compare, check, diff,
                                        duplicates, growth, inspect, history)
  Capture paths     --include GLOB  --exclude GLOB  --filters-from FILE
  Compose roots     --label NAME  --rename OLD=NEW
  Select results    --label NAME  --only GLOB  --omit GLOB  --filters-from FILE
  Inspect entries   --kind KIND  --min-bytes N  --max-bytes N  --largest N
  Match content     --sha256 HEX  (inspect, duplicates)
  Directory groups  --depth N  (inspect --summary, growth)
  Size changes      --direction increase|decrease
  Audit links       --status NAME  --trace
  Export filters    --filters
  Compare changes   --moves  --event TYPE  --kind KIND  --ignore-mode
                    --summary  --check
  Save files        --output NEW  --checkpoint NEW  --delta-output NEW
  Record a watch    --record-steps DIR
  Read a recording  --recording DIR  --through-scan N  --expect-seal FILE
  Recording window  --after-scan N
  Invert a delta    squash --reverse
  Resume and cache  --from FILE  --step DELTA  --hash-cache  --rehash-every N
  History rows      --by-step  --transitions  --most-changed N
  Transition order  --order path|step
  History filters   --net NAME  --min-changes N
  Dense deltas      --stream-steps
  Retry busy trees  --unstable-retries N
  Bound watch edits --limit-pending N  --limit-settled N
  Watch diagnostics --debounce-stats
  Time a watch      --interval-ms N  --debounce-ms N  --max-delay-ms N
                    --idle-ms N  --duration-ms N  --scans N
                    --until-change  --max-events N  --wait-settled

Start with 'pathquill help snapshot' for examples and valid combinations.
Use '=' for option-like values and -- before filenames starting with a dash.
Data goes to stdout as UTF-8 NDJSON. Diagnostics and metrics go to stderr.
Keep redirected output outside all roots. Symlinks are never followed.

Exit status
  0 success   1 findings with check or --check   2 invalid input or I/O error
)";

constexpr auto live = R"(
Live scan
  --root NAME=DIR   Bind a directory. Repeat for each unique label.
)";

constexpr auto scan_options = R"(  --jobs N          Hash files with 1 to 32 workers. Default 1.
  --stats           Emit one NDJSON record per completed scan on stderr.

Optional scan limits
  --limit-entries N      At most N captured paths of any kind.
  --limit-bytes N        At most N logical file bytes across all roots.
  --limit-file-bytes N   At most N bytes per captured regular file.

Limits include cached files and hard-link names. They accept zero.
Exceeding a limit aborts the scan before publication. Limits are local to
this invocation and leave the saved capture policy unchanged.

Root paths cannot contain symlinks. Links inside roots are recorded as links.
Keep redirected output outside every root.
)";

constexpr auto capture = R"(
Capture filters
  --include GLOB       Include matching paths. Repeat to combine patterns.
  --exclude GLOB       Exclude matches and their subtrees. Exclusions win.
  --filters-from FILE  Load both lists from a profile or verified snapshot.

Choose imported or inline globs. Supply roots separately in either case.
)";

constexpr auto selection = R"(
Report selection
  --label NAME         Select a saved root. Repeat to include more labels.
  --only GLOB          Select matching paths. Repeat to combine patterns.
  --omit GLOB          Omit matches and their subtrees. Repeat as needed.
  --filters-from FILE  Use a profile or verified snapshot in place of
                       --only and --omit. You can still select labels.
)";

constexpr auto globs = R"(
Quote case-sensitive globs relative to each root. Within a path component,
* matches any byte sequence and ? matches one byte. A whole ** component
matches zero or more components, including dotfiles.
)";

constexpr auto comparison = R"(
Changes
  --moves         Pair unique same-content file moves within each root.
  --event TYPE    Report added, removed, modified, replaced or moved.
                  Repeat to combine types. --event moved requires --moves.
  --kind KIND     Match either end of a change. Repeat to accept any of
                  file, dir, symlink, fifo, socket, block or char.
  --ignore-mode   Skip changes that affect only permission bits.
  --summary       Count events, files and bytes per selected label.
)";

constexpr auto diff_status = R"(  --check         Return 1 for selected changes.
)";

constexpr auto pairing = R"(
A move needs both paths selected. Duplicate content anywhere in the same
captured root can prevent pairing. Event filters leave the selected file
counts and byte totals unchanged.
)";

constexpr auto compatible_inputs = R"(
Snapshots must have matching root labels and capture filters.
)";

constexpr auto save = R"(
Output
  --output NEW    Create a new mode 0600 file atomically. The parent must
                  exist. Existing files and symlink components are refused.
  Without this option, the result goes to stdout.
)";

constexpr auto through_scan = R"(  --through-scan N  With --recording, use saved steps through scan N.
                    Zero selects the base. Gaps use the last saved state.
                    Only selected contents are verified. The entire
                    directory must still have valid names and file types.
)";

constexpr auto expect_seal = R"(  --expect-seal FILE  With --recording, require the selected recording to
                      match a separately saved seal. Every member in the
                      selected prefix must also pass normal validation.
)";

constexpr auto recording = R"(
  --recording DIR  Read a completed watch directory instead of listing
                   inputs. It must contain only base.pq and regular files
                   named step-<20-digit poll>.delta. Gaps are allowed.
                   A quiet session has a base and no deltas.
)";
constexpr auto recording_safety = R"(Keep the directory unchanged during the command. Save results elsewhere.
A valid recording cannot prove that no final steps have been lost.
)";

constexpr auto query_steps = R"(  --stream-steps   With --recording, verify all selected states in two
                   passes using one open descriptor per input. Query only
                   the final selected inventory. No replay file is needed.
)";

constexpr auto ordinary_status = R"(
Exit status
  0 success   2 invalid arguments, invalid data or I/O error
)";

constexpr auto report_status = R"(
Exit status
  0 success   1 selected changes with --check   2 invalid input or I/O error
)";

} // namespace

void print_help(std::ostream& out, std::string_view command) {
    if (command.empty()) {
        out << overview;
    } else if (command == "snapshot") {
        out << R"(Usage
  pathquill snapshot --root NAME=DIR [OPTIONS]

Record selected paths, modes, file sizes, SHA-256 digests and link targets.
Root labels use 1 to 64 ASCII letters, digits, dots, hyphens or underscores.
The labels . and .. are reserved. A quiet tree gives the most consistent scan.
)" << live << scan_options << capture << globs << save << R"(
Memory
  --chunk-entries N  Buffer up to N entries per batch. With --output
                     only. Range 1 to 1000000. The destination filesystem
                     must support unnamed temporary files (O_TMPFILE).
                     Allow extra disk space and I/O for merging.

Choose a destination outside every root, including excluded directories.
Treat snapshots as private data. Link targets can reveal absolute paths.

Example
  pathquill snapshot --root app=./src --exclude 'build/**' --output base.pq
)" << ordinary_status;
    } else if (command == "compose") {
        out << R"(Usage
  pathquill compose [OPTIONS] SNAPSHOT [SNAPSHOT...]

Combine whole saved roots without accessing live directories. Every donor
must validate and have the same capture filters, including hidden donors.
The result is a standard snapshot, even when the chosen roots are empty.

Roots
  --label NAME       Keep an original label. Repeat to take the union.
                     Default all. Each chosen label needs one source.
  --rename OLD=NEW   Rename a selected label. Repeat for different sources.
                     Apply all renames together. Swaps are allowed and final
                     labels must be unique. Relative paths remain unchanged.
)" << save << R"(
A saved result uses anonymous storage (O_TMPFILE) in the destination
directory. Allow space for two copies of the selected snapshot. Standard
output holds the selected rows in memory until all donors validate.

Example
  pathquill compose --label app --rename app=release base.pq
)" << ordinary_status;
    } else if (command == "explain") {
        out << R"(Usage
  pathquill explain [OPTIONS] PATH...

Explain capture rules in argument order. Each candidate is a normalized
root-relative path. No candidate needs to exist or is opened.

Options
  --include GLOB       Include matches. Repeat to combine.
  --exclude GLOB       Block matches and their subtrees. Repeat as needed.
  --filters-from FILE  Read a profile or verified snapshot instead of
                       supplying inline rules.
  --check              Return 1 if any path would be left out.
)" << globs << save << R"(
A selected name would be recorded. An unmatched name can still be a
directory leading to a match. Excluded paths identify the first blocking
rule. Pruned paths identify an ancestor with no possible included child.
The descend field assumes the candidate is a directory.

Example
  pathquill explain --filters-from base.pq text.txt build/output.txt

Exit status
  0 success   1 omitted paths with --check   2 invalid input or I/O error
)";
    } else if (command == "compare") {
        out << R"(Usage
  pathquill compare --left NAME=DIR --right NAME=DIR [OPTIONS]

Compare two live captures in sequence. The left side supplies the before
state. The right side supplies the after state. Both are pinned first,
but the captures do not represent one atomic instant.

Live scans
  --left NAME=DIR   Bind a left directory. Repeat for different labels.
  --right NAME=DIR  Bind exactly the same labels on the right.
)" << scan_options << R"(
Limits apply separately to each side. After both scans succeed, metrics
use scan 1 for the left and scan 2 for the right.
)" << capture << globs << R"(
Report selection
  --label NAME    Select a bound label. Repeat to include more.
  --only GLOB     Report matching paths. Repeat to combine.
  --omit GLOB     Hide matching paths and their descendants.
  With compare, --filters-from controls capture on both sides.
)" << comparison << diff_status << pairing << save << R"(
The output directory must be outside all left and right roots.
  --chunk-entries N  Batch each capture using private temporary files.
                     Requires --output. Range 1 to 1000000.
                     Move pairing uses sorted batches on the same disk.

Example
  pathquill compare --left app=./release --right app=./src --moves --event moved --check
  pathquill compare --left app=./release --right app=./src --chunk-entries 2048 --output review.ndjson --check
)" << report_status;
    } else if (command == "diff") {
        out << R"(Usage
  pathquill diff [OPTIONS] BEFORE AFTER
  pathquill diff [OPTIONS] --recording DIR

Compare two saved states offline. Emit selected changes as NDJSON.
With a recording, compare the base with the last selected state.
  --after-scan N   Start at the state through scan N. Default 0 (base).
                   N may equal the upper bound. Earlier steps still
                   validate and count toward the expected seal.
  --stream-steps   Read one row per input at a time, using an open
                   descriptor per step. Requires --recording.
)" << recording << through_scan << expect_seal << recording_safety
            << compatible_inputs << selection << globs << comparison
            << diff_status << pairing << save << R"(
A saved report uses the same bytes and status as a displayed report. An
empty report creates an empty file. With no move pairing, file output
streams to private staging while both input checksums are verified.
  --chunk-entries N  Sort file occurrences and move endpoints in batches.
                     Requires --moves, --output and O_TMPFILE support.
                     Range 1 to 1000000. Both inventories are read twice.

Example
  pathquill diff --check --moves --event moved base.pq current.pq
  pathquill diff base.pq current.pq --moves --chunk-entries 2048 --output moves.ndjson --check
  pathquill diff --recording session --after-scan 12 --through-scan 42 --moves --stream-steps --check
)" << report_status;
    } else if (command == "growth") {
        out << R"(Usage
  pathquill growth [OPTIONS] BEFORE AFTER
  pathquill growth [OPTIONS] --recording DIR

Group selected regular files by directory and report nonzero changes in
logical byte totals. Each path contributes once per snapshot. Unchanged
files count in the totals. Hard-link names count separately.
  --after-scan N   With a recording, compare the state through N (default
                   0, the base) with the last selected state. N may equal
                   the upper bound. The full selected prefix must verify.
  --stream-steps   With --recording, keep one input open per step.
)" << recording << through_scan << expect_seal << recording_safety
            << compatible_inputs << selection << globs << save << R"(
Groups
  --depth N         Keep the first N parent components. Default 1.
                    A shorter parent stays intact. Zero groups by root.
                    The path . represents the root. Range 0 to 512.
  --direction NAME  Show only increase or decrease. Default both.
  --min-bytes N     Require an absolute change of at least N. Minimum 1.
  --largest N       Rank by absolute change and keep the first N groups.
                    Range 1 to 1000000. Default all, in root and path order.
  --chunk-entries N  Sort completed groups externally in batches of N.
                     Requires --output and O_TMPFILE. Range 1 to 1000000.
  --check           Return 1 if the selected report has any rows.

Equal magnitudes sort by root and raw path bytes. A bucket reports its own
paths only. Nested buckets do not contribute to their parent's totals.

Example
  pathquill growth base.pq current.pq --depth 2 --largest 10
  pathquill growth --recording session --after-scan 12 --through-scan 42 --stream-steps
  pathquill growth base.pq current.pq --chunk-entries 2048 --output growth.ndjson
)" << report_status;
    } else if (command == "check") {
        out << R"(Usage
  pathquill check SNAPSHOT --root NAME=DIR [OPTIONS]
  pathquill check --recording DIR --root NAME=DIR [OPTIONS]

Compare a saved snapshot with one live scan. Bind every saved label.

Baseline
  --recording DIR     Use the last verified state in a completed recording
                      in place of a snapshot and steps. Save elsewhere.
)" << through_scan << expect_seal << R"(  --step DELTA        Advance the baseline with a verified metadata delta.
                      Repeat in chronological order. Every intermediate
                      state is checked before any root is scanned.

The scan uses the original capture filters. Selection controls the report
and change status.
)" << live << scan_options << selection << globs << comparison << pairing << R"(
Save the complete observation
  --checkpoint NEW    Save a full snapshot across all captured roots.
  --delta-output NEW  Save a delta against the last verified state.

Choose at most one. Both include changes hidden by the report. Use a new
path outside all roots. Publication is atomic with mode 0600 after stdout
is flushed. A saved result is valid on exit 0 or 1.

Memory
  --chunk-entries N   Buffer up to N entries per batch. Range 1 to 1000000.
                      Requires --checkpoint or --delta-output. The destination
                      must support unnamed temporary files (O_TMPFILE).
                      Allow space for the snapshot, report and optional
                      move index. Delta steps can need additional memory.
  --stream-steps      With --chunk-entries and either --step or --recording,
                      merge deltas in two passes. Keep each input open.

Examples
  pathquill check base.pq --root app=./src --event modified --ignore-mode
  pathquill check base.pq --root app=./src --chunk-entries 2048 --checkpoint current.pq

Exit status
  0 no selected changes   1 selected changes   2 invalid input or I/O error
)";
    } else if (command == "history") {
        out << R"(Usage
  pathquill history [OPTIONS] SNAPSHOT SNAPSHOT...
  pathquill history [OPTIONS] BASE --step DELTA [--step DELTA...]
  pathquill history [OPTIONS] --recording DIR

Compare consecutive saved observations, including temporary paths and
changes later undone. Use two or more snapshots, or one base plus steps.
Every intermediate state must validate before any result is released.
)" << compatible_inputs << selection << globs << R"(
Options
  --step DELTA  Advance one observation. Repeat in chronological order.
                An unchanged step still counts toward step numbers.
  --summary     Show path and event counts per selected label.
  --by-step     Show event counts and file and byte changes for each
                step and selected label, including quiet rows.
                A recording also reports the original scan number.
  --most-changed N  Return up to N paths by descending change count.
                    Break ties by root and raw path. N is 1 to 1000000.
                    Use one of --by-step, --summary, --transitions and
                    --most-changed. Apply path filters before ranking.
  --chunk-entries N  Sort private batches of 1 to 1000000 rows. Requires
                     --output and either --most-changed or step order.
  --transitions  Show each adjacent change with before and after metadata.
                 No rows for quiet steps.
  --order MODE   With --transitions, use path (default) to group edits by
                 root and path, or step to see each step in order. Within
                 a step, sort by root and raw path. Step order retains
                 visible rows in memory unless using --chunk-entries.
  --event TYPE   With --transitions, select added, removed, modified or
                 replaced events. Repeat to combine types.
  --kind KIND    With --transitions, match either end. Repeat to select
                 file, dir, symlink, fifo, socket, block or char.
  --ignore-mode  With --transitions, skip permission-only changes.
                 Event filters run after whole-path selection.
  --net NAME    Match a path's outcome over the reported observations.
                Names are added, removed, modified, replaced, restored
                and transient. Repeat to include multiple outcomes.
  --min-changes N  Require at least N transitions per path. Default 1.
                   Both filters apply together. Count every change of a
                   matching path, including those before it reached N.
  --check       Return 1 for selected activity even if the endpoints match.
  --after-scan N    With --recording, start from the state through scan N.
                    Report only later changes, through the optional upper
                    bound. N may equal that bound. Earlier steps still
                    validate and count toward the expected seal.
  --stream-steps  Group edits by path using two passes over the same open
                  inputs. Supply --step or --recording plus --summary,
                  --by-step, --most-changed or --output. Each step uses
                  an open descriptor.
)" << recording << through_scan << expect_seal << recording_safety << save << R"(
Recorded history numbers steps from 1 within the reported window and
keeps the original scan numbers. A window without transitions counts
as one snapshot with zero changes.
An empty detail report creates an empty file. Summary output includes
a row for every selected label, including those with no activity.

Examples
  pathquill history --summary --check base.pq middle.pq final.pq
  pathquill history base.pq --step edit.delta --stream-steps --summary --check
  pathquill history base.pq --step edit.delta --stream-steps --output activity.ndjson --check
  pathquill history --by-step --check base.pq middle.pq final.pq
  pathquill history --transitions --event removed --check base.pq middle.pq final.pq
  pathquill history --net restored --min-changes 2 --check base.pq middle.pq final.pq
  pathquill history --recording session --after-scan 12 --through-scan 42 --by-step --check
  pathquill history --most-changed 2 --check base.pq middle.pq final.pq
  pathquill history --transitions --order step --check base.pq middle.pq final.pq
)" << report_status;
    } else if (command == "duplicates") {
        out << R"(Usage
  pathquill duplicates SNAPSHOT [OPTIONS]
  pathquill duplicates --recording DIR [OPTIONS]

Find selected regular files sharing a size and SHA-256 digest across
one or more labels. Report each matching path and its group size.
Modes are ignored. Hard links count as paths. Logical duplicate bytes
cannot establish how much storage could be reclaimed.
A recording supplies the final selected inventory. Multiple grouping
passes each revalidate the recording. Large sets can use sorted batches.
)" << recording << through_scan << expect_seal << query_steps << recording_safety
            << selection << globs << R"(
Options
  --min-bytes N   Include files of at least N bytes. Default 1.
                  Use 0 to include empty files.
  --max-bytes N   Include files of at most N bytes.
  --sha256 HEX    Match any supplied SHA-256. Repeat for multiple digests.
                  Each value must have 64 hex digits, in either case.
  --summary       Count files, groups and extra paths and bytes globally.
  --check         Return 1 if two or more selected files match.
  --chunk-entries N  Sort selected signatures in batches of 1 to 1000000.
                     Requires --output and O_TMPFILE support.
)" << save << R"(
Examples
  pathquill duplicates base.pq --min-bytes 1 --summary --check
  pathquill duplicates --recording session --through-scan 0 --stream-steps --summary --check
  pathquill duplicates base.pq --chunk-entries 2048 --output copies.ndjson --check
  pathquill duplicates base.pq --sha256 0967115f2813a3541eaef77de9d9d5773f1c0c04314b0bbfe4ff3b3b1c55b5d5 --summary --check

Exit status
  0 success   1 groups with --check   2 invalid input or I/O error
)";
    } else if (command == "links") {
        out << R"(Usage
  pathquill links SNAPSHOT [OPTIONS]
  pathquill links --recording DIR [OPTIONS]

Audit symbolic links offline. Use only captured entries and their implied
directories in the same root. No recorded path or target is opened.
Report filters select source links. They leave target resolution unchanged.
)" << recording << through_scan << expect_seal << query_steps << recording_safety
   << selection << globs << R"(
Options
  --status NAME  Select an outcome. Repeat to combine. Choose resolved,
                 missing, unrecorded, absolute, escape, not_directory,
                 cycle or depth_limit. Use unresolved for all but resolved.
  --trace        Show each expansion before its result, including links
                 outside the source selection. Incompatible with --summary.
  --summary      Count matching outcomes per root, including empty roots.
  --check        Return 1 for any reported unresolved link.
)" << save << R"(
Summaries and saved reports index one selected root at a time.
An absent target can be missing or unrecorded by the capture policy.
Absolute paths, root escapes, non-directory traversal, cycles and chains
exceeding 40 expansions each have a separate status.

Example
  pathquill links base.pq --summary --check
  pathquill links base.pq --status unresolved --trace --output trace.ndjson
  pathquill links --recording session --through-scan 0 --summary

Exit status
  0 success   1 unresolved links with --check   2 invalid input or I/O error
)";
    } else if (command == "verify") {
        out << R"(Usage
  pathquill verify SNAPSHOT [DELTA...] [OPTIONS]
  pathquill verify --recording DIR [OPTIONS]

Validate the complete snapshot offline. Check its schema, filters, record
order, directory hierarchy, count and checksum. For a chain, supply deltas
in order. Every operation and intermediate target must validate. The receipt
gives the final entry count and both endpoint digests for a chain.

Use --stream-steps with one or more deltas to merge all inputs in two
passes. It holds one open descriptor and a row per input. The ordinary
chain verifier retains edits in memory and opens one delta at a time.
A valid checksum cannot establish who created the file or whether the live
tree still matches. Use 'pathquill check' for a live comparison.
)" << recording << through_scan << expect_seal << recording_safety << save << R"(
A recording always yields a chain receipt, even with zero deltas.

Example
  pathquill verify base.pq
)" << ordinary_status;
    } else if (command == "seal") {
        out << R"(Usage
  pathquill seal --recording DIR [OPTIONS]

Verify a recording and emit one reference row covering all selected
filenames and checksummed headers. Keep the seal separately and use it
when checking a copy or recovering a saved state.
)" << recording << through_scan << R"(  --stream-steps    Verify dense steps with one open descriptor per input.
)" << save << R"(
Save outside the recording. A seal can reveal a lost suffix or a changed
scan number relative to the trusted reference. It cannot authenticate
the recorder or detect losses that happened before the seal was made.

Example
  pathquill seal --recording session --output session.seal
)" << ordinary_status;
    } else if (command == "inspect") {
        out << R"(Usage
  pathquill inspect SNAPSHOT [OPTIONS]
  pathquill inspect --recording DIR [OPTIONS]
  pathquill inspect --filters SNAPSHOT [--output NEW]

Read a verified inventory offline. By default, list entries as NDJSON.
)" << recording << through_scan << expect_seal << query_steps << recording_safety
   << selection << globs << R"(
Entry options
  --kind KIND     Select file, dir, symlink, fifo, socket, block or char.
                  Repeat to combine kinds.
  --min-bytes N   Include files of at least N bytes.
  --max-bytes N   Include files of at most N bytes.
  --sha256 HEX    Match any supplied SHA-256. Repeat for multiple digests.
                  Each value must have 64 hex digits, in either case.
  --largest N     List the N largest files, breaking ties by label and path.
                  N ranges from 1 to 1000000.
  --summary       Count entries by kind and total bytes per selected label.
  --depth N       With --summary, group by up to N parent components.
                  N ranges from 0 to 512. A dot denotes the root group.
                  Match every selected entry once, including directories.
                  Omit empty groups. With --largest, rank groups by bytes.
  --check         Return 1 if any entry matches, even in summary mode.
  --chunk-entries N  Use external batches of N for ranking or --depth.
                     Requires --output and O_TMPFILE.
                     N ranges from 1 to 1000000.

Size and digest filters require regular files. Without --depth, choose
ranking or summary. In a group, only regular files contribute bytes.

Export
  --filters       Export the original include and exclude lists as JSON.
)" << save << R"(
Save any listing, ranking, summary or filter profile. Ordinary listings
stream to private staging while the input is validated. Filter export
accepts a snapshot or recording and an optional output path. The complete
selected chain must validate. Patterns can reveal names. Keep them private.

Examples
  pathquill inspect base.pq --only '**/*.txt' --largest 5
  pathquill inspect base.pq --summary --depth 1 --largest 5
  pathquill inspect --filters base.pq --output filters.json
  pathquill inspect base.pq --output inventory.ndjson
  pathquill inspect base.pq --largest 100000 --chunk-entries 2048 --output ranked.ndjson
  pathquill inspect --recording session --expect-seal session.seal --stream-steps
  pathquill inspect base.pq --sha256 a7937b64b8caa58f03721bb6bacf5c78cb235febe0e70b1b84cd99541461a08e

Exit status
  0 success   1 matches with --check   2 invalid input or I/O error
)";
    } else if (command == "delta") {
        out << R"(Usage
  pathquill delta BEFORE AFTER [--output NEW]

Create a checksummed metadata delta between two saved snapshots. Keep
the exact base snapshot for replay. A delta contains no file contents.
With --output, over 1 MiB of operations triggers two more validated reads
of the same open inputs to bound the memory used for changed rows.
)" << compatible_inputs << save << R"(
Example
  pathquill delta base.pq current.pq --output edit.delta
)" << ordinary_status;
    } else if (command == "replay") {
        out << R"(Usage
  pathquill replay BASE DELTA... [--output NEW]
  pathquill replay --recording DIR [--output NEW]

Reconstruct a snapshot offline. Supply one or more deltas in order.
Each step must match its base and target checksums. Replay produces an
inventory and leaves live files untouched. A private output file reuses
the open base and stores changed paths in memory. Standard output keeps a
complete inventory until all inputs validate.

With --output, add --stream-steps for dense deltas. Two passes over the
same open base and deltas validate every state using a row per input.
Each delta needs its own open descriptor, even for repeated filenames.
)" << recording << through_scan << expect_seal << recording_safety << save << R"(
Example
  pathquill replay base.pq edit.delta --stream-steps --output rebuilt.pq
)" << ordinary_status;
    } else if (command == "squash") {
        out << R"(Usage
  pathquill squash BASE DELTA... [--reverse] [--output NEW]
  pathquill squash --recording DIR [--after-scan N] [--reverse] [--output NEW]

Validate a chain and emit one metadata delta from the base to its final
state. Reverted edits and temporary paths leave no net operations.
Keep the original chain to reconstruct intermediate observations.
  --after-scan N   Start from the state through scan N. Requires --recording.
                   Default 0 (base). N may equal the upper bound. Earlier
                   steps still validate and count toward the expected seal.
  --reverse        Emit a delta from the final state back to the starting
                   state. Replay reconstructs inventory metadata only.
                   Live files are never changed or restored.
For dense histories, add --stream-steps with --output. Three verified
passes over the same open inputs count, hash and write net operations.
Each delta needs an open descriptor, including repeated filenames.
A recording with only a base yields an identity delta.
)" << recording << through_scan << expect_seal << recording_safety << save << R"(
Example
  pathquill squash base.pq edit.delta --stream-steps --output combined.delta
  pathquill squash --recording session --after-scan 12 --through-scan 42 --reverse --output undo.delta
)" << ordinary_status;
    } else if (command == "watch") {
        out << R"(Usage
  pathquill watch --root NAME=DIR [OPTIONS]

Poll live roots. The first scan sets a silent baseline unless resuming.
The first metrics row or the ready message on stderr signals startup.
Each later poll emits settled changes as NDJSON on stdout.
)" << live << scan_options << capture << globs << R"(
State
  --recording DIR    Resume a completed recording in place of --from and
                     --step. Bind the original labels. Save elsewhere.
                     A new recording has its own base and poll numbers.
)" << through_scan << expect_seal << R"(  --from FILE        Resume a snapshot with all its labels and filters.
                     Omit capture filters when resuming.
  --step DELTA       Advance --from with a verified metadata delta.
                     Repeat in chronological order before the first scan.
  --checkpoint NEW   Save settled state on clean exit to a new mode 0600
                     file outside all roots. Pending changes block the save.
  --delta-output NEW Save a delta from the last verified baseline to the
                     final settled state. Same publication requirements.
                     Keep the base and steps.
  --record-steps DIR Save base.pq and a numbered delta for each changed,
                     fully settled observation. Use an existing empty
                     directory outside all roots. Earlier completed files
                     survive a later error. Choose only one save mode.
  --debounce-stats   Emit path counts for each accepted poll on stderr.
                     Replaces ready. With --stats, scan counts come first.
                     Includes new, updated, canceled, pending, settled,
                     forced and selected changes, even on quiet polls.
  --hash-cache       Reuse hashes for unchanged metadata within this watch.
  --rehash-every N   Force full reads every N intervals with --hash-cache.
                     Default 60. Poll 1 reads every selected file.
  --unstable-retries N
                     After three unstable attempts, try up to N additional
                     full scans. Range 0 to 32. Default 0. Only successful
                     polls count. Extended retries restart quiet and idle
                     clocks, preserve maximum deadlines and rehash files.

Watch limits
  --limit-pending N  Allow up to N paths still waiting after each poll.
  --limit-settled N  Allow up to N newly settled paths in a single poll.
                     Counts include hidden paths and every entry kind.
                     Both accept unsigned 64-bit values, including zero.
                     Exceeding a limit exits 2 before the poll's events or
                     saved step. A final checkpoint or delta is withheld.

Timing
  --interval-ms N    Wait after each scan. Default 500 ms, minimum 1.
  --debounce-ms N    Wait for a stable value per path. Default 250 ms.
                     Zero publishes immediately, including on resume.
  --max-delay-ms N   Publish the latest value after N ms away from the
                     last published state, even if edits continue.
  --idle-ms N        Stop after N idle ms. Pending, canceled and published
                     changes restart the idle clock.
  --duration-ms N    Stop starting polls N ms after the first live scan.
                     Finish a poll already in progress. No extra final scan.
  --scans N          Stop after N live scans, including the first.
  --max-events N     Stop after at least N selected events across all
                     polls, counting individual changes even in summaries.
                     Keep the entire final batch. Use a positive unsigned
                     64-bit count. Cannot combine with --until-change.
  --until-change     Stop after the first poll with a selected event.
                     Emit the entire matching batch, including on resume.
  --wait-settled     On resume, stop as soon as no paths are pending.
                     With --max-events or --until-change, wait until the
                     threshold is reached and all pending paths, including
                     hidden paths, have settled or reverted. Reports keep
                     flowing. Other stop conditions remain independent.
                     Supply a trigger or resume with --from or --recording.

Report selection
  --label NAME    Restrict output to a bound label. Repeat to combine.
  --only GLOB     Select matching paths. Repeat to combine.
  --omit GLOB     Hide matches and their descendants. Repeat as needed.
  --event TYPE    Show added, removed, modified or replaced changes.
                  Repeat to combine. Rename endpoints settle separately.
  --kind KIND     Match either end of a change. Repeat to accept any of
                  file, dir, symlink, fifo, socket, block or char.
  --ignore-mode   Hide changes limited to permission bits.
  --summary       Emit one summary for each label with a matching settled
                  change in that poll. Totals cover all selected paths
                  before and after settlement, even for hidden event types.
  --check         Return 1 at successful exit if any events were emitted.

On watch, --filters-from sets capture filters. Report options apply after
debouncing. The idle clock and checkpoint still cover all captured paths.
A pending path blocks the next save even when hidden from the report.
A delta includes hidden changes and omits paths restored to the original
value. The exit status still reflects events during the entire watch.
Recording uses 20-digit poll numbers in step-*.delta. Unchanged polls
create no file. A resumed recording starts at the last verified state.

The first stop condition reached ends the watch. A duration also caps
the interval wait. Debounce and idle deadlines use complete observations.
Milliseconds range from 1 to 86400000 except for zero debounce.
Scan counts range from 1 to 1000000000.
Polling can miss short-lived edits.
Coarse timestamps can hide changes from the cache. Ctrl-C stops the watch
and leaves pending edits unpublished.

Example
  pathquill watch --root app=./src --only '**/*.txt' --summary --until-change --check --interval-ms 50 --scans 3
  pathquill watch --root app=./src --max-events 10 --duration-ms 100 --interval-ms 20
  pathquill watch --root app=./src --limit-pending 30 --limit-settled 20 --scans 1
  pathquill watch --root app=./src --debounce-stats --scans 2 --interval-ms 20
  pathquill watch --root app=./src --until-change --wait-settled --scans 2 --interval-ms 20
)" << report_status;
    } else {
        throw Error("unknown command " + display(command) + ", see --help");
    }
}

} // namespace pq
