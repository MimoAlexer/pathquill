#include "chunks.hpp"
#include "compare.hpp"
#include "compose.hpp"
#include "duplicates.hpp"
#include "format.hpp"
#include "growth.hpp"
#include "help.hpp"
#include "inventory.hpp"
#include "links.hpp"
#include "profile.hpp"
#include "query_source.hpp"
#include "redirect.hpp"
#include "reader.hpp"
#include "runs.hpp"
#include "scan.hpp"
#include "report.hpp"
#include "output.hpp"
#include "watch.hpp"

#include <charconv>
#include <iostream>
#include <set>
#include <limits>
#include <optional>

namespace pq {
namespace {

constexpr char version[] = "pathquill 1.66.0";

struct Args {
    std::string command;
    Roots roots, right;
    Policy policy;
    Strings files;
    std::shared_ptr<const Recording> recording;
    std::string output, filters_from;
    size_t chunk_entries = 0, most_changed = 0;
    std::optional<uint64_t> after_scan;
    std::optional<bool> order_by_step;
    bool profile_export = false, stream_steps = false, by_step = false, transitions = false;
    bool status = false, show_help = false, save_delta = false, reverse = false;
    ReportOptions report;
    Selection selection;
    HistoryFilter history_filter;
    Renames renames;
    InventoryOptions inventory;
    LinkOptions link_options;
    GrowthOptions growth;
    WatchOptions timing;
};

uint64_t number(const std::string& flag, const std::string& value,
                uint64_t low, uint64_t high) {
    uint64_t n = 0;
    auto r = std::from_chars(value.data(), value.data() + value.size(), n);
    if (r.ec != std::errc{} || r.ptr != value.data() + value.size() || n < low || n > high)
        throw Error(flag + " expects an integer from " + std::to_string(low) +
                    " to " + std::to_string(high));
    return n;
}

Args parse(int argc, char** argv) {
    Args a;
    if (argc < 2) throw Error("a command is required, see --help");
    a.command = argv[1];
    const bool snap = a.command == "snapshot";
    const bool composing = a.command == "compose";
    const bool preview = a.command == "explain";
    const bool watch = a.command == "watch";
    const bool diff = a.command == "diff";
    const bool paired = a.command == "compare";
    const bool check = a.command == "check";
    const bool verify = a.command == "verify";
    const bool seal = a.command == "seal";
    const bool delta = a.command == "delta";
    const bool replay = a.command == "replay";
    const bool squash = a.command == "squash";
    const bool timeline = a.command == "history";
    const bool inspect_mode = a.command == "inspect";
    const bool links = a.command == "links";
    const bool repeated = a.command == "duplicates";
    const bool impact = a.command == "growth";
    const bool pair_query = diff || impact;
    const bool direct_query = inspect_mode || links || repeated || pair_query;
    const bool recorded_input = verify || replay || squash || timeline || check || watch || direct_query;
    const bool compare_report = diff || check || paired;
    const bool live = snap || watch || check || paired;
    const bool selectable = inspect_mode || watch || compare_report || timeline || links || repeated || impact;
    if (!live && !diff && !verify && !seal && !delta && !replay && !squash &&
        !timeline && !inspect_mode && !links && !repeated && !preview && !impact && !composing)
        throw Error("unknown command " + display(a.command) + ", see --help");
    if (argc == 3 && (std::string_view(argv[2]) == "--help" || std::string_view(argv[2]) == "-h")) {
        a.show_help = true;
        return a;
    }
    // Check each saved path when recognized. A subsequent parser error
    // must not append a diagnostic into an input or existing destination.
    const auto& streams = redirections();
    std::set<std::string> seen;
    bool positional = false;
    std::optional<uint64_t> through_scan;
    std::string expected_seal;
    for (int i = 2; i < argc; ++i) {
        std::string s = argv[i];
        if (!positional && s == "--") {
            positional = true;
            continue;
        }
        if (positional || s.empty() || s[0] != '-') {
            // Explain arguments are hypothetical and never cause a lookup.
            if (!preview) streams.protect_diagnostics(s);
            a.files.push_back(s);
            continue;
        }
        const auto split = s.find('=');
        auto flag = s.substr(0, split);
        auto value = [&]() -> std::string {
            if (split != std::string::npos) return s.substr(split + 1);
            if (++i >= argc || std::string_view(argv[i]).substr(0, 2) == "--" ||
                std::string_view(argv[i]) == "-h")
                throw Error(flag + " requires a value, use " + flag + "=VALUE for a flag-like literal");
            return argv[i];
        };
        auto filename = [&]() {
            auto name = value();
            if (name.empty()) throw Error(flag + " requires a filename");
            streams.protect_diagnostics(name);
            return name;
        };
        if (((snap || watch || check) && flag == "--root") ||
            (paired && (flag == "--left" || flag == "--right"))) {
            auto spec = value();
            auto sep = spec.find('=');
            auto name = spec.substr(0, sep);
            if (sep == std::string::npos || !label_ok(name) || sep + 1 == spec.size())
                throw Error(flag + " expects NAME=DIR with a 1–64 character ASCII label");
            auto& side = flag == "--right" ? a.right : a.roots;
            if (!side.emplace(name, spec.substr(sep + 1)).second)
                throw Error("duplicate root label " + name);
        } else if ((snap || watch || preview || paired) && (flag == "--include" || flag == "--exclude")) {
            auto pattern = value();
            if (!utf8(pattern)) throw Error("patterns must be UTF-8");
            auto& list = flag == "--include" ? a.policy.include : a.policy.exclude;
            list.emplace_back(std::move(pattern));
        } else if ((check || watch || timeline) && flag == "--step") {
            // Chains are ordered. Identity steps may legitimately repeat.
            a.timing.steps.push_back(filename());
        } else if (composing && flag == "--rename") {
            const auto mapping = value();
            const auto sep = mapping.find('=');
            const auto original = mapping.substr(0, sep);
            if (sep == std::string::npos || !label_ok(original) || !label_ok(mapping.substr(sep + 1)))
                throw Error("--rename expects OLD=NEW using valid root labels");
            if (!a.renames.emplace(original, mapping.substr(sep + 1)).second)
                throw Error("repeated rename for root " + original);
        } else if ((selectable || composing) && flag == "--label") {
            auto label = value();
            if (!label_ok(label)) throw Error("invalid saved root label " + display(label));
            a.selection.labels.emplace_back(std::move(label));
        } else if (selectable && (flag == "--only" || flag == "--omit")) {
            auto pattern = value();
            if (!utf8(pattern)) throw Error("patterns must be UTF-8");
            auto& list = flag == "--only" ? a.selection.only : a.selection.omit;
            list.emplace_back(std::move(pattern));
        } else if ((compare_report || watch || timeline) && flag == "--kind") {
            a.report.add_kind(value());
        } else if ((compare_report || watch || timeline) && flag == "--event") {
            a.report.add_event(value());
        } else if (timeline && flag == "--net") {
            a.history_filter.add_net(value());
        } else if (links && flag == "--status") {
            a.link_options.statuses.push_back(value());
        } else if ((inspect_mode || repeated) && flag == "--sha256") {
            a.inventory.add_digest(value());
        } else if (inspect_mode && flag == "--kind") {
            a.inventory.kinds.insert(value());
        } else {
            if (!seen.insert(flag).second) throw Error("repeated option " + display(flag));
            if ((snap || preview || selectable) && flag == "--filters-from") {
                a.filters_from = filename();
            } else if ((recorded_input || seal) && flag == "--recording") {
                // Discover all inputs immediately, including any that would
                // alias diagnostics if a following option were malformed.
                a.recording = std::make_shared<Recording>(filename());
            } else if (recorded_input && flag == "--expect-seal") {
                expected_seal = filename();
            } else if (timeline && flag == "--order") {
                const auto name = value();
                if (name != "path" && name != "step") throw Error("--order expects path or step");
                a.order_by_step = name == "step";
            } else if (timeline && flag == "--most-changed") {
                a.most_changed = static_cast<size_t>(number(flag, value(), 1, 1000000));
            } else if (timeline && flag == "--min-changes") {
                a.history_filter.minimum = number(flag, value(), 1, std::numeric_limits<uint64_t>::max());
            } else if (squash && s == "--reverse") {
                a.reverse = true;
            } else if ((timeline || pair_query || squash) && flag == "--after-scan") {
                a.after_scan = number(flag, value(), 0, std::numeric_limits<uint64_t>::max());
            } else if ((recorded_input || seal) && flag == "--through-scan") {
                through_scan = number(flag, value(), 0, std::numeric_limits<uint64_t>::max());
            } else if ((recorded_input || seal) && !watch && s == "--stream-steps") {
                a.stream_steps = true;
            } else if (timeline && s == "--transitions") {
                a.transitions = true;
            } else if (timeline && s == "--by-step") {
                a.by_step = true;
            } else if ((snap || check || paired || diff || repeated || impact || inspect_mode || timeline) &&
                       flag == "--chunk-entries") {
                a.chunk_entries = static_cast<size_t>(number(flag, value(), 1, 1000000));
            } else if (inspect_mode && s == "--filters") {
                a.profile_export = true;
            } else if (!watch && !check && flag == "--output") {
                a.output = filename();
            } else if ((watch || check) && (flag == "--checkpoint" || flag == "--delta-output")) {
                auto name = filename();
                auto& dest = watch ? a.timing.checkpoint : a.output;
                if (!dest.empty()) throw Error("choose either --checkpoint or --delta-output");
                dest = std::move(name);
                auto& save_delta = watch ? a.timing.save_delta : a.save_delta;
                save_delta = flag == "--delta-output";
            } else if (watch && flag == "--record-steps") {
                a.timing.record_steps = filename();
                streams.protect_diagnostics(a.timing.record_steps + "/base.pq");
            } else if (watch && flag == "--from") {
                a.timing.from = filename();
            } else if (watch && flag == "--interval-ms") a.timing.interval = number(flag, value(), 1, 86400000);
            else if (watch && flag == "--debounce-ms") a.timing.debounce = number(flag, value(), 0, 86400000);
            else if (watch && flag == "--max-delay-ms") a.timing.max_delay = number(flag, value(), 1, 86400000);
            else if (watch && flag == "--duration-ms") a.timing.duration = number(flag, value(), 1, 86400000);
            else if (watch && flag == "--max-events")
                a.timing.max_events = number(flag, value(), 1, std::numeric_limits<uint64_t>::max());
            else if (watch && flag == "--idle-ms") a.timing.idle = number(flag, value(), 1, 86400000);
            else if (watch && flag == "--scans") a.timing.scans = number(flag, value(), 1, 1000000000);
            else if (watch && flag == "--unstable-retries")
                a.timing.unstable_retries = static_cast<unsigned>(
                    number(flag, value(), 0, max_unstable_retries));
            else if (watch && flag == "--rehash-every")
                a.timing.rehash_every = number(flag, value(), 1, 1000000000);
            else if (watch && flag == "--limit-pending")
                a.timing.capacity.pending = number(flag, value(), 0, DebounceLimits::unlimited);
            else if (watch && flag == "--limit-settled")
                a.timing.capacity.settled = number(flag, value(), 0, DebounceLimits::unlimited);
            else if (watch && s == "--debounce-stats") a.timing.debounce_stats = true;
            else if (watch && s == "--hash-cache") a.timing.hash_cache = true;
            else if (watch && s == "--until-change") a.timing.until_change = true;
            else if (watch && s == "--wait-settled") a.timing.wait_settled = true;
            else if (live && (flag == "--limit-entries" ||
                     flag == "--limit-bytes" || flag == "--limit-file-bytes")) {
                auto& limits = a.timing.limits;
                const auto n = number(flag, value(), 0, ScanLimits::unlimited);
                if (flag == "--limit-entries") limits.entries = n;
                else if (flag == "--limit-bytes") limits.bytes = n;
                else limits.file_bytes = n;
            } else if (live && flag == "--jobs")
                a.timing.jobs = static_cast<unsigned>(number(flag, value(), 1, 32));
            else if (live && s == "--stats") a.timing.stats = true;
            else if ((inspect_mode || impact) && flag == "--largest") {
                auto& limit = impact ? a.growth.largest : a.inventory.largest;
                limit = number(flag, value(), 1, 1000000);
            } else if ((impact || inspect_mode) && flag == "--depth") {
                const auto depth = static_cast<unsigned>(number(flag, value(), 0, 512));
                if (impact) a.growth.depth = depth;
                else a.inventory.depth = depth;
            } else if (impact && flag == "--min-bytes")
                a.growth.minimum = number(flag, value(), 1, std::numeric_limits<uint64_t>::max());
            else if (impact && flag == "--direction") {
                const auto direction = value();
                if (direction == "increase") a.growth.direction = GrowthOptions::Direction::increase;
                else if (direction == "decrease") a.growth.direction = GrowthOptions::Direction::decrease;
                else throw Error("--direction expects increase or decrease");
            } else if ((inspect_mode || repeated) && (flag == "--min-bytes" || flag == "--max-bytes")) {
                auto& bound = flag == "--min-bytes" ? a.inventory.minimum : a.inventory.maximum;
                bound = number(flag, value(), 0, std::numeric_limits<uint64_t>::max());
            } else if ((inspect_mode || repeated) && s == "--summary") a.inventory.summary = true;
            else if ((diff || paired || watch || timeline || links || repeated || preview || impact || inspect_mode) &&
                     s == "--check") a.status = true;
            else if (compare_report && s == "--moves") a.report.moves = true;
            else if ((compare_report || watch || timeline) && s == "--ignore-mode") a.report.ignore_mode = true;
            else if ((compare_report || watch || timeline) && s == "--summary") a.report.summary = true;
            else if (links && s == "--summary") a.link_options.summary = true;
            else if (links && s == "--trace") a.link_options.trace = true;
            else throw Error("unknown option for " + a.command + ": " + display(s));
        }
    }

    if (a.timing.wait_settled && a.timing.from.empty() && !a.recording &&
        !a.timing.until_change && !a.timing.max_events)
        throw Error("--wait-settled requires --from, --recording, --until-change or --max-events");
    if (a.timing.until_change && a.timing.max_events)
        throw Error("choose either --until-change or --max-events");
    if (seal && !a.recording) throw Error("seal requires --recording");
    if (!expected_seal.empty() && !a.recording) throw Error("--expect-seal requires --recording");
    if (through_scan && !a.recording) throw Error("--through-scan requires --recording");
    if (a.after_scan && !a.recording) throw Error("--after-scan requires --recording");
    if (a.after_scan && through_scan && *a.after_scan > *through_scan)
        throw Error("--after-scan exceeds --through-scan");
    if (a.recording) {
        if (!a.files.empty() || !a.timing.steps.empty() || !a.timing.from.empty())
            throw Error("--recording replaces positional files, --from and --step");
        if (watch) a.timing.source = a.recording;
        Manifests guarded;
        for (const auto& member : a.recording->members()) {
            const auto& name = member.first;
            // Discovery already checked every name and redirected stream.
            // Only the requested prefix becomes chain input. Retain the
            // original Recording so that rechecks cover the suffix too.
            if (through_scan && name != "base.pq" && Recording::step_scan(name) > *through_scan)
                break;
            if (!expected_seal.empty()) guarded.emplace_back(name, a.recording);
            if ((timeline || watch || check) && name != "base.pq") a.timing.steps.push_back(name);
            else if (watch) a.timing.from = name;
            else a.files.push_back(name);
        }
        if (!expected_seal.empty()) require_recording_seal(expected_seal, guarded);
    }
    if (timeline && a.by_step + a.report.summary + a.transitions + (a.most_changed != 0) > 1)
        throw Error("choose one of --transitions, --summary, --by-step and --most-changed");
    if (a.order_by_step.has_value() && !a.transitions)
        throw Error("history --order requires --transitions");
    if (timeline && !a.transitions &&
        (a.report.ignore_mode || !a.report.events.empty() || !a.report.kinds.empty()))
        throw Error("history --event, --kind and --ignore-mode require --transitions");
    if (a.stream_steps) {
        if (direct_query && !a.recording)
            throw Error(a.command + " --stream-steps requires --recording");
        if (check && (!a.chunk_entries || (!a.recording && a.timing.steps.empty())))
            throw Error("check --stream-steps requires --chunk-entries and --step or --recording");
        if (timeline && ((!a.recording && a.timing.steps.empty()) ||
                         (!a.report.summary && !a.by_step && !a.most_changed && a.output.empty())))
            throw Error("history --stream-steps requires --step or --recording and "
                        "--summary, --by-step, --most-changed or --output");
        if ((replay || squash) && a.output.empty())
            throw Error(a.command + " --stream-steps requires --output");
        if (verify && !a.recording && a.files.size() < 2)
            throw Error("verify --stream-steps requires a base and at least one delta");
    }
    if (timeline && a.chunk_entries && !a.most_changed && !a.order_by_step.value_or(false))
        throw Error("history --chunk-entries requires --output and --most-changed "
                    "or --transitions --order step");
    if (inspect_mode && a.chunk_entries && !a.inventory.largest && !a.inventory.depth)
        throw Error("inspect --chunk-entries requires --largest or --summary --depth, and --output");
    if (diff && a.chunk_entries && !a.report.moves)
        throw Error("diff --chunk-entries requires --moves and --output");
    if (a.chunk_entries && a.output.empty())
        throw Error(check ? "--chunk-entries requires --checkpoint or --delta-output" :
                            "--chunk-entries requires --output");
    if (watch && !a.timing.steps.empty() && a.timing.from.empty())
        throw Error("watch --step requires --from");
    if (watch && !a.timing.record_steps.empty() && !a.timing.checkpoint.empty())
        throw Error("--record-steps cannot be combined with --checkpoint or --delta-output");
    if (watch && a.timing.save_delta && a.timing.from.empty())
        throw Error("watch --delta-output requires --from or --recording");
    if (watch && a.report.events.count("moved"))
        throw Error("watch reports rename endpoints separately as added and removed");
    if (a.report.events.count("moved") && !a.report.moves)
        throw Error("--event moved requires --moves");
    if (seen.count("--rehash-every") && !a.timing.hash_cache)
        throw Error("--rehash-every requires --hash-cache");
    const bool full_history = timeline && a.timing.steps.empty();
    const size_t required = (diff || delta || replay || squash || full_history || impact) ? 2u :
                            (check || verify || inspect_mode || links || repeated ||
                             composing || timeline) ? 1u : 0u;
    if (preview && a.files.empty()) throw Error("explain requires at least one relative path");
    const bool variable = replay || squash || full_history || verify || preview || composing;
    if (!a.recording && (a.files.size() < required || (!variable && a.files.size() != required)))
        throw Error("wrong number of snapshot arguments for " + a.command + ", see --help");
    if ((snap || watch || check) && a.roots.empty())
        throw Error("provide at least one explicit --root NAME=DIR");
    if (paired && (a.roots.empty() || a.roots.size() != a.right.size() ||
        !std::equal(a.roots.begin(), a.roots.end(), a.right.begin(),
                    [](const auto& left, const auto& right) { return left.first == right.first; })))
        throw Error("compare requires matching, nonempty --left and --right root labels");
    for (const auto& r : a.roots) a.policy.roots.push_back(r.first);
    for (auto* list : {&a.policy.include, &a.policy.exclude}) {
        std::sort(list->begin(), list->end());
        list->erase(std::unique(list->begin(), list->end()), list->end());
    }
    if (a.profile_export) {
        if (!a.selection.labels.empty() || !a.selection.only.empty() || !a.selection.omit.empty() ||
            !a.filters_from.empty() || !a.inventory.kinds.empty() || a.inventory.summary ||
            a.inventory.largest || a.inventory.depth || a.inventory.minimum || a.inventory.maximum ||
            !a.inventory.digests.empty() || a.status)
            throw Error("inspect --filters accepts only a snapshot or recording and optional --output");
    }
    if (!a.filters_from.empty()) {
        if (!a.policy.include.empty() || !a.policy.exclude.empty() ||
            (!watch && !paired && (!a.selection.only.empty() || !a.selection.omit.empty())) ||
            !a.timing.from.empty())
            throw Error("--filters-from conflicts with inline filters of the same type and resumed watches");
        auto imported = read_profile(a.filters_from);
        if (snap || watch || preview || paired) {
            a.policy.include = std::move(imported.include);
            a.policy.exclude = std::move(imported.exclude);
            if (!preview) validate_capture_size(a.policy);
        } else {
            a.selection.only = std::move(imported.include);
            a.selection.omit = std::move(imported.exclude);
        }
    }
    a.selection.normalize();
    return a;
}

void on_signal(int sig) { stop_requested.store(sig, std::memory_order_relaxed); }

void install_interrupts() {
    struct sigaction action{};
    action.sa_handler = on_signal;
    sigemptyset(&action.sa_mask);
    if (::sigaction(SIGINT, &action, nullptr) || ::sigaction(SIGTERM, &action, nullptr))
        throw Error("failed to install signal handlers");
}

int run(int argc, char** argv) {
    if (argc == 2 && std::string_view(argv[1]) == "--version") {
        std::cout << version << '\n';
        return 0;
    }
    if (argc >= 2 && std::string_view(argv[1]) == "help") {
        if (argc > 3 || (argc == 3 && !*argv[2]))
            throw Error("help expects at most one command");
        print_help(std::cout, argc == 3 ? argv[2] : "");
        return 0;
    }
    if (argc == 2 && (std::string_view(argv[1]) == "--help" || std::string_view(argv[1]) == "-h")) {
        print_help(std::cout);
        return 0;
    }
    auto args = parse(argc, argv);
    if (args.show_help) {
        print_help(std::cout, args.command);
        return 0;
    }
    if (!args.output.empty()) install_interrupts();
    const auto mode = args.output.empty() ? OutputMode::standard : OutputMode::staged;
    auto inputs = [&] { return manifests(args.files, args.recording); };
    auto save = [&](const Destination& destination, const Producer& produce) {
        if (args.recording) {
            destination.require_distinct_directory(args.recording->descriptor());
            destination.write(produce, [&] { args.recording->validate(); });
        } else {
            destination.write(produce);
        }
    };
    auto emit = [&](const Producer& produce, const Scanner* guard = nullptr) {
        if (args.output.empty()) produce(std::cout);
        else save(Destination(args.output, guard), produce);
    };
    // All private saved-query outputs share recording-directory exclusion
    // and the last recheck immediately before publication.
    auto query_output = [&](const auto& produce) {
        if (args.output.empty()) {
            produce(std::cout, nullptr);
            return;
        }
        Destination destination(args.output);
        save(destination, [&](std::ostream& out) { produce(out, &destination); });
    };
    auto ordered_query = [&](uint64_t largest, const auto& produce) {
        query_output([&](std::ostream& out, const Destination* destination) {
            if (!args.chunk_entries) {
                produce(out, nullptr);
                return;
            }
            runs::OrderedReport ordered(*destination, args.chunk_entries, largest);
            produce(out, &ordered);
        });
    };
    auto recorded_pairs = [&](const auto& produce) {
        wire::QuerySource source(inputs(), args.stream_steps);
        Selector selected(args.selection, source.policy());
        wire::PairScan scan = [&](const wire::PairVisitor& visit) {
            source.visit_pairs(args.after_scan.value_or(0), visit);
        };
        produce(scan, selected);
    };
    if (args.command == "watch") {
        install_interrupts();
        const bool emitted = watch(args.roots, args.policy, args.timing, args.selection,
                                   args.report, std::cout, std::cerr);
        return emitted && args.status ? 1 : 0;
    } else if (args.command == "compare") {
        const CompareOptions options{args.roots, args.right, args.policy, args.selection,
                                     args.report, args.output, args.timing.limits, args.timing.jobs,
                                     args.chunk_entries};
        bool changed = compare_trees(options, std::cout, args.timing.stats ? &std::cerr : nullptr);
        return changed && args.status ? 1 : 0;
    } else if (args.command == "snapshot") {
        Scanner scanner(args.roots, args.policy, false, args.timing.jobs, args.timing.limits);
        if (args.chunk_entries) {
            capture_chunks(scanner, args.policy, args.output, args.chunk_entries,
                           args.timing.stats, std::cerr);
        } else {
            Snapshot snapshot{args.policy, scanner.scan()};
            if (args.timing.stats) scanner.stats().emit(std::cerr, 1);
            emit([&](std::ostream& out) { write_snapshot(out, snapshot); }, &scanner);
        }
    } else if (args.command == "check" && args.chunk_entries) {
        wire::SnapshotReader base{Manifest(args.files[0], args.recording)};
        if (base.policy().roots != args.policy.roots)
            throw Error("provide exactly the saved root labels for check");
        Selector selected(args.selection, base.policy());
        Scanner scanner(args.roots, base.policy(), false, args.timing.jobs, args.timing.limits);
        ChunkCheck options{manifests(args.timing.steps, args.recording), args.recording, args.output,
                           args.chunk_entries, args.save_delta, args.stream_steps, args.report, selected};
        return check_chunks(scanner, base, options, std::cout,
                            args.timing.stats ? &std::cerr : nullptr) ? 1 : 0;
    } else if (args.command == "compose") {
        compose(std::cout, args.files, args.selection.labels, args.renames, args.output);
    } else if (args.command == "explain") {
        bool omitted = false;
        emit([&](std::ostream& out) { omitted = explain(out, args.policy, args.files); });
        return omitted && args.status ? 1 : 0;
    } else if (args.command == "inspect") {
        bool found = false;
        ordered_query(args.inventory.largest, [&](std::ostream& out, runs::OrderedReport* order) {
            wire::QuerySource reader(inputs(), args.stream_steps);
            if (args.profile_export) export_profile(out, reader);
            else found = inspect(out, reader, args.selection, args.inventory, !args.output.empty(), order);
        });
        return found && args.status ? 1 : 0;
    } else if (args.command == "growth") {
        bool found = false;
        ordered_query(args.growth.largest, [&](std::ostream& out, runs::OrderedReport* order) {
            if (args.recording) {
                recorded_pairs([&](const wire::PairScan& scan, const Selector& selected) {
                    found = growth_pairs(out, scan, selected, args.growth, order);
                });
            } else {
                found = growth(out, args.files[0], args.files[1], args.selection, args.growth, order);
            }
        });
        return found && args.status ? 1 : 0;
    } else if (args.command == "duplicates") {
        bool found = false;
        wire::QuerySource reader(inputs(), args.stream_steps);
        query_output([&](std::ostream& out, const Destination* destination) {
            found = duplicates(out, reader, args.selection, args.inventory,
                               {destination, args.chunk_entries});
        });
        return found && args.status ? 1 : 0;
    } else if (args.command == "links") {
        bool issue = false;
        emit([&](std::ostream& out) {
            wire::QuerySource reader(inputs(), args.stream_steps);
            issue = audit_links(out, reader, args.selection, args.link_options, !args.output.empty());
        });
        return issue && args.status ? 1 : 0;
    } else if (args.command == "squash") {
        const SquashOptions options{args.stream_steps, args.reverse, args.after_scan.value_or(0)};
        emit([&](std::ostream& out) { squash_chain(out, inputs(), options); });
    } else if (args.command == "seal") {
        emit([&](std::ostream& out) { seal_recording(out, inputs(), args.stream_steps); });
    } else if (args.command == "verify" && (args.recording || args.files.size() > 1)) {
        emit([&](std::ostream& out) { verify_chain(out, inputs(), args.stream_steps); });
    } else if (args.command == "replay" && !args.output.empty()) {
        emit([&](std::ostream& staged) { replay_to_staging(staged, inputs(), args.stream_steps); });
    } else if (args.command == "verify") {
        emit([&](std::ostream& out) {
            const auto count = verify_snapshot(args.files[0]);
            out << "{\"schema\":\"pathquill.verify.v1\",\"valid\":true,\"entries\":"
                << count << "}\n";
        });
    } else if (args.command == "delta") {
        emit([&](std::ostream& out) { write_delta(out, args.files[0], args.files[1], mode); });
    } else if (args.command == "history") {
        bool changed = false;
        const auto group = args.transitions ? HistoryGroup::transition :
                           args.by_step ? HistoryGroup::step :
                           args.report.summary ? HistoryGroup::root : HistoryGroup::path;
        ordered_query(args.most_changed, [&](std::ostream& out, runs::OrderedReport* order) {
            const HistoryOptions options{args.selection, args.history_filter, args.report, group,
                                         args.stream_steps, mode, args.after_scan.value_or(0),
                                         args.most_changed, order, args.order_by_step.value_or(false)};
            changed = history(out, inputs(), manifests(args.timing.steps, args.recording), options);
        });
        return changed && args.status ? 1 : 0;
    } else if (args.command == "diff" && args.recording) {
        bool changed = false;
        recorded_pairs([&](const wire::PairScan& scan, const Selector& selected) {
            query_output([&](std::ostream& out, const Destination* destination) {
                changed = report_pairs(out, scan, args.report, selected, destination, args.chunk_entries);
            });
        });
        return changed && args.status ? 1 : 0;
    } else if (args.command == "diff") {
        const bool changed = report_files(std::cout, args.files[0], args.files[1],
                                          args.report, args.selection, args.output, args.chunk_entries);
        return changed && args.status ? 1 : 0;
    } else {
        if (args.command == "replay") {
            const auto files = inputs();
            const Manifests steps(files.begin() + 1, files.end());
            write_snapshot(std::cout, read_baseline(files.front(), steps));
        } else {
            auto before = read_baseline(Manifest(args.files[0], args.recording),
                                        manifests(args.timing.steps, args.recording));
            if (before.policy.roots != args.policy.roots)
                throw Error("provide exactly the saved root labels for check");
            Selector selected(args.selection, before.policy);
            Scanner scanner(args.roots, before.policy, false, args.timing.jobs, args.timing.limits);
            std::optional<Destination> destination;
            if (args.recording && !args.output.empty()) {
                scanner.pin_roots();
                destination.emplace(args.output, &scanner);
                destination->require_distinct_directory(args.recording->descriptor());
            }
            Snapshot after{before.policy, scanner.scan()};
            if (args.recording) args.recording->validate();
            if (args.timing.stats) scanner.stats().emit(std::cerr, 1);
            // A report filter is a view. Persist the same complete observation
            // for later checks, including changes the user did not display.
            if (!destination && !args.output.empty()) destination.emplace(args.output, &scanner);
            const bool changed = report(std::cout, before, after, args.report, selected);
            if (destination) {
                std::cout.flush();
                if (stop_requested) throw Interrupted{};
                auto produce = [&](std::ostream& sink) {
                    if (args.save_delta) write_delta(sink, before, after);
                    else write_snapshot(sink, after);
                };
                if (args.recording)
                    destination->write(produce, [&] { args.recording->validate(); });
                else destination->write(produce);
            }
            return changed ? 1 : 0;
        }
    }
    return 0;
}

} // namespace
} // namespace pq

int main(int argc, char** argv) {
    std::ios::sync_with_stdio(false);
    // Diagnostics must never try to flush a failed output stream.
    std::cerr.tie(nullptr);
    std::signal(SIGPIPE, SIG_IGN);
    std::signal(SIGXFSZ, SIG_IGN);
    std::cout.exceptions(std::ios::badbit | std::ios::failbit);
    try {
        int result = pq::run(argc, argv);
        std::cout.flush();
        return result;
    } catch (const pq::UnsafeDiagnostics&) {
        return 2;
    } catch (const pq::Interrupted&) {
        return 128 + pq::stop_requested;
    } catch (const std::ios_base::failure&) {
        std::cout.exceptions(std::ios::goodbit);
        std::cerr << "pathquill: cannot write standard output\n";
    } catch (const std::exception& e) {
        std::cerr << "pathquill: " << e.what() << '\n';
    }
    return 2;
}
