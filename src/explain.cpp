#include "interrupt.hpp"
#include "paths.hpp"
#include "profile.hpp"
#include "records.hpp"

namespace pq {
namespace {

struct Decision {
    std::string_view name;
    std::optional<size_t> include, exclude;
    std::string_view blocked;
    bool descend = false;

    std::string json(const Policy& policy, const std::string& path) const {
        return "{\"schema\":\"pathquill.explain.v1\",\"path\":" + wire::raw("path", path) +
            ",\"decision\":" + quote(name) +
            ",\"include_pattern\":" + (include ? quote(policy.include[*include]) : "null") +
            ",\"blocked_at\":" + (blocked.empty() ? "null" : wire::raw("blocked_at", blocked)) +
            ",\"exclude_pattern\":" + (exclude ? quote(policy.exclude[*exclude]) : "null") +
            ",\"descend\":" + (descend ? "true" : "false") + "}";
    }
};

Decision classify(const std::string& path, const Policy& policy, const Filters& filters) {
    Decision result;
    path_prefixes(path, [&](std::string_view prefix, bool last) {
        if (!result.name.empty()) return;
        // Mirror live traversal. An excluded ancestor is never entered.
        // An include-restricted walk may also prune a whole prefix before
        // a later component is examined, irrespective of its spelling.
        if (auto index = filters.exclude_index(prefix)) {
            result.name = "excluded";
            result.exclude = index;
            result.blocked = prefix;
            return;
        }
        const bool descend = filters.descendants(prefix);
        if (!last) {
            if (!descend) {
                result.name = "pruned";
                result.blocked = prefix;
            }
            return;
        }
        result.include = filters.include_index(prefix);
        result.name = policy.include.empty() || result.include ? "selected" : "unmatched";
        result.descend = descend;
    });
    return result;
}

} // namespace

bool explain(std::ostream& out, const Policy& policy, const Strings& paths) {
    const Filters filters(policy);
    std::vector<Decision> results;
    results.reserve(paths.size());
    bool omitted = false;
    // No lookup is made for any candidate string, even when it resembles a
    // filename. Validate every argument before the first answer is emitted.
    for (const auto& path : paths) {
        check_interrupt();
        results.push_back(classify(path, policy, filters));
        if (results.back().name != "selected") omitted = true;
    }
    for (size_t i = 0; i < paths.size(); ++i) out << results[i].json(policy, paths[i]) << '\n';
    return omitted;
}

} // namespace pq
