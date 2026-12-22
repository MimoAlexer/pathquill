#include "report.hpp"

#include <array>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <optional>
#include <string>
#include <vector>

namespace {

using pq::Change;
using pq::Entry;
using pq::ReportOptions;
constexpr std::array<const char*, 7> kinds{"file", "dir", "symlink", "fifo", "socket", "block", "char"};
constexpr std::array<const char*, 5> events{"added", "removed", "modified", "replaced", "moved"};
enum Event : unsigned { added, removed, modified, replaced, moved };

constexpr unsigned bit(unsigned i) { return 1u << i; }
constexpr unsigned file = bit(0);
std::uint64_t checks = 0, policies = 0;

void require(bool ok, const char* why, unsigned selected = 0, unsigned requested = 0,
             unsigned flags = 0, unsigned row = 0) {
    ++checks;
    if (ok) return;
    std::cerr << "kind event failure (" << why << "), kind mask " << selected
              << ", event mask " << requested << ", flags " << flags << ", case " << row << '\n';
    std::exit(1);
}

struct Example {
    Change change;
    unsigned endpoints;
    Event event;
    bool mode_only = false;
};

std::vector<Example> examples() {
    // Preclassify each case at construction. Neither Change::event() nor
    // the production kind or move helpers participate in the oracle.
    std::array<Entry, kinds.size()> entries;
    for (unsigned i = 0; i < kinds.size(); ++i)
        entries[i] = Entry{kinds[i], 0644, 0, {}};
    entries[0] = Entry{"file", 0644, 5, std::string(64, 'a')};
    entries[2] = Entry{"symlink", 0777, 0, "old"};
    std::vector<Example> rows;
    for (unsigned i = 0; i < entries.size(); ++i) {
        const auto& value = entries[i];
        rows.push_back({{std::nullopt, value}, bit(i), added});
        rows.push_back({{value, std::nullopt}, bit(i), removed});
        auto permissions = value;
        permissions.mode = 0600;
        rows.push_back({{value, permissions}, bit(i), modified, true});
        // Directed replacements must match either endpoint, including
        // special-file pairs with otherwise identical metadata.
        for (unsigned j = 0; j < entries.size(); ++j)
            if (i != j)
                rows.push_back({{value, entries[j]}, bit(i) | bit(j), replaced});
    }

    auto update = entries[0];
    update.value = std::string(64, 'b');
    rows.push_back({{entries[0], update}, file, modified});
    update.mode = 0600;
    update.size = 9;
    rows.push_back({{entries[0], update}, file, modified});
    // Imported inventories compare the size and digest fields independently.
    update.value = entries[0].value;
    rows.push_back({{entries[0], update}, file, modified});
    auto link = entries[2];
    link.value = "new-\xff";
    rows.push_back({{entries[2], link}, bit(2), modified});

    // Pairing passes a destination-only addition to accepts(). A move
    // remains a move even if its two file records differ only by mode.
    auto destination = entries[0];
    destination.mode = 0600;
    rows.push_back({{std::nullopt, destination}, file, moved});
    rows.push_back({{entries[0], destination}, file, moved});
    return rows;
}

void validation() {
    ReportOptions options;
    require(options.kinds.empty() && options.events.empty(), "nonempty defaults");
    options.add_kind("char");
    options.add_event("added");
    const auto saved = options;
    const std::vector<std::string> invalid{
        "", "file ", " File", "FILE", "directory", "link", "device", "files", "pipe",
        "dir,file", "*", "added", "moved", "file\n", std::string("file\0dir", 8), "\xff"
    };
    for (const auto& name : invalid) {
        bool refused = false;
        try { options.add_kind(name); }
        catch (const pq::Error&) { refused = true; }
        require(refused, "invalid kind accepted");
        require(options.kinds == saved.kinds && options.events == saved.events,
                "invalid kind changed selection");
    }
    for (const auto* name : kinds) {
        bool refused = false;
        try { options.add_event(name); }
        catch (const pq::Error&) { refused = true; }
        require(refused, "kind accepted as event");
    }
}

void matrix(const std::vector<Example>& rows) {
    for (unsigned selected = 0; selected < bit(kinds.size()); ++selected) {
        for (unsigned requested = 0; requested < bit(events.size()); ++requested) {
            ReportOptions options;
            // Add in reverse order, twice. Every member must remain active.
            for (unsigned pass = 0; pass < 2; ++pass) {
                for (unsigned i = kinds.size(); i-- > 0;)
                    if (selected & bit(i)) options.add_kind(kinds[i]);
                for (unsigned i = events.size(); i-- > 0;)
                    if (requested & bit(i)) options.add_event(events[i]);
            }
            for (unsigned flags = 0; flags < 8; ++flags) {
                ++policies;
                options.ignore_mode = (flags & 1u) != 0;
                options.moves = (flags & 2u) != 0;
                options.summary = (flags & 4u) != 0;
                bool relevant = false;
                for (unsigned i = 0; i < rows.size(); ++i) {
                    const auto& row = rows[i];
                    const bool hit = (!selected || (selected & row.endpoints)) &&
                                     (!requested || (requested & bit(row.event))) &&
                                     !(options.ignore_mode && row.mode_only);
                    const bool accepted = row.event == moved ? options.accepts(row.change, true)
                                                            : options.accepts(row.change);
                    require(accepted == hit, "selection", selected, requested, flags, i);
                    // Pairing can affect the report only if an unpaired
                    // file endpoint or the resulting move could be visible.
                    if (hit && row.endpoints == file &&
                        (row.event == added || row.event == removed || row.event == moved))
                        relevant = true;
                }
                require(options.needs_pairing() == (options.moves && relevant),
                        "pairing", selected, requested, flags);
            }
        }
    }
}

} // namespace

int main() {
    validation();
    const auto rows = examples();
    matrix(rows);
    std::cout << "kind events: " << rows.size() << " cases, " << policies << " policies, "
              << checks << " checks passed\n";
}
