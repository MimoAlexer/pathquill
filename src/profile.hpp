#pragma once

#include "model.hpp"

#include <ostream>

namespace pq {
namespace wire { class QuerySource; }

// Profiles transport globs only. They never supply roots or physical paths.
Policy read_profile(const std::string& file);
void export_profile(std::ostream&, wire::QuerySource&);
void validate_capture_size(const Policy& policy);
// Evaluate hypothetical names only. Returns true for any name left out.
bool explain(std::ostream&, const Policy&, const Strings& paths);

} // namespace pq
