#pragma once

#include "glob.hpp"

#include <openssl/evp.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <limits>
#include <map>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace pq {

using Error = std::runtime_error;
using Strings = std::vector<std::string>;
using Roots = std::map<std::string, std::string>;
using Key = std::pair<std::string, std::string>; // logical root and byte path

inline std::string hex(std::string_view bytes) {
    static constexpr char digits[] = "0123456789abcdef";
    std::string out;
    out.reserve(bytes.size() * 2);
    for (unsigned char c : bytes) {
        out += digits[c >> 4];
        out += digits[c & 15];
    }
    return out;
}

// Always use the platform implementation. A digest is an integrity check,
// never an assertion about who created the input.
class Sha256 {
    std::unique_ptr<EVP_MD_CTX, decltype(&EVP_MD_CTX_free)> ctx_{
        EVP_MD_CTX_new(), &EVP_MD_CTX_free};
public:
    Sha256() {
        if (!ctx_ || EVP_DigestInit_ex(ctx_.get(), EVP_sha256(), nullptr) != 1)
            throw Error("cannot initialize SHA-256");
    }
    void update(std::string_view bytes) {
        if (EVP_DigestUpdate(ctx_.get(), bytes.data(), bytes.size()) != 1)
            throw Error("SHA-256 update failed");
    }
    std::string finish() {
        std::array<unsigned char, 32> buf{};
        unsigned int n = 0;
        if (EVP_DigestFinal_ex(ctx_.get(), buf.data(), &n) != 1 || n != buf.size())
            throw Error("SHA-256 finalization failed");
        return hex({reinterpret_cast<const char*>(buf.data()), n});
    }
};

inline bool label_ok(std::string_view text) {
    return !text.empty() && text.size() <= 64 && text != "." && text != ".." &&
        text.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")
            == std::string_view::npos;
}

struct Entry {
    std::string kind;
    unsigned mode = 0;
    uint64_t size = 0;
    std::string value; // file digest or exact symlink target
    bool operator==(const Entry& other) const {
        return kind == other.kind && mode == other.mode &&
               size == other.size && value == other.value;
    }
    bool operator!=(const Entry& other) const { return !(*this == other); }
};

using Entries = std::map<Key, Entry>;

struct Policy {
    Strings roots;
    Strings include;
    Strings exclude;
    bool operator==(const Policy& other) const {
        return roots == other.roots && include == other.include && exclude == other.exclude;
    }
};

struct Snapshot {
    Policy policy;
    Entries entries;
};

class Filters {
    std::vector<Glob> include_, exclude_;
    bool unrestricted_prefix_ = false;
    static std::optional<size_t> first(const std::vector<Glob>& globs, std::string_view path) {
        for (size_t i = 0; i < globs.size(); ++i)
            if (globs[i].matches(path)) return i;
        return std::nullopt;
    }
public:
    explicit Filters(const Policy& policy) {
        unrestricted_prefix_ = policy.include.empty();
        for (const auto& p : policy.include) {
            include_.emplace_back(p);
            if (p == "**" || p.compare(0, 3, "**/") == 0) unrestricted_prefix_ = true;
        }
        for (const auto& p : policy.exclude) exclude_.emplace_back(p);
    }
    std::optional<size_t> include_index(std::string_view path) const {
        return first(include_, path);
    }
    std::optional<size_t> exclude_index(std::string_view path) const {
        return first(exclude_, path);
    }
    bool includes(std::string_view path) const {
        return include_.empty() || include_index(path).has_value();
    }
    bool descendants(std::string_view path) const {
        return unrestricted_prefix_ ||
            std::any_of(include_.begin(), include_.end(),
                [&](const Glob& g) { return g.could_match_descendant(path); });
    }
    bool excludes(std::string_view path) const { return exclude_index(path).has_value(); }
};

struct Change {
    std::optional<Entry> before, after;
    std::string_view event() const {
        if (!before) return "added";
        if (!after) return "removed";
        return before->kind == after->kind ? "modified" : "replaced";
    }
};

using Changes = std::map<Key, Change>;

// Merge sorted inputs. This also gives a stable order for mixed adds/deletes.
template<class Visitor>
void differences(const Entries& a, const Entries& b, Visitor visit) {
    auto i = a.begin();
    auto j = b.begin();
    while (i != a.end() || j != b.end()) {
        if (j == b.end() || (i != a.end() && i->first < j->first)) {
            visit(i->first, Change{i->second, std::nullopt});
            ++i;
        } else if (i == a.end() || j->first < i->first) {
            visit(j->first, Change{std::nullopt, j->second});
            ++j;
        } else {
            if (i->second != j->second)
                visit(i->first, Change{i->second, j->second});
            ++i;
            ++j;
        }
    }
}

// Limits count paths in the two output sets of a single observation.
// A baseline can be larger. Report filtering happens only after acceptance.
struct DebounceLimits {
    static constexpr uint64_t unlimited = std::numeric_limits<uint64_t>::max();
    uint64_t pending = unlimited;
    uint64_t settled = unlimited;
};

// Per-observation path counts, filled only after the whole poll succeeds.
struct DebounceStats {
    uint64_t started = 0, updated = 0, canceled = 0;
    uint64_t pending = 0, settled = 0, forced = 0;
};

// Pending changes refer to the last settled value. The report can hide it.
// Returning to that value cancels a burst. Unrelated paths have independent
// deadlines, so one noisy writer cannot starve quiet paths.
class Debouncer {
public:
    using Clock = std::chrono::steady_clock;
    using Time = Clock::time_point;
    using Delay = std::chrono::milliseconds;
private:
    struct Pending {
        Change change;
        Time since; // first observation of the current candidate
        Time first; // first observation away from the settled value
    };
    Entries published_;
    std::map<Key, Pending> pending_;
    Delay delay_, max_delay_;
    DebounceLimits limits_;
public:
    Debouncer(Entries initial, Delay delay, Delay max_delay = Delay::zero(),
              DebounceLimits limits = {})
        : published_(std::move(initial)), delay_(delay), max_delay_(max_delay), limits_(limits) {}

    size_t pending_count() const { return pending_.size(); }

    Entries release_settled() && {
        if (!pending_.empty()) throw Error("unsettled state has no checkpoint");
        return std::move(published_);
    }

    Changes observe(const Entries& now, Time time, bool recovered = false,
                    DebounceStats* metrics = nullptr) {
        DebounceStats counts;
        // Pending keys missing from the new difference set have reverted.
        // Count them without a second traversal or a copied set of keys.
        counts.canceled = pending_.size();
        std::map<Key, Pending> next;
        Changes ready;
        differences(published_, now, [&](const Key& key, const Change& change) {
            auto it = pending_.find(key);
            // A long recovery gap cannot count toward a quiet period.
            // Preserve the original maximum deadline of a pending burst.
            const bool same = it != pending_.end() && it->second.change.after == change.after;
            auto since = !recovered && same ? it->second.since : time;
            if (metrics) {
                if (it == pending_.end()) {
                    ++counts.started;
                } else {
                    --counts.canceled;
                    if (!same) ++counts.updated;
                }
            }
            // A fresh candidate resets the quiet clock only. Going back to
            // the settled value drops the key from differences entirely,
            // canceling both clocks before a future burst.
            auto first = it == pending_.end() ? time : it->second.first;
            // Check before allocating a slot. The previous maps are still
            // intact, so failure after any number of accepted candidates
            // cannot settle part of this observation or reset a deadline.
            const bool quiet = time - since >= delay_;
            if (quiet || (max_delay_ != Delay::zero() && time - first >= max_delay_)) {
                if (metrics && !quiet) ++counts.forced;
                if (ready.size() >= limits_.settled)
                    throw Error("watch would exceed --limit-settled " + std::to_string(limits_.settled));
                ready.emplace(key, change);
            } else {
                if (next.size() >= limits_.pending)
                    throw Error("watch would exceed --limit-pending " + std::to_string(limits_.pending));
                next.emplace(key, Pending{change, since, first});
            }
        });
        pending_.swap(next);
        for (const auto& [key, change] : ready) {
            if (change.after) published_[key] = *change.after;
            else published_.erase(key);
        }
        if (metrics) {
            counts.pending = pending_.size();
            counts.settled = ready.size();
            *metrics = counts;
        }
        return ready;
    }
};

} // namespace pq
