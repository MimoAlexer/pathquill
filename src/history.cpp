#include "delta.hpp"
#include "reader.hpp"
#include "report.hpp"
#include "runs.hpp"
#include "scan.hpp"

#include <variant>

namespace pq {

void HistoryFilter::add_net(std::string name) {
    if (name != "added" && name != "removed" && name != "modified" &&
        name != "replaced" && name != "restored" && name != "transient")
        throw Error("unknown history outcome " + display(name));
    net.insert(std::move(name));
}

namespace {

struct StepHistory {
    EventCounts counts;
    FileTotals before, after;

    void record(const Change& change) {
        counts.apply(change);
        if (change.before) before.count(*change.before);
        if (change.after) after.count(*change.after);
    }

    void include(const StepHistory& edit) {
        counts.combine(edit.counts);
        before.replace({}, edit.before);
        after.replace({}, edit.after);
    }

    std::string json(size_t step, uint64_t scan, const std::string& label) const {
        return "{\"schema\":\"pathquill.history-step.v1\",\"step\":" + std::to_string(step) +
               ",\"scan\":" + (scan ? std::to_string(scan) : "null") +
               ",\"root\":" + quote(label) + "," + counts.json_fields() +
               ",\"files_delta\":" + signed_delta(before.files, after.files) +
               ",\"bytes_delta\":" + signed_delta(before.bytes, after.bytes) + "}";
    }
};

struct PathHistory {
    EventCounts counts;
    size_t first = 0;
    size_t last = 0;
    Change endpoints;
    // A filtered step report defers totals. A transition report keeps
    // each intermediate value once. Other views allocate neither list.
    using Contributions = std::vector<std::pair<size_t, StepHistory>>;
    using Revisions = std::vector<std::pair<size_t, std::optional<Entry>>>;
    std::variant<Contributions, Revisions> details;

    void record(const Change& change, size_t step, HistoryGroup group) {
        if (step <= last) throw Error("unordered steps in history");
        if (!first) {
            first = step;
            endpoints.before = change.before;
            if (group == HistoryGroup::transition) details.emplace<Revisions>();
        } else if (endpoints.after != change.before) {
            throw Error("inconsistent versions in history");
        }
        if (group == HistoryGroup::transition && last)
            std::get<Revisions>(details).emplace_back(last, std::move(endpoints.after));
        if (group == HistoryGroup::step)
            std::get<Contributions>(details).emplace_back(step, StepHistory{}).second.record(change);
        last = step;
        endpoints.after = change.after;
        counts.apply(change);
    }

    std::string_view net() const {
        if (endpoints.before != endpoints.after) return endpoints.event();
        return endpoints.before ? "restored" : "transient";
    }

    std::string json(const Key& key) const {
        return "{\"schema\":\"pathquill.history.v1\"," + wire::location(key) +
               ",\"first_step\":" + std::to_string(first) +
               ",\"last_step\":" + std::to_string(last) + "," + counts.json_fields() +
               ",\"net\":" + quote(net()) + ",\"before\":" + wire::object(endpoints.before) +
               ",\"after\":" + wire::object(endpoints.after) + "}";
    }
};

struct RootHistory {
    EventCounts counts;
    uint64_t paths = 0, restored = 0, transient = 0;

    void include(const PathHistory& path) {
        counts.combine(path.counts);
        ++paths;
        if (path.net() == "restored") ++restored;
        if (path.net() == "transient") ++transient;
    }

    std::string json(const std::string& label, size_t snapshots) const {
        return "{\"schema\":\"pathquill.history-summary.v1\",\"root\":" + quote(label) +
               ",\"snapshots\":" + std::to_string(snapshots) +
               ",\"paths\":" + std::to_string(paths) + "," + counts.json_fields() +
               ",\"net_changes\":" + std::to_string(paths - restored - transient) +
               ",\"restored\":" + std::to_string(restored) +
               ",\"transient\":" + std::to_string(transient) + "}";
    }
};

// Both the ordinary path map and the streamed merge deliver completed
// histories in strict key order. The input ordinal is a compact tiebreaker
// that also works for arbitrary non-UTF-8 path bytes.
class RankedPaths {
    struct Row {
        uint64_t score, ordinal;
        std::string json;
        static bool better(const Row& a, const Row& b) {
            return a.score != b.score ? a.score > b.score : a.ordinal < b.ordinal;
        }
    };
    const size_t limit_;
    runs::OrderedReport* order_;
    std::vector<Row> rows_;
    uint64_t next_ = 0;

public:
    explicit RankedPaths(const HistoryOptions& options)
        : limit_(options.most_changed), order_(options.order) {}

    bool active() const { return limit_ != 0; }

    void add(const Key& key, const PathHistory& path) {
        const auto score = path.counts.total();
        if (order_) {
            order_->add(key, score, path.json(key));
            return;
        }
        if (rows_.size() == limit_) {
            // A later tie cannot displace any retained row of equal rank.
            if (score <= rows_.front().score) return;
            std::pop_heap(rows_.begin(), rows_.end(), Row::better);
            rows_.pop_back();
        }
        if (next_ == std::numeric_limits<uint64_t>::max()) throw Error("too many ranked histories");
        rows_.push_back({score, next_++, path.json(key)});
        std::push_heap(rows_.begin(), rows_.end(), Row::better);
    }

    bool emit(std::ostream& out) {
        if (order_) return order_->emit(out);
        std::sort_heap(rows_.begin(), rows_.end(), Row::better);
        for (const auto& row : rows_) {
            if (stop_requested) throw Interrupted{};
            out << row.json << '\n';
        }
        return !rows_.empty();
    }
};

// Completed paths arrive in ascending root and raw-path order. Appending
// to a step bucket preserves that secondary order without sorting ties.
// The disk-backed version puts the fixed-width step before the same key.
class TransitionRows {
    const bool by_step_;
    runs::OrderedReport* order_;
    std::map<size_t, Strings> steps_;

public:
    explicit TransitionRows(const HistoryOptions& options)
        : by_step_(options.order_by_step), order_(options.order) {}

    void add(std::ostream& out, const Key& key, size_t step, uint64_t scan, const Change& change) {
        auto json = "{\"schema\":\"pathquill.history-transition.v1\",\"step\":" +
                    std::to_string(step) + ",\"scan\":" + (scan ? std::to_string(scan) : "null") +
                    "," + wire::location(key) + ",\"event\":" + quote(change.event()) +
                    ",\"before\":" + wire::object(change.before) +
                    ",\"after\":" + wire::object(change.after) + "}";
        if (!by_step_) out << json << '\n';
        else if (order_) order_->add_step(key, step, json);
        else steps_[step].push_back(std::move(json));
    }

    void finish(std::ostream& out) {
        if (order_) {
            order_->emit(out);
            return;
        }
        for (const auto& group : steps_) {
            for (const auto& row : group.second) {
                if (stop_requested) throw Interrupted{};
                out << row << '\n';
            }
        }
    }
};

class Timeline {
    const HistoryGroup group_;
    const HistoryFilter& filter_;
    const ReportOptions& events_;
    const Manifests& steps_;
    const size_t offset_;
    Selector selected_;
    RankedPaths ranked_;
    TransitionRows transitions_;
    std::map<Key, PathHistory> paths_;
    std::map<std::string, RootHistory> roots_;
    // Allocate only active (step, label) pairs. Fill gaps while emitting
    // to preserve quiet roots and identity steps without a dense matrix.
    std::map<std::pair<size_t, std::string>, StepHistory> activity_;
    bool changed_ = false;

    uint64_t scan_at(size_t step) const {
        if (steps_.empty() || !steps_.front().recording) return 0;
        return Recording::step_scan(steps_[offset_ + step - 1].name);
    }

    // Once the path qualifies, reconstruct adjacent pairs by moving the
    // previous result forward. Even a hidden edit supplies the before
    // value for the next transition. Only visible rows set check status.
    void emit_transitions(std::ostream& out, const Key& key, PathHistory& path) {
        Change current{std::move(path.endpoints.before), std::nullopt};
        auto emit = [&](size_t step, std::optional<Entry>& next) {
            if (stop_requested) throw Interrupted{};
            current.after = std::move(next);
            if (events_.accepts(current)) {
                transitions_.add(out, key, step, scan_at(step), current);
                changed_ = true;
            }
            current.before = std::move(current.after);
        };
        for (auto& [step, entry] : std::get<PathHistory::Revisions>(path.details))
            emit(step, entry);
        emit(path.last, path.endpoints.after);
    }

    void emit_steps(std::ostream& out, size_t snapshots) const {
        const StepHistory quiet;
        auto next = activity_.begin();
        for (size_t step = 1; step < snapshots; ++step) {
            const auto scan = scan_at(step);
            for (const auto& label : selected_.labels()) {
                if (stop_requested) throw Interrupted{};
                const auto active = next != activity_.end() && next->first.first == step &&
                                    next->first.second == label;
                const auto& row = active ? (next++)->second : quiet;
                out << row.json(step, scan, label) << '\n';
            }
        }
    }

    void flush_paths(std::ostream& out) {
        while (!paths_.empty()) {
            // Release each revision list as soon as its contribution is
            // complete, including when queuing chronological output.
            auto node = paths_.extract(paths_.begin());
            const auto& key = node.key();
            auto& path = node.mapped();
            if (stop_requested) throw Interrupted{};
            if (!filter_.matches(path.net(), path.counts.total())) continue;
            if (group_ == HistoryGroup::transition) {
                emit_transitions(out, key, path);
                continue;
            }
            changed_ = true;
            if (group_ == HistoryGroup::step) {
                for (const auto& [step, edit] : std::get<PathHistory::Contributions>(path.details))
                    activity_[{step, key.first}].include(edit);
            } else if (group_ == HistoryGroup::root) {
                roots_.at(key.first).include(path);
            } else if (ranked_.active()) {
                ranked_.add(key, path);
            } else {
                out << path.json(key) << '\n';
            }
        }
    }

public:
    Timeline(const Policy& policy, const HistoryOptions& options,
             const Manifests& steps, size_t offset = 0)
        : group_(options.group), filter_(options.filter), events_(options.events),
          steps_(steps), offset_(offset), selected_(options.selection, policy),
          ranked_(options), transitions_(options) {
        if (group_ == HistoryGroup::root)
            for (const auto& label : selected_.labels()) roots_.try_emplace(label);
    }

    void record(size_t step, const Key& key, const Change& change) {
        if (!selected_.matches(key)) return;
        // Keep the original per-step fast path when a path's final
        // outcome and number of transitions cannot affect its inclusion.
        if (group_ == HistoryGroup::step && !filter_.active()) {
            changed_ = true;
            activity_[{step, key.first}].record(change);
            return;
        }
        paths_[key].record(change, step, group_);
    }

    void record_ordered(std::ostream& out, size_t step, const Key& key, const Change& change) {
        // A sorted merge has finished the preceding path when the next
        // key arrives. Only private detail output can receive early bytes.
        // Aggregates and ranked rows stay private until the merge verifies.
        if (!paths_.empty() && paths_.begin()->first != key) flush_paths(out);
        record(step, key, change);
    }

    bool emit(std::ostream& out, size_t snapshots) {
        // Finish even the final key before emitting aggregate rows.
        // Reverted paths still represent activity when they match.
        flush_paths(out);
        if (ranked_.active()) return ranked_.emit(out);
        if (group_ == HistoryGroup::transition) transitions_.finish(out);
        if (group_ == HistoryGroup::step) {
            emit_steps(out, snapshots);
            return changed_;
        }
        for (const auto& [label, root] : roots_)
            out << root.json(label, snapshots) << '\n';
        return changed_;
    }
};

} // namespace

bool history(std::ostream& out, const Manifests& files, const Manifests& steps,
             const HistoryOptions& options) {
    const bool recording = !files.empty() && files.front().recording;
    if (options.stream_steps && ((!recording && steps.empty()) ||
            (((options.group == HistoryGroup::path && !options.most_changed) ||
              options.group == HistoryGroup::transition) &&
             options.output != OutputMode::staged)))
        throw Error("streamed history requires delta steps and an aggregate, ranking or private output");
    if (recording || !steps.empty()) {
        if (files.size() != 1) throw Error("history --step expects one base snapshot");
        wire::SnapshotReader base(files.front());
        // The selected prefix (and its seal) always starts at the base.
        // Earlier steps establish the state at the start of the window.
        // Only reporting skips them. Every delta still has to validate.
        const auto offset = steps_through(steps, options.after_scan);
        Timeline result(base.policy(), options, steps, offset);
        if (steps.empty()) {
            base.verify_remaining();
        } else if (options.stream_steps) {
            wire::visit_ordered_steps(base, steps, [&](size_t step, const Key& key, const Change& change) {
                if (step > offset) result.record_ordered(out, step - offset, key, change);
            });
        } else {
            wire::visit_steps(base, steps, [&](size_t step, const Key& key, const Change& change) {
                if (step > offset) result.record(step - offset, key, change);
            });
        }
        files.front().recheck();
        // An identity delta contributes an observation even without edits.
        return result.emit(out, steps.size() - offset + 1);
    }

    if (files.size() < 2) throw Error("history requires at least two snapshots");
    std::optional<Timeline> result;
    std::string previous_digest;
    // Revalidate the intermediate digest on its second read, so an input
    // changed during the command cannot splice incompatible observations.
    for (size_t step = 1; step < files.size(); ++step) {
        wire::SnapshotReader before(files[step - 1]), after(files[step]);
        if (!result) result.emplace(before.policy(), options, steps);
        wire::merge_snapshots(before, after, [](const Key&, const Entry&, bool) {},
            [&](const Key& key, const Change& change) { result->record(step, key, change); });
        if (!previous_digest.empty() && before.digest() != previous_digest)
            throw Error("intermediate snapshot changed during history");
        previous_digest = after.digest();
    }
    return result->emit(out, files.size());
}

} // namespace pq
