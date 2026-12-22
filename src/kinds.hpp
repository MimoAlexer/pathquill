#pragma once

#include "format.hpp"

namespace pq {

// The field order is part of pathquill.inventory.v1.
inline constexpr std::array<std::string_view, 7> entry_kinds{
    "file", "dir", "symlink", "fifo", "socket", "block", "char"
};

inline void require_entry_kind(std::string_view kind) {
    if (std::find(entry_kinds.begin(), entry_kinds.end(), kind) == entry_kinds.end())
        throw Error("unknown entry kind " + display(kind));
}

} // namespace pq
