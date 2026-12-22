#pragma once

#include <cstddef>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace pq {

// Match complete, root-relative paths. Both patterns and names use raw bytes,
// so locale, dotfiles and ill-formed UTF-8 never change the matching rules.
class Glob {
    using View = std::string_view;
    std::vector<std::string> parts_;

    static View take_part(View& rest) noexcept {
        const auto slash = rest.find('/');
        const View part = rest.substr(0, slash);
        rest.remove_prefix(slash == View::npos ? rest.size() : slash + 1);
        return part;
    }

    static bool valid_path(View path) noexcept {
        if (path.empty() || path.back() == '/' || path.find('\0') != View::npos)
            return false;
        while (!path.empty()) {
            const auto part = take_part(path);
            if (part.empty() || part == "." || part == "..")
                return false;
        }
        return true;
    }

    // The same wildcard algorithm runs over components (**) and bytes (*).
    // Try the empty match first. When a suffix fails, let the latest star
    // absorb one more token. Older stars never need revisiting: any extra
    // tokens before this suffix could also be absorbed by the latest star.
    // No recursion, no allocations while matching, O(pattern bytes * path
    // bytes) worst case, constant auxiliary space.
    template<class Pattern, class Star, class Take, class Accept>
    static bool sequence(const Pattern& pattern, View input, Star star,
                         Take take, Accept accept) noexcept {
        std::size_t i = 0;
        std::size_t resume = View::npos;
        View retry;
        while (!input.empty()) {
            if (i < pattern.size() && pattern[i] == star) {
                resume = ++i;
                retry = input;
            } else if (i < pattern.size() && accept(pattern[i], take(input))) {
                ++i;
            } else if (resume != View::npos) {
                take(retry);
                input = retry;
                i = resume;
            } else {
                return false;
            }
        }
        while (i < pattern.size() && pattern[i] == star)
            ++i;
        return i == pattern.size();
    }

    static bool segment(View pattern, View name) noexcept {
        return sequence(pattern, name, '*',
            [](View& rest) {
                const auto byte = rest.front();
                rest.remove_prefix(1);
                return byte;
            },
            [](char p, char c) { return p == '?' || p == c; });
    }

public:
    explicit Glob(std::string pattern) {
        View rest(pattern);
        if (!valid_path(rest))
            throw std::invalid_argument("glob must be a normalized, nonempty relative path");
        while (!rest.empty()) {
            const View part = take_part(rest);
            if (part != "**" && part.find("**") != View::npos)
                throw std::invalid_argument("** must occupy an entire glob component");
            if (part == "**" && !parts_.empty() && parts_.back() == "**")
                continue;
            parts_.emplace_back(part);
        }
    }

    bool matches(std::string_view relative_path) const noexcept {
        return valid_path(relative_path)
            && sequence(parts_, relative_path, View("**"), take_part, segment);
    }

    // Could a strict descendant match? The empty prefix is the virtual root.
    // A normal segment must align until the first **, which can absorb the
    // remaining prefix plus a new child. Any unused suffix has a witness:
    // use 'x' for each wildcard, and zero components for any further **.
    bool could_match_descendant(std::string_view prefix) const noexcept {
        if (!prefix.empty() && !valid_path(prefix))
            return false;
        for (const auto& part : parts_) {
            if (prefix.empty() || part == "**")
                return true;
            if (!segment(part, take_part(prefix)))
                return false;
        }
        return false; // The pattern ends at or above this directory.
    }
};

} // namespace pq
