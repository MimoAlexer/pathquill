#pragma once

#include "selection.hpp"

#include <ostream>

namespace pq {
namespace wire { class QuerySource; }

struct LinkOptions {
    Strings statuses;
    bool trace = false, summary = false;
};

// Return true if a reported source link cannot be resolved from the inventory.
bool audit_links(std::ostream&, wire::QuerySource&, const Selection&, const LinkOptions&, bool staged);

} // namespace pq
