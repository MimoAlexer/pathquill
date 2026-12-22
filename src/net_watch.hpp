#pragma once

#include "model.hpp"

#include <ostream>

namespace pq {

// Debouncing already owns the current settled entries. Keep the original
// value only while it differs, including an explicit absence for new names.
// This state is independent of which changes the report displays.
class WatchNet {
    std::map<Key, std::optional<Entry>> originals_;
public:
    void observe(const Key& key, const Change& change) {
        auto it = originals_.try_emplace(key, change.before).first;
        if (it->second == change.after) originals_.erase(it);
    }

    const auto& originals() const { return originals_; }
    std::string write(std::ostream&, const std::string& base_digest,
                      const Policy&, const Entries&) const;
};

} // namespace pq
