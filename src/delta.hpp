#pragma once

#include "manifest.hpp"

#include <functional>
#include <ostream>

namespace pq::wire {

struct Edit {
    Key key;
    std::optional<Entry> after;
    void validate(const Entry* current) const;
    Change transition(const Entry* current) const {
        Change result{std::nullopt, after};
        if (current) result.before = *current;
        return result;
    }
};

struct Delta {
    std::string base, target;
    std::vector<Edit> edits;
};

class SnapshotReader;
using StepVisitor = std::function<void(size_t, const Key&, const Change&)>;
// A callback receives provisional changes. The caller must hold all output
// until the entire chain has passed its intermediate and final checks.
void visit_steps(SnapshotReader& base, const Manifests& steps, const StepVisitor& visit);
// Same changes, grouped by sorted key, then by chronological step.
// These too are provisional until the entire function succeeds.
void visit_ordered_steps(SnapshotReader& base, const Manifests& steps, const StepVisitor& visit);

std::string delta_prefix(const std::string& base, const std::string& target, uint64_t count);
std::string delta_row(const Key&, const Entry* after);
Delta read_delta(const Manifest& file);
void encode_delta(std::ostream&, const Delta& delta);

} // namespace pq::wire
