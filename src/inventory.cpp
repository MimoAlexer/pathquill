#include "inventory.hpp"
#include "kinds.hpp"
#include "parent_groups.hpp"
#include "query_source.hpp"
#include "runs.hpp"

#include <limits>

namespace pq {
namespace {

struct Inventory {
    std::array<uint64_t, entry_kinds.size()> counts{};
    uint64_t entries = 0, bytes = 0;

    void add(const Entry& entry) {
        const auto it = std::find(entry_kinds.begin(), entry_kinds.end(), entry.kind);
        if (it == entry_kinds.end()) throw Error("unknown inventory kind");
        ++counts[static_cast<size_t>(it - entry_kinds.begin())];
        ++entries;
        if (entry.kind == "file") {
            if (entry.size > std::numeric_limits<uint64_t>::max() - bytes)
                throw Error("regular-file bytes exceed the 64-bit inventory limit");
            bytes += entry.size;
        }
    }

    std::string fields() const {
        std::string out = ",\"entries\":" + std::to_string(entries);
        for (size_t i = 0; i < entry_kinds.size(); ++i)
            out += ",\"" + std::string(entry_kinds[i]) + "s\":" + std::to_string(counts[i]);
        return out + ",\"bytes\":" + std::to_string(bytes);
    }

    std::string json(const std::string& label) const {
        return "{\"schema\":\"pathquill.inventory.v1\",\"root\":" + quote(label) + fields() + '}';
    }
};

struct Footprint {
    Key key;
    Inventory contents;

    uint64_t score() const { return contents.bytes; }

    std::string json(unsigned depth) const {
        return "{\"schema\":\"pathquill.footprint.v1\"," + wire::location(key) +
               ",\"depth\":" + std::to_string(depth) + contents.fields() + '}';
    }
};

struct Item {
    Key key;
    Entry entry;

    static std::string json(const Key& location, const Entry& value) {
        return "{\"schema\":\"pathquill.entry.v1\"," + wire::location(location) +
               ',' + wire::fields(value) + '}';
    }

    static bool better(const Item& a, const Item& b) {
        if (a.entry.size != b.entry.size) return a.entry.size > b.entry.size;
        return a.key < b.key;
    }
};

} // namespace

void InventoryOptions::add_digest(std::string digest) {
    // Normalize command-line input only. Saved metadata remains canonical.
    if (digest.size() != 64 || digest.find_first_not_of("0123456789abcdefABCDEF") != std::string::npos)
        throw Error("--sha256 expects exactly 64 hexadecimal digits");
    for (auto& c : digest) {
        if (c >= 'A' && c <= 'F') c = static_cast<char>(c - 'A' + 'a');
    }
    digests.insert(std::move(digest));
}

void InventoryOptions::validate() const {
    for (const auto& kind : kinds) require_entry_kind(kind);
    if (minimum && maximum && *minimum > *maximum)
        throw Error("--min-bytes exceeds --max-bytes");
    if (files_only() && !kinds.empty() &&
        (kinds.size() != 1 || !kinds.count("file")))
        throw Error("size and digest options apply only to regular files");
    if (depth && !summary) throw Error("inspect --depth requires --summary");
    if (largest && summary && !depth) throw Error("inspect --summary --largest requires --depth");
}

bool InventoryOptions::accepts(const Entry& entry) const {
    if (!kinds.empty() && !kinds.count(entry.kind)) return false;
    if (files_only() && entry.kind != "file") return false;
    return (!minimum || entry.size >= *minimum) && (!maximum || entry.size <= *maximum) &&
           (digests.empty() || digests.count(entry.value));
}

bool inspect(std::ostream& out, wire::QuerySource& reader, const Selection& selection,
             const InventoryOptions& options, bool staged, runs::OrderedReport* ordered) {
    options.validate();
    Selector selected(selection, reader.policy());
    if (options.depth) {
        // Each matching entry, even a directory or a dangling link, is
        // charged to its parent once. No entry is charged to itself.
        ParentGroups<Inventory> groups(*options.depth);
        GroupReport<Footprint> rows(*options.depth, options.largest, ordered);
        const auto close = [&](Key key, const Inventory& contents) {
            rows.add(Footprint{std::move(key), contents});
        };
        reader.visit([&](const Key& key, const Entry& entry) {
            if (options.accepts(entry) && selected.matches(key))
                groups.enter(key, close).add(entry);
        });
        groups.finish(close);
        return rows.emit(out);
    }

    std::map<std::string, Inventory> totals;
    if (options.summary)
        for (const auto& root : selected.labels()) totals.try_emplace(root);

    // Plain detail may stream only into a private staging file. Summary
    // is O(roots) and --largest N retains at most N selected rows.
    std::vector<Item> items;
    bool found = false;
    reader.visit([&](const Key& key, const Entry& entry) {
        if (!options.accepts(entry) || !selected.matches(key)) return;
        found = true;
        if (ordered) {
            ordered->add(key, entry.size, Item::json(key, entry));
        } else if (options.summary) {
            totals.at(key.first).add(entry);
        } else if (!options.largest) {
            if (staged) out << Item::json(key, entry) << '\n';
            else items.push_back({key, entry});
        } else {
            // The source is in ascending key order. A later size tie
            // always loses to the worst retained row of the same size.
            if (items.size() == options.largest) {
                if (entry.size <= items.front().entry.size) return;
                std::pop_heap(items.begin(), items.end(), Item::better);
                items.pop_back();
            }
            items.push_back({key, entry});
            std::push_heap(items.begin(), items.end(), Item::better);
        }
    });
    if (ordered) return ordered->emit(out);
    if (options.largest)
        std::sort_heap(items.begin(), items.end(), Item::better);
    for (const auto& row : items) out << Item::json(row.key, row.entry) << '\n';
    for (const auto& [root, inventory] : totals)
        out << inventory.json(root) << '\n';
    return found;
}

} // namespace pq
