#include "move_index.hpp"

namespace pq {
namespace {

// Input and output are LF-delimited private records. A tab sorts before
// every valid root byte and every hex digit. This preserves byte ordering
// even for prefix labels, names with embedded tabs or LFs and raw paths.
// Every occurrence contributes, including unchanged and hidden copies.
// Only an unoccupied name passing selection can become a move endpoint.
std::optional<runs::Run> occurrences(const wire::PairScan& scan,
                                     const Selector& selected, const Destination& destination,
                                     size_t batch) {
    runs::SortedLines lines(destination, batch);
    scan([&](const Key& key, const Entry* old, const Entry* current) {
        runs::active();
        auto note = [&](const Entry* file, bool before) {
            if (!file || file->kind != "file") return;
            auto row = "S\t" + key.first + "\t" + file->value + "\t" +
                       std::to_string(file->size) + "\t";
            if ((old && current) || !selected.matches(key)) {
                row += "W\t";
            } else if (before) {
                row += "R\t" + hex(key.second) + "\t" + std::to_string(file->mode) + ":" +
                       wire::raw("from_path", key.second);
            } else {
                row += "A\t" + hex(key.second);
            }
            lines.add(std::move(row));
        };
        note(old, true);
        note(current, false);
    });
    return lines.finish();
}

std::string_view field(std::string_view& line) {
    const auto end = line.find('\t');
    if (end == line.npos) throw Error("invalid temporary move field");
    const auto value = line.substr(0, end);
    line.remove_prefix(end + 1);
    return value;
}

// The group never grows beyond one possible pair. Any additional file
// with the same label, length and digest disqualifies that signature.
struct Group {
    std::string signature, label, added, removed, metadata;
    bool ambiguous = false;

    void emit(runs::SortedLines& paths) const {
        if (ambiguous || added.empty() || removed.empty()) return;
        const auto prefix = "P\t" + label + "\t";
        paths.add(prefix + removed + "\tR");
        paths.add(prefix + added + "\tA" + metadata);
    }

    void accept(std::string_view line, runs::SortedLines& paths) {
        const auto full = line;
        if (field(line) != "S") throw Error("invalid temporary move signature");
        const auto root = field(line);
        field(line); // digest
        field(line); // size
        const auto key = full.substr(0, full.size() - line.size());
        if (key != signature) {
            emit(paths);
            signature = key;
            label = root;
            added.clear();
            removed.clear();
            metadata.clear();
            ambiguous = false;
        }
        if (ambiguous) return;
        const auto role = field(line);
        if (role == "W") ambiguous = true;
        else if (role == "A") {
            if (!added.empty()) ambiguous = true;
            else added = line;
        } else if (role == "R") {
            if (!removed.empty()) ambiguous = true;
            else {
                removed = field(line);
                metadata = line;
            }
        } else {
            throw Error("invalid temporary move role");
        }
    }
};

std::optional<runs::Run> pair_paths(runs::Run files, const Destination& destination,
                                    size_t batch) {
    runs::Source sorted(std::move(files), "move");
    runs::SortedLines paths(destination, batch);
    Group group;
    while (sorted.next()) group.accept(sorted.line, paths);
    group.emit(paths);
    return paths.finish();
}

} // namespace

MoveIndex::MoveIndex(const wire::PairScan& scan, const Selector& selected,
                     const Destination& destination, size_t batch) {
    auto files = occurrences(scan, selected, destination, batch);
    if (files) {
        auto pairs = pair_paths(std::move(*files), destination, batch);
        if (pairs) {
            rows_.emplace(std::move(*pairs), "move");
            pending_ = rows_->next();
        }
    }
}

IndexedMove MoveIndex::take(const Key& key, const Change& change) {
    if (!pending_) return {};
    const auto prefix = "P\t" + key.first + "\t" + hex(key.second) + "\t";
    const auto order = rows_->line.compare(0, prefix.size(), prefix);
    if (order > 0) return {};
    if (order < 0) throw Error("out-of-order move index");

    Cursor cursor(std::string_view(rows_->line).substr(prefix.size()));
    IndexedMove match;
    if (change.before && !change.after && cursor.take("R")) {
        match.role = IndexedMove::Role::source;
    } else if (!change.before && change.after && cursor.take("A")) {
        match.role = IndexedMove::Role::destination;
        const auto mode = cursor.number();
        if (mode > 07777) throw Error("invalid move source permissions");
        match.old_mode = static_cast<unsigned>(mode);
        cursor.expect(":");
        match.old_path = cursor.raw("from_path");
    } else {
        throw Error("move index disagrees with changes");
    }
    cursor.end();
    pending_ = rows_->next();
    return match;
}

void MoveIndex::verify_end() const {
    if (pending_) throw Error("unconsumed move index");
}

} // namespace pq
