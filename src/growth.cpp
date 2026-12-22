#include "growth.hpp"
#include "reader.hpp"
#include "parent_groups.hpp"

#include <limits>

namespace pq {
namespace {

struct Side {
    uint64_t files = 0, bytes = 0;
    void count(const Entry* entry) {
        if (!entry || entry->kind != "file") return;
        if (entry->size > std::numeric_limits<uint64_t>::max() - bytes)
            throw Error("regular-file bytes exceed the 64-bit growth bucket limit");
        ++files;
        bytes += entry->size;
    }
};

struct Counts {
    Side before, after;
    bool shrank() const { return before.bytes > after.bytes; }
    uint64_t magnitude() const {
        return shrank() ? before.bytes - after.bytes : after.bytes - before.bytes;
    }
};

struct Row {
    Key key;
    Counts counts;

    uint64_t score() const { return counts.magnitude(); }

    std::string json(unsigned depth) const {
        return "{\"schema\":\"pathquill.growth.v1\"," + wire::location(key) +
            ",\"depth\":" + std::to_string(depth) +
            ",\"files_before\":" + std::to_string(counts.before.files) +
            ",\"files_after\":" + std::to_string(counts.after.files) +
            ",\"bytes_before\":" + std::to_string(counts.before.bytes) +
            ",\"bytes_after\":" + std::to_string(counts.after.bytes) +
            ",\"bytes_delta\":" + (counts.shrank() ? "-" : "") +
            std::to_string(counts.magnitude()) + "}";
    }
};

} // namespace

bool growth(std::ostream& out, const std::string& before, const std::string& after,
            const Selection& selection, const GrowthOptions& options, runs::OrderedReport* ordered) {
    wire::SnapshotReader a(before), b(after);
    Selector selected(selection, a.policy());
    auto scan = [&](const wire::PairVisitor& visit) { wire::zip_snapshots(a, b, visit); };
    return growth_pairs(out, scan, selected, options, ordered);
}

bool growth_pairs(std::ostream& out, const wire::PairScan& scan, const Selector& selected,
                  const GrowthOptions& options, runs::OrderedReport* ordered) {
    ParentGroups<Counts> groups(options.depth);
    GroupReport<Row> rows(options.depth, options.largest, ordered);
    const auto close = [&](Key key, const Counts& counts) {
        using Direction = GrowthOptions::Direction;
        if (counts.magnitude() < options.minimum ||
            (options.direction == Direction::increase && counts.shrank()) ||
            (options.direction == Direction::decrease && !counts.shrank())) return;
        rows.add(Row{std::move(key), counts});
    };
    scan([&](const Key& key, const Entry* left, const Entry* right) {
        if ((!left || left->kind != "file") && (!right || right->kind != "file")) return;
        if (!selected.matches(key)) return;
        auto& counts = groups.enter(key, close);
        counts.before.count(left);
        counts.after.count(right);
    });
    groups.finish(close);
    return rows.emit(out);
}

} // namespace pq
