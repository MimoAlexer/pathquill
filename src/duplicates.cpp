#include "duplicates.hpp"
#include "query_source.hpp"
#include "runs.hpp"

#include <charconv>

#include <deque>
#include <limits>

namespace pq {
namespace {

// Keep the full, already validated SHA-256 in 32 bytes. A matching length
// and every digest byte must agree.
struct Group {
    uint64_t size;
    std::array<unsigned char, 32> digest{};
    uint64_t copies = 1;
    bool earlier = false;

    explicit Group(const Entry& entry) : size(entry.size) {
        auto digit = [](char c) { return c <= '9' ? c - '0' : c - 'a' + 10; };
        for (size_t i = 0; i < digest.size(); ++i) {
            digest[i] = static_cast<unsigned char>(
                16 * digit(entry.value[2 * i]) + digit(entry.value[2 * i + 1]));
        }
    }

    bool operator<(const Group& other) const {
        return size != other.size ? size < other.size : digest < other.digest;
    }
};

using Block = std::vector<Group>;

// Count local runs in place. No second vector or table proportional to the
// number of eligible paths is needed, even with widely duplicated content.
void collapse(Block& block) {
    std::sort(block.begin(), block.end());
    size_t used = 0;
    for (size_t i = 0; i < block.size(); ++i) {
        if (used && !(block[used - 1] < block[i])) {
            ++block[used - 1].copies;
        } else {
            block[used++] = block[i];
        }
    }
    block.erase(block.begin() + static_cast<Block::difference_type>(used), block.end());
}

Group* lookup(Block& block, const Entry& entry) {
    const Group key(entry);
    const auto it = std::lower_bound(block.begin(), block.end(), key);
    if (it == block.end() || key < *it) return nullptr;
    return &*it;
}

struct Summary {
    uint64_t files = 0, bytes = 0, groups = 0, members = 0, extra_bytes = 0;

    void add(uint64_t size) {
        if (size > std::numeric_limits<uint64_t>::max() - bytes)
            throw Error("regular-file bytes exceed the 64-bit duplicate summary limit");
        bytes += size;
    }

    void print(std::ostream& out) const {
        out << "{\"schema\":\"pathquill.duplicates.v1\",\"files\":" << files
            << ",\"bytes\":" << bytes << ",\"groups\":" << groups
            << ",\"duplicate_paths\":" << members
            << ",\"extra_paths\":" << members - groups
            << ",\"extra_bytes\":" << extra_bytes << "}\n";
    }
};

std::string member(const Key& key, const Entry& entry, uint64_t copies) {
    return "{\"schema\":\"pathquill.duplicate.v1\"," + wire::location(key) +
           ",\"size\":" + std::to_string(entry.size) + ",\"sha256\":" + quote(entry.value) +
           ",\"copies\":" + std::to_string(copies) + "}";
}

// Sort fixed-width original ordinals with each signature. The external
// sort never needs a path or a copy of the complete inventory.
using runs::ordinal_width;
constexpr size_t size_offset = 2 + 64 + 1; // D, tab, 64 digest digits, tab
constexpr size_t copies_offset = 2 + ordinal_width + 1; // I, tab, position, tab

std::string_view signature(std::string_view row) {
    const auto split = row.rfind('\t');
    if (row.size() < size_offset + 2 + ordinal_width || row.substr(0, 2) != "D\t" ||
        split != row.size() - ordinal_width - 1 || row[size_offset - 1] != '\t')
        throw Error("invalid temporary duplicate signature");
    return row.substr(0, split);
}

uint64_t number(std::string_view value) {
    uint64_t n = 0;
    const auto end = value.data() + value.size();
    const auto parsed = std::from_chars(value.data(), end, n);
    if (parsed.ec != std::errc{} || parsed.ptr != end)
        throw Error("invalid temporary duplicate count");
    return n;
}

template<class Emit>
void count_groups(runs::Source& files, Summary& totals, bool summary, Emit emit) {
    std::string key;
    uint64_t copies = 0;
    auto close_group = [&] {
        if (!copies) return;
        if (copies > 1) {
            ++totals.groups;
            totals.members += copies;
            if (summary) {
                const auto size = number(std::string_view(key).substr(size_offset));
                totals.extra_bytes += (copies - 1) * size;
            }
        }
        if (!summary) emit("C\t" + std::to_string(copies) + "\t" + key);
    };
    while (files.next()) {
        const auto value = signature(files.line);
        if (value != key) {
            close_group();
            key = value;
            copies = 0;
        }
        ++copies;
    }
    close_group();
}

// Join the counted groups back to their members. Even a group containing
// every file has only a count and one active signature in memory.
std::optional<runs::Run> order_members(runs::Source& files, runs::Run counts,
                                        const Destination& destination, size_t batch) {
    runs::Source groups(std::move(counts), "duplicate counts");
    runs::SortedLines matches(destination, batch);
    files.rewind();
    uint64_t remaining = 0, copies = 0;
    std::string_view key;
    while (files.next()) {
        if (!remaining) {
            if (!groups.next() || groups.line.compare(0, 2, "C\t") != 0)
                throw Error("missing temporary duplicate counts");
            const auto split = groups.line.find('\t', 2);
            if (split == std::string::npos) throw Error("invalid temporary group");
            const auto row = std::string_view(groups.line);
            remaining = copies = number(row.substr(2, split - 2));
            key = row.substr(split + 1);
        }
        if (!remaining || key != signature(files.line))
            throw Error("temporary duplicate counts disagree with sorted files");
        if (copies > 1)
            matches.add("I\t" + files.line.substr(key.size() + 1) + "\t" + std::to_string(copies));
        --remaining;
    }
    if (remaining || groups.next()) throw Error("leftover temporary duplicate counts");
    return matches.finish();
}

bool external(std::ostream& out, wire::QuerySource& reader, const Selector& selected,
              const InventoryOptions& options, const Destination& destination, size_t batch) {
    Summary total;
    auto eligible = [&](const Key& key, const Entry& entry) {
        return options.accepts(entry) && selected.matches(key);
    };
    auto gather = [&] {
        runs::SortedLines sorted(destination, batch);
        reader.visit([&](const Key& key, const Entry& entry) {
            runs::active();
            if (!eligible(key, entry)) return;
            if (options.summary) total.add(entry.size);
            sorted.add("D\t" + entry.value + "\t" + std::to_string(entry.size) +
                       "\t" + runs::ordinal(total.files++));
        });
        return sorted.finish();
    };

    std::optional<runs::Run> ordered;
    if (auto run = gather()) {
        runs::Source files(std::move(*run), "duplicate signatures");
        if (options.summary) {
            count_groups(files, total, true, [](const std::string&) {});
        } else {
            auto counts = runs::write_run(destination, [&](auto put) {
                count_groups(files, total, false, put);
            });
            if (total.groups)
                ordered = order_members(files, std::move(counts), destination, batch);
        }
    }
    if (options.summary) total.print(out);
    else if (total.groups) {
        if (!ordered || ordered->count != total.members)
            throw Error("wrong number of duplicate paths");
        runs::Source matches(std::move(*ordered), "duplicate ordinals");
        bool more = matches.next();
        uint64_t position = 0;
        reader.visit([&](const Key& key, const Entry& entry) {
            runs::active();
            if (!eligible(key, entry)) return;
            const auto current = position++;
            if (!more) return;
            const auto row = std::string_view(matches.line);
            if (row.size() <= copies_offset || row.substr(0, 2) != "I\t" ||
                row[copies_offset - 1] != '\t')
                throw Error("invalid temporary duplicate ordinal");
            const auto index = number(row.substr(2, ordinal_width));
            if (index < current) throw Error("unordered duplicate ordinals");
            if (index != current) return;
            const auto copies = number(row.substr(copies_offset));
            if (copies < 2 || copies > total.files) throw Error("invalid duplicate multiplicity");
            out << member(key, entry, copies) << '\n';
            more = matches.next();
        });
        if (more || position != total.files) throw Error("incomplete duplicate index");
    }
    return total.groups != 0;
}

bool by_block(std::ostream& out, wire::QuerySource& reader, const Selector& selected,
              const InventoryOptions& options, size_t block_size, bool staged) {
    Summary total;
    // Every revisit validates all original records and the pinned digest.
    // The ordinal counts only eligible files, independent of skipped rows.
    auto scan = [&](auto visit) {
        uint64_t ordinal = 0;
        reader.visit([&](const Key& key, const Entry& entry) {
            runs::active();
            if (!options.accepts(entry) || !selected.matches(key)) return;
            visit(ordinal, key, entry);
            ++ordinal;
        });
        return ordinal;
    };

    Block block;
    std::deque<std::string> rows;
    uint64_t start = 0;
    do {
        block.clear();
        total.files = scan([&](uint64_t index, const Key&, const Entry& entry) {
            if (options.summary && !start) total.add(entry.size);
            if (index >= start && block.size() < block_size)
                block.emplace_back(entry);
        });
        const uint64_t end = start + block.size();
        collapse(block);

        if (total.files > block_size) {
            // For several blocks, local counts are insufficient. Recount
            // across all eligible files and let only the first block that
            // contains this group contribute to the global summary.
            for (auto& group : block) group.copies = 0;
            scan([&](uint64_t index, const Key&, const Entry& entry) {
                if (auto* group = lookup(block, entry)) {
                    ++group->copies;
                    if (index < start) group->earlier = true;
                }
            });
        }

        bool found = false;
        for (const auto& group : block) {
            if (group.copies < 2) continue;
            found = true;
            if (group.earlier) continue;
            ++total.groups;
            total.members += group.copies;
            // The checked total of all eligible bytes bounds this subset.
            if (options.summary) total.extra_bytes += (group.copies - 1) * group.size;
        }
        if (found && !options.summary) {
            // Emit each qualifying path once, in original raw byte order.
            // Stage matches until even the final read passes its checksum.
            scan([&](uint64_t index, const Key& key, const Entry& entry) {
                if (index < start || index >= end) return;
                const auto* group = lookup(block, entry);
                if (!group) throw Error("duplicate group missing during reread");
                if (group->copies < 2) return;
                if (staged) out << member(key, entry, group->copies) << '\n';
                else rows.push_back(member(key, entry, group->copies));
            });
        }
        start = end;
    } while (start < total.files);

    if (options.summary) total.print(out);
    for (const auto& row : rows) out << row << '\n';
    return total.groups != 0;
}

} // namespace

bool duplicates(std::ostream& out, wire::QuerySource& reader, const Selection& selection,
                InventoryOptions options, const DuplicatePlan& plan) {
    if (!plan.block_size || plan.block_size > duplicate_block)
        throw Error("invalid grouping block size");
    if (!options.minimum) options.minimum = 1;
    options.validate();
    const Selector selected(selection, reader.policy());
    if (plan.batch) {
        if (!plan.staging) throw Error("batched duplicate grouping requires private output");
        return external(out, reader, selected, options, *plan.staging, plan.batch);
    }
    return by_block(out, reader, selected, options, plan.block_size, plan.staging != nullptr);
}

} // namespace pq
