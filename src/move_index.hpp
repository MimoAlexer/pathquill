#pragma once

#include "runs.hpp"
#include "pairs.hpp"
#include "selection.hpp"

namespace pq {

struct IndexedMove {
    enum class Role { unpaired, source, destination };
    Role role = Role::unpaired;
    std::string old_path;
    unsigned old_mode = 0;
};

// Read and verify both inventories, sort file occurrences by signature,
// then sort only confirmed endpoints by path for the second comparison.
class MoveIndex {
    std::optional<runs::Source> rows_;
    bool pending_ = false;

public:
    MoveIndex(const wire::PairScan&, const Selector&,
              const Destination&, size_t batch);
    IndexedMove take(const Key& key, const Change& change);
    void verify_end() const;
};

} // namespace pq
