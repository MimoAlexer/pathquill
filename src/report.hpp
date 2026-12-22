#pragma once

#include "format.hpp"
#include "pairs.hpp"
#include "selection.hpp"

#include <ostream>
#include <set>

namespace pq {

struct EventCounts {
    uint64_t added = 0, removed = 0, modified = 0, replaced = 0, moved = 0;
    void apply(const Change&, bool move = false);
    uint64_t total() const { return added + removed + modified + replaced + moved; }
    void combine(const EventCounts&);
    std::string json_fields(bool include_moves = false) const;
};

struct ReportOptions {
    bool moves = false;
    bool summary = false;
    bool ignore_mode = false;
    std::set<std::string, std::less<>> events;
    std::set<std::string, std::less<>> kinds;
    void add_kind(std::string kind);
    void add_event(std::string event);
    bool accepts(const Change&, bool moved = false) const;
    bool needs_pairing() const;
};

// Format a signed difference across the full range of unsigned totals.
std::string signed_delta(uint64_t before, uint64_t after);

struct FileTotals {
    uint64_t files = 0, bytes = 0;
    void count(const Entry&);
    void replace(const FileTotals& removed, const FileTotals& added);
};

// Maintain only selected settled totals. A poll can update these counters
// without an output row when report filtering suppresses changes.
class WatchSummary {
    const Selector& selected_;
    const ReportOptions& options_;
    std::map<std::string, FileTotals> totals_;
public:
    WatchSummary(const Selector&, const ReportOptions&, const Entries& initial);
    // Return the number of selected events across all emitted labels.
    uint64_t publish(std::ostream& out, const Changes& settled, uint64_t scan);
};

// Validate compatible policies first. Return whether any events were observed.
bool report(std::ostream& out, const Snapshot& before, const Snapshot& after,
            const ReportOptions& options, const Selector& selected);

bool report_files(std::ostream& out, const std::string& before, const std::string& after,
                  const ReportOptions&, const Selection&, const std::string& output,
                  size_t batch);

class Destination;
bool report_streams(std::ostream&, wire::SnapshotReader& before, wire::SnapshotReader& after,
                    const ReportOptions&, const Selector&, const Destination* staged, size_t batch);

bool report_pairs(std::ostream&, const wire::PairScan&, const ReportOptions&, const Selector&,
                  const Destination* staged, size_t batch);

enum class HistoryGroup { path, root, step, transition };

struct HistoryFilter {
    std::set<std::string, std::less<>> net;
    uint64_t minimum = 1;
    void add_net(std::string name);
    bool active() const { return !net.empty() || minimum != 1; }
    bool matches(std::string_view outcome, uint64_t changes) const {
        return changes >= minimum && (net.empty() || net.count(outcome));
    }
};

namespace runs { class OrderedReport; }

struct HistoryOptions {
    const Selection& selection;
    const HistoryFilter& filter;
    const ReportOptions& events;
    HistoryGroup group;
    bool stream_steps;
    OutputMode output;
    uint64_t after_scan = 0;
    size_t most_changed = 0;
    runs::OrderedReport* order = nullptr;
    bool order_by_step = false;
};

bool history(std::ostream& out, const Manifests& files, const Manifests& steps,
             const HistoryOptions& options);

} // namespace pq
