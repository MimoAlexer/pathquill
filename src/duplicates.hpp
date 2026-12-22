#pragma once

#include "inventory.hpp"

namespace pq {

class Destination;

// The limit controls the number of eligible signatures held in a sorted run.
// Smaller runs permit the same production code to be exercised at boundaries.
inline constexpr size_t duplicate_block = 262144;
struct DuplicatePlan {
    const Destination* staging = nullptr;
    size_t batch = 0;
    size_t block_size = duplicate_block;
};

bool duplicates(std::ostream&, wire::QuerySource&, const Selection&, InventoryOptions,
                const DuplicatePlan& plan = {});

} // namespace pq
