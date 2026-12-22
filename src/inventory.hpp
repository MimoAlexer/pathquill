#pragma once

#include "selection.hpp"

#include <ostream>
#include <set>

namespace pq {
namespace wire { class QuerySource; }
namespace runs { class OrderedReport; }

struct InventoryOptions {
    std::set<std::string> kinds, digests;
    std::optional<uint64_t> minimum, maximum;
    std::optional<unsigned> depth;
    uint64_t largest = 0;
    bool summary = false;

    bool files_only() const {
        return minimum || maximum || (largest && !depth) || !digests.empty();
    }
    void add_digest(std::string digest);
    void validate() const;
    bool accepts(const Entry& entry) const;
};

// True when at least one entry passes every selector, even in summary mode.
bool inspect(std::ostream&, wire::QuerySource&, const Selection&, const InventoryOptions&,
             bool staged, runs::OrderedReport*);

} // namespace pq
