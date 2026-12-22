#pragma once

#include "format.hpp"
#include "query_source.hpp"

namespace pq::wire {

struct ChainState {
    uint64_t count = 0;
    std::string digest;
};

// Read all inputs in key order twice. A non-null sink must be private
// staging that can be discarded on any validation or write failure.
ChainState stream_chain(SnapshotReader& base, const Manifests& steps, std::ostream* staged,
                        const FinalVisitor& endpoint = {}, const StepVisitor& edits = {});

// A third validated pass emits operations with the now known net checksum.
void stream_squash(SnapshotReader& base, const Manifests& steps, std::ostream& staged,
                   size_t offset, bool reverse);

} // namespace pq::wire
