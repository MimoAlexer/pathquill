#include "links.hpp"
#include "paths.hpp"
#include "query_source.hpp"
#include "interrupt.hpp"

namespace pq {
namespace {

// Capture filters can omit a directory row while recording a descendant.
// Build such ancestors explicitly. Ordered maps preserve node addresses and
// key views for the lifetime of this index. Entries need no digest or mode.
struct Node {
    const Node* parent = nullptr;
    std::string_view name;
    unsigned depth = 0;
    std::string kind = "dir";
    std::string target;
    std::map<std::string, Node, std::less<>> children;

    Node* add(std::string_view path, const Entry& entry) {
        Node* at = this;
        while (!path.empty()) {
            const auto end = path.find('/');
            auto component = path.substr(0, end);
            auto found = at->children.find(component);
            if (found == at->children.end()) {
                found = at->children.try_emplace(std::string(component)).first;
                found->second.parent = at;
                found->second.name = found->first;
                found->second.depth = at->depth + 1;
            }
            at = &found->second;
            if (end == path.npos) break;
            path.remove_prefix(end + 1);
        }
        at->kind = entry.kind;
        if (at->kind == "symlink") at->target = entry.value;
        return at;
    }

    std::string path(std::string_view tail = {}) const {
        std::vector<std::string_view> parts;
        parts.reserve(depth);
        for (auto at = this; at->parent; at = at->parent)
            parts.push_back(at->name);
        std::string result;
        for (auto it = parts.rbegin(); it != parts.rend(); ++it) {
            if (!result.empty()) result += '/';
            result += *it;
        }
        if (!tail.empty()) {
            if (!result.empty()) result += '/';
            result += tail;
        }
        return result.empty() ? "." : result;
    }
};

enum Status : size_t {
    resolved, missing, unrecorded, absolute, escape, not_directory, cycle, depth_limit, count
};
constexpr std::array<std::string_view, count> names{
    "resolved", "missing", "unrecorded", "absolute", "escape", "not_directory", "cycle",
    "depth_limit"
};

std::array<bool, count> select_statuses(const Strings& requested) {
    std::array<bool, count> allowed{};
    if (requested.empty()) allowed.fill(true);
    for (const auto& name : requested) {
        if (name == "unresolved") {
            std::fill(allowed.begin() + 1, allowed.end(), true);
            continue;
        }
        const auto it = std::find(names.begin(), names.end(), name);
        if (it == names.end()) throw Error("unknown link status " + display(name));
        allowed[static_cast<size_t>(it - names.begin())] = true;
    }
    return allowed;
}

constexpr size_t max_hops = 40;
using Trace = std::array<const Node*, max_hops>;

struct Resolution {
    Status status;
    size_t hops;
    const Node* destination = nullptr;
};

Resolution resolve(const Node& source, const Filters& filters, Trace* trace) {
    // A frame borrows the unconsumed suffix of a single target. In particular
    // there is no concatenation of expanded paths and no filesystem lookup.
    struct Frame {
        const Node* link;
        std::string_view rest;
    };
    std::array<Frame, max_hops> active{};
    size_t depth = 0, hops = 0;
    const Node* current = &source;
    for (;;) {
        if (current->kind == "symlink") {
            // A link may be visited again after its own expansion finished.
            // Only recursive re-entry into an active frame proves a cycle.
            for (size_t i = 0; i < depth; ++i)
                if (active[i].link == current) return {cycle, hops};
            if (hops == active.size()) return {depth_limit, hops};
            // Preserve completed expansions as well as the active stack.
            // A refused cycle or 41st step does not expand a new target.
            if (trace) (*trace)[hops] = current;
            ++hops;
            if (current->target.front() == '/') return {absolute, hops};
            active[depth++] = Frame{current, current->target};
            current = current->parent;
        }

        while (depth && active[depth - 1].rest.empty()) --depth;
        if (!depth) return {resolved, hops, current};
        // Keep the separator until the preceding object resolves. Even a
        // trailing slash, '/.' or '/..' after a file requires a directory.
        if (current->kind != "dir") return {not_directory, hops};
        auto& rest = active[depth - 1].rest;
        if (rest.front() == '/') {
            const auto next = rest.find_first_not_of('/');
            rest.remove_prefix(next == rest.npos ? rest.size() : next);
            continue;
        }
        const auto component = rest.substr(0, rest.find('/'));
        rest.remove_prefix(component.size());
        if (component == ".") continue;
        if (component == "..") {
            if (!current->parent) return {escape, hops};
            current = current->parent;
            continue;
        }
        if (component.size() > max_component_bytes || current->depth >= max_path_components)
            return {unrecorded, hops};
        const auto found = current->children.find(component);
        if (found == current->children.end()) {
            // All preceding components are known captured or implied dirs.
            // If this first absent one was filtered out we cannot conclude
            // anything about the existence of a later matching descendant.
            const auto absent = current->path(component);
            return {filters.includes(absent) && !filters.excludes(absent)
                        ? missing : unrecorded, hops};
        }
        current = &found->second;
    }
}

struct Summary {
    std::array<uint64_t, count> totals{};
    uint64_t links = 0;

    void print(std::ostream& out, const std::string& label) const {
        out << "{\"schema\":\"pathquill.links.v1\",\"root\":" << quote(label)
            << ",\"links\":" << links;
        for (size_t i = 0; i < count; ++i)
            out << ",\"" << names[i] << "\":" << totals[i];
        out << "}\n";
    }
};

void print_trace(std::ostream& out, const Key& source, const Trace& trace, size_t hops) {
    const auto location = wire::location(source);
    for (size_t i = 0; i < hops; ++i) {
        check_interrupt();
        const Node& step = *trace[i];
        out << "{\"schema\":\"pathquill.link-step.v1\"," << location
            << ",\"hop\":" << (i + 1)
            << ",\"link\":" << wire::raw("link", step.path())
            << ",\"target\":" << wire::raw("target", step.target) << "}\n";
    }
}

void detail(std::ostream& out, const Key& key, const Node& source, const Resolution& result) {
    out << "{\"schema\":\"pathquill.link.v1\"," << wire::location(key)
        << ",\"target\":" << wire::raw("target", source.target)
        << ",\"status\":" << quote(names[result.status])
        << ",\"hops\":" << result.hops;
    if (result.destination) {
        out << ",\"resolved_path\":" << wire::raw("resolved_path", result.destination->path())
            << ",\"resolved_kind\":" << quote(result.destination->kind);
    } else {
        out << ",\"resolved_path\":null,\"resolved_kind\":null";
    }
    out << "}\n";
}

} // namespace

bool audit_links(std::ostream& out, wire::QuerySource& reader,
                 const Selection& selection, const LinkOptions& options, bool staged) {
    if (options.trace && options.summary) throw Error("links accepts either --trace or --summary");
    const auto allowed = select_statuses(options.statuses);
    const bool summary = options.summary;
    Selector selected(selection, reader.policy());
    const Filters captured(reader.policy());
    std::map<std::string, Node> roots;
    std::map<std::string, Summary> totals;
    if (summary)
        for (const auto& label : selected.labels()) totals.try_emplace(label);

    // A link cannot resolve into a different logical root. Once the last
    // path in a label is read, a private report can process and release it.
    // Summaries are also safe because their rows wait until verified EOF.
    const bool per_label = summary || staged;
    std::vector<std::pair<Key, const Node*>> sources;
    bool unresolved = false;
    auto flush = [&] {
        for (const auto& [location, source] : sources) {
            check_interrupt();
            Trace trace{};
            const auto result = resolve(*source, captured, options.trace ? &trace : nullptr);
            if (!allowed[result.status]) continue;
            if (result.status != resolved) unresolved = true;
            if (summary) {
                auto& root = totals.at(location.first);
                ++root.links;
                ++root.totals[result.status];
            } else {
                if (options.trace) print_trace(out, location, trace, result.hops);
                detail(out, location, *source, result);
            }
        }
        sources.clear();
        roots.clear();
    };

    const auto& labels = selected.labels();
    reader.visit([&](const Key& key, const Entry& entry) {
        if (per_label && !roots.empty() && roots.begin()->first != key.first) flush();
        if (!std::binary_search(labels.begin(), labels.end(), key.first)) return;
        const auto* node = roots[key.first].add(key.second, entry);
        if (node->kind == "symlink" && selected.matches(key))
            sources.emplace_back(key, node);
    });
    flush();
    for (const auto& [label, value] : totals) value.print(out, label);
    return unresolved;
}

} // namespace pq
