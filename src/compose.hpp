#pragma once

#include "format.hpp"

namespace pq {

using Renames = std::map<std::string, std::string>;

// Inputs must all have the same capture filters. Select original labels,
// then apply every rename simultaneously. No stored tree paths are opened.
void compose(std::ostream& out, const Strings& files, const Strings& labels,
             const Renames& renames, const std::string& output);

} // namespace pq
