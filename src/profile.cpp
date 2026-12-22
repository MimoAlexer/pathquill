#include "profile.hpp"
#include "query_source.hpp"

namespace pq {
namespace {

Policy verified_filters(wire::SnapshotReader& reader) {
    Key key;
    Entry entry;
    while (reader.next(key, entry)) {}
    const auto& source = reader.policy();
    return Policy{{}, source.include, source.exclude};
}

Strings patterns(Cursor& c) {
    Strings result;
    c.expect("[");
    c.whitespace();
    if (!c.take("]")) {
        for (;;) {
            auto pattern = c.str();
            (void)Glob(pattern); // validate each pattern even after a catch-all
            result.emplace_back(std::move(pattern));
            c.whitespace();
            if (c.take("]")) break;
            c.expect(",");
            c.whitespace();
        }
    }
    std::sort(result.begin(), result.end());
    result.erase(std::unique(result.begin(), result.end()), result.end());
    return result;
}

Policy parse_profile(std::string_view document) {
    // A fixed grammar keeps profile parsing non-recursive and independent
    // of any environment, filesystem search path or external interpreter.
    Cursor c(document);
    c.whitespace();
    c.expect("{");
    bool schema = false, include = false, exclude = false;
    Policy policy;
    for (;;) {
        c.whitespace();
        const auto field = c.str();
        c.whitespace();
        c.expect(":");
        c.whitespace();
        if (field == "schema" && !schema) {
            if (c.str() != "pathquill.filters.v1") throw Error("unsupported filter schema");
            schema = true;
        } else if (field == "include" && !include) {
            policy.include = patterns(c);
            include = true;
        } else if (field == "exclude" && !exclude) {
            policy.exclude = patterns(c);
            exclude = true;
        } else {
            throw Error("unknown or repeated profile field " + display(field));
        }
        c.whitespace();
        if (c.take("}")) break;
        c.expect(",");
    }
    c.whitespace();
    c.end();
    if (!schema || !include || !exclude) throw Error("incomplete filter profile");
    return policy;
}

} // namespace

Policy read_profile(const std::string& file) {
    wire::Input source(file);
    if (source.starts_with("{\"schema\":\"pathquill.snapshot.v1\",")) {
        wire::SnapshotReader donor(file, std::move(source));
        return verified_filters(donor);
    }
    try {
        return parse_profile(source.document(wire::max_header));
    } catch (const std::exception& e) {
        throw Error(display(file) + ": " + e.what());
    }
}

void export_profile(std::ostream& out, wire::QuerySource& source) {
    // The policy is constant across a recording. Validate every selected
    // state even when the requested result contains no inventory rows.
    source.visit();
    const auto& policy = source.policy();
    out << "{\"schema\":\"pathquill.filters.v1\",\"include\":" << wire::array(policy.include)
        << ",\"exclude\":" << wire::array(policy.exclude) << "}\n";
}

void validate_capture_size(const Policy& policy) {
    // Reject unrepresentable policies before opening any live directories.
    // Final serialization also checks the header with its actual row count.
    if (wire::sealed(wire::header(policy, 0), std::string(64, '0')).size() > wire::max_header)
        throw Error("filters and labels exceed the snapshot header size limit");
}

} // namespace pq
