#pragma once

#include "selection.hpp"
#include "pairs.hpp"

#include <ostream>

namespace pq {
namespace runs { class OrderedReport; }

struct GrowthOptions {
    enum class Direction { either, increase, decrease };
    Direction direction = Direction::either;
    unsigned depth = 1;
    uint64_t minimum = 1, largest = 0;
};

bool growth_pairs(std::ostream&, const wire::PairScan&, const Selector&, const GrowthOptions&,
                  runs::OrderedReport*);

bool growth(std::ostream&, const std::string& before, const std::string& after,
            const Selection&, const GrowthOptions&, runs::OrderedReport*);

} // namespace pq
