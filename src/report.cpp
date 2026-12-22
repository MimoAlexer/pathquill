#include "report.hpp"
#include "kinds.hpp"
#include "move_index.hpp"
#include "reader.hpp"
#include "scan.hpp"

#include <limits>
#include <deque>
#include <tuple>

namespace pq {

void ReportOptions::add_event(std::string event) {
    if (event != "added" && event != "removed" && event != "modified" &&
        event != "replaced" && event != "moved")
        throw Error("unknown event " + display(event));
    events.insert(std::move(event));
}

void ReportOptions::add_kind(std::string kind) {
    require_entry_kind(kind);
    kinds.insert(std::move(kind));
}

bool ReportOptions::accepts(const Change& change, bool moved) const {
    const auto event = moved ? std::string_view("moved") : change.event();
    if (!events.empty() && !events.count(event)) return false;
    // A replacement belongs to both kinds, but is still one event.
    // Move pairing always involves two regular files.
    if (!kinds.empty()) {
        if (moved) {
            if (!kinds.count("file")) return false;
        } else if (!(change.before && kinds.count(change.before->kind)) &&
                   !(change.after && kinds.count(change.after->kind))) {
            return false;
        }
    }
    if (ignore_mode && event == "modified" && change.before->size == change.after->size &&
        change.before->value == change.after->value)
        return false;
    return true;
}

bool ReportOptions::needs_pairing() const {
    if (!kinds.empty() && !kinds.count("file")) return false;
    return moves && (events.empty() || events.count("added") || events.count("removed") ||
                     events.count("moved"));
}

void EventCounts::apply(const Change& change, bool move) {
    if (move) ++moved;
    else if (!change.before) ++added;
    else if (!change.after) ++removed;
    else if (change.before->kind != change.after->kind) ++replaced;
    else ++modified;
}

void EventCounts::combine(const EventCounts& other) {
    added += other.added;
    removed += other.removed;
    modified += other.modified;
    replaced += other.replaced;
    moved += other.moved;
}

std::string EventCounts::json_fields(bool include_moves) const {
    using std::to_string;
    std::string out = "\"changes\":" + to_string(total()) +
                      ",\"added\":" + to_string(added) + ",\"removed\":" + to_string(removed) +
                      ",\"modified\":" + to_string(modified) + ",\"replaced\":" + to_string(replaced);
    if (include_moves) out += ",\"moved\":" + to_string(moved);
    return out;
}

std::string signed_delta(uint64_t before, uint64_t after) {
    return after >= before ? std::to_string(after - before) : "-" + std::to_string(before - after);
}

void FileTotals::count(const Entry& entry) {
    if (entry.kind == "file") replace({}, {1, entry.size});
}

void FileTotals::replace(const FileTotals& removed, const FileTotals& added) {
    if (removed.files > files || removed.bytes > bytes)
        throw Error("inconsistent settled file totals");
    const auto kept_files = files - removed.files;
    const auto kept_bytes = bytes - removed.bytes;
    if (added.files > std::numeric_limits<uint64_t>::max() - kept_files)
        throw Error("regular-file count exceeds the 64-bit summary limit");
    if (added.bytes > std::numeric_limits<uint64_t>::max() - kept_bytes)
        throw Error("regular-file bytes exceed the 64-bit summary limit");
    files = kept_files + added.files;
    bytes = kept_bytes + added.bytes;
}

namespace {

struct Summary : EventCounts {
    FileTotals before, after;

    std::string json(const std::string& label, uint64_t scan = 0) const {
        using std::to_string;
        const auto delta = signed_delta(before.bytes, after.bytes);
        std::string prefix = "{\"schema\":\"pathquill.summary.v1\"";
        if (scan) prefix += ",\"scan\":" + to_string(scan);
        return prefix + ",\"root\":" + quote(label) +
               "," + json_fields(true) +
               ",\"files_before\":" + to_string(before.files) +
               ",\"files_after\":" + to_string(after.files) +
               ",\"bytes_before\":" + to_string(before.bytes) +
               ",\"bytes_after\":" + to_string(after.bytes) +
               ",\"bytes_delta\":" + delta + "}";
    }
};

struct Row {
    Key key;
    Change change;
    bool consumed = false;
    const Row* source = nullptr;
};

bool endpoint(const Change& change) {
    return (!change.before && change.after && change.after->kind == "file") ||
           (!change.after && change.before && change.before->kind == "file");
}

// A first merge has already established that the source disappeared and
// the destination did not exist. Only a unique add/remove candidate needs a
// second look at the full inventories, including unchanged, unselected names.
template<class Revisit>
void mark_moves(std::deque<Row>& rows, Revisit revisit) {
    struct Pair {
        Row* removed = nullptr;
        Row* added = nullptr;
        bool ambiguous = false;
    };
    using Signature = std::tuple<std::string_view, uint64_t, std::string_view>;
    std::map<Signature, Pair> candidates;
    // All referenced strings and Row objects belong to the completed deque.
    for (auto& row : rows) {
        if (!endpoint(row.change)) continue;
        const auto& entry = row.change.before ? *row.change.before : *row.change.after;
        auto& pair = candidates[{row.key.first, entry.size, entry.value}];
        auto& slot = row.change.before ? pair.removed : pair.added;
        if (slot) pair.ambiguous = true;
        else slot = &row;
    }
    for (auto it = candidates.begin(); it != candidates.end();) {
        const auto& pair = it->second;
        if (pair.ambiguous || !pair.removed || !pair.added) it = candidates.erase(it);
        else ++it;
    }
    if (candidates.empty()) return;

    revisit([&](const Key& key, const Entry& entry, bool before) {
        if (entry.kind != "file") return;
        const auto it = candidates.find({key.first, entry.size, entry.value});
        if (it == candidates.end()) return;
        auto& pair = it->second;
        const auto* expected = before ? pair.removed : pair.added;
        if (key != expected->key) pair.ambiguous = true;
    });
    for (const auto& item : candidates) {
        const auto& pair = item.second;
        if (pair.ambiguous) continue;
        pair.removed->consumed = true;
        pair.added->source = pair.removed;
    }
}

// Summary counts can be accumulated immediately, except for proposed move
// endpoints. Standard output waits until all inputs validate.
class Report {
    const Selector& selected_;
    const ReportOptions& options_;
    MoveIndex* index_;
    const bool pair_moves_;
    std::ostream* staged_;
    bool changed_ = false;
    std::map<std::string, Summary> totals_;
    std::deque<Row> rows_;
public:
    Report(const Selector& selected, const ReportOptions& options, std::ostream* staged = nullptr,
           MoveIndex* index = nullptr)
        : selected_(selected), options_(options), index_(index),
          pair_moves_(!index && options.needs_pairing()), staged_(pair_moves_ ? nullptr : staged) {
        if (index_ && !staged_) throw Error("move index requires private staging");
        if (options_.summary)
            for (const auto& label : selected.labels()) totals_.try_emplace(label);
    }

    void observe(const Key& key, const Entry& entry, bool before) {
        if (!options_.summary || !selected_.matches(key)) return;
        auto& totals = totals_.at(key.first);
        (before ? totals.before : totals.after).count(entry);
    }

    void note(const Key& key, const Change& change) {
        if (!selected_.matches(key)) return;
        if (index_ && endpoint(change)) {
            const auto match = index_->take(key, change);
            if (match.role == IndexedMove::Role::source) return;
            if (match.role == IndexedMove::Role::destination) {
                if (!options_.accepts(change, true)) return;
                changed_ = true;
                if (options_.summary) totals_.at(key.first).apply(change, true);
                else {
                    // Matching by digest and size leaves only the original
                    // mode to reconstruct the source regular file.
                    auto before = *change.after;
                    before.mode = match.old_mode;
                    *staged_ << move_json(key, match.old_path, before, *change.after) << '\n';
                }
                return;
            }
        }
        // A prospective endpoint's event type is unknown until pairing.
        // Dropping a removal now could turn a filtered move into a false add.
        if (pair_moves_ && endpoint(change)) {
            rows_.push_back(Row{key, change});
            return;
        }
        if (!options_.accepts(change)) return;
        if (options_.summary) {
            totals_.at(key.first).apply(change);
            changed_ = true;
        } else if (staged_) {
            // Only private file output can be discarded after a bad final
            // checksum. Indexed moves have already been paired.
            *staged_ << change_json(key, change) << '\n';
            changed_ = true;
        } else {
            rows_.push_back(Row{key, change});
        }
    }

    template<class Revisit>
    bool finish(std::ostream& out, Revisit revisit) {
        if (index_) index_->verify_end();
        if (pair_moves_) mark_moves(rows_, revisit);
        for (const auto& row : rows_) {
            if (row.consumed) continue;
            if (pair_moves_ && endpoint(row.change) &&
                !options_.accepts(row.change, row.source != nullptr)) continue;
            changed_ = true;
            if (options_.summary)
                totals_.at(row.key.first).apply(row.change, row.source != nullptr);
            else if (row.source)
                out << move_json(row.key, row.source->key.second,
                                 *row.source->change.before, *row.change.after) << '\n';
            else
                out << change_json(row.key, row.change) << '\n';
        }
        for (const auto& [root, total] : totals_) out << total.json(root) << '\n';
        return changed_;
    }
};

} // namespace

WatchSummary::WatchSummary(const Selector& selected, const ReportOptions& options,
                           const Entries& initial)
    : selected_(selected), options_(options) {
    for (const auto& label : selected_.labels()) totals_.try_emplace(label);
    for (const auto& [key, entry] : initial)
        if (selected_.matches(key)) totals_.at(key.first).count(entry);
}

uint64_t WatchSummary::publish(std::ostream& out, const Changes& settled, uint64_t scan) {
    // Entries in a ready batch have independent quiet clocks. Count the
    // settled changes, never the raw current scan or pending candidates.
    std::map<std::string, Summary> batch;
    for (const auto& [key, change] : settled) {
        if (!selected_.matches(key)) continue;
        auto& row = batch[key.first];
        if (change.before) row.before.count(*change.before);
        if (change.after) row.after.count(*change.after);
        if (options_.accepts(change)) row.apply(change);
    }
    // Remove all old contributions before adding any new ones, so an
    // early addition and a late removal can cancel at the 64-bit limit.
    // Validate the entire poll before releasing even its first root.
    for (auto& [label, row] : batch) {
        auto& totals = totals_.at(label);
        const auto original = totals;
        totals.replace(row.before, row.after);
        row.before = original;
        row.after = totals;
    }
    uint64_t matched = 0;
    for (const auto& [label, row] : batch) {
        if (!row.total()) continue;
        out << row.json(label, scan) << '\n';
        matched += row.total();
    }
    return matched;
}

bool report(std::ostream& out, const Snapshot& before, const Snapshot& after,
            const ReportOptions& options, const Selector& selected) {
    compatible(before.policy, after.policy);
    const auto& a = before.entries;
    const auto& b = after.entries;
    if (!options.moves && !options.summary) {
        // Both maps are complete. Live checks can emit directly.
        bool changed = false;
        differences(a, b, [&](const Key& key, const Change& change) {
            if (!selected.matches(key) || !options.accepts(change)) return;
            changed = true;
            out << change_json(key, change) << '\n';
        });
        return changed;
    }
    auto revisit = [&](auto visit) {
        for (const auto& [key, entry] : a) visit(key, entry, true);
        for (const auto& [key, entry] : b) visit(key, entry, false);
    };
    Report result(selected, options);
    if (options.summary)
        revisit([&](const Key& key, const Entry& entry, bool left) {
            result.observe(key, entry, left);
        });
    differences(a, b, [&](const Key& key, const Change& change) {
        result.note(key, change);
    });
    return result.finish(out, revisit);
}

bool report_files(std::ostream& out, const std::string& before, const std::string& after,
                  const ReportOptions& options, const Selection& selection,
                  const std::string& output, size_t batch) {
    wire::SnapshotReader a(before), b(after);
    Selector selected(selection, a.policy());
    if (output.empty()) return report_streams(out, a, b, options, selected, nullptr, 0);

    Destination destination(output);
    bool changed = false;
    destination.write([&](std::ostream& sink) {
        changed = report_streams(sink, a, b, options, selected, &destination, batch);
    });
    return changed;
}

bool report_streams(std::ostream& out, wire::SnapshotReader& a, wire::SnapshotReader& b,
                    const ReportOptions& options, const Selector& selected,
                    const Destination* staged, size_t batch) {
    bool visited = false;
    auto scan = [&](const wire::PairVisitor& visit) {
        if (visited) {
            a.rewind_verified();
            b.rewind_verified();
        }
        visited = true;
        wire::zip_snapshots(a, b, visit);
    };
    return report_pairs(out, scan, options, selected, staged, batch);
}

bool report_pairs(std::ostream& out, const wire::PairScan& scan, const ReportOptions& options,
                  const Selector& selected, const Destination* staged, size_t batch) {
    std::optional<MoveIndex> index;
    if (batch && options.needs_pairing()) {
        if (!staged) throw Error("batched move inference requires private output");
        index.emplace(scan, selected, *staged, batch);
    }
    Report result(selected, options, staged ? &out : nullptr, index ? &*index : nullptr);
    scan([&](const Key& key, const Entry* before, const Entry* after) {
        if (stop_requested) throw Interrupted{};
        if (before) result.observe(key, *before, true);
        if (after) result.observe(key, *after, false);
        if (!before) result.note(key, Change{std::nullopt, *after});
        else if (!after) result.note(key, Change{*before, std::nullopt});
        else if (*before != *after) result.note(key, Change{*before, *after});
    });
    return result.finish(out, [&](auto visit) {
        scan([&](const Key& key, const Entry* before, const Entry* after) {
            if (stop_requested) throw Interrupted{};
            if (before) visit(key, *before, true);
            if (after) visit(key, *after, false);
        });
    });
}

} // namespace pq
