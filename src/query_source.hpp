#pragma once

#include "reader.hpp"
#include "delta.hpp"
#include "pairs.hpp"

#include <functional>

namespace pq::wire {

using FinalVisitor = std::function<void(const Key&, const Entry&)>;

// One snapshot or the endpoint of a verified recording prefix. A visitor
// borrows its arguments only during the call. Values remain provisional
// until visit() returns. Later visits rewind the verified base and recheck
// the recording. Only staged outputs may receive provisional values.
class QuerySource {
    Manifests files_;
    SnapshotReader base_;
    const bool stream_;
    bool visited_ = false;
    void consume(const FinalVisitor&, const StepVisitor&);
public:
    QuerySource(Manifests files, bool stream)
        : files_(std::move(files)), base_(files_.at(0)), stream_(stream) {}
    const Policy& policy() const { return base_.policy(); }
    void visit(const FinalVisitor& visitor = {}) { consume(visitor, {}); }
    // Compare the state through after_scan with this recording's endpoint.
    // A move query may need a second verified pass on the pinned recording.
    void visit_pairs(uint64_t after_scan, const PairVisitor&);
};

} // namespace pq::wire
