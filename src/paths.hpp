#pragma once

#include "model.hpp"

namespace pq {

inline constexpr size_t max_component_bytes = 255;
inline constexpr size_t max_path_components = 513;

// Snapshot readers and rule explanations agree on the admitted path model.
// Subsequent components still have to be valid after an exclusion decision.
template<class Visit>
void path_prefixes(std::string_view path, Visit visit) {
    if (path.empty() || path.back() == '/') throw Error("expected a normalized relative path");
    size_t depth = 0;
    for (size_t start = 0; start < path.size();) {
        const auto end = path.find('/', start);
        const auto part = path.substr(start, end - start);
        if (++depth > max_path_components || part.empty() || part == "." || part == ".." ||
            part.size() > max_component_bytes || part.find('\0') != part.npos)
            throw Error("invalid path component");
        visit(path.substr(0, end), end == path.npos);
        if (end == path.npos) break;
        start = end + 1;
    }
}

} // namespace pq
