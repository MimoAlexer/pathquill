#include "runs.hpp"
#include "retry.hpp"

namespace pq::runs {

Run Stack::merge(Run left, Run right) const {
    const bool locations = order_ == Order::locations;
    const auto* context = locations ? "snapshot" : "sorted run";
    const auto limit = std::max(left.line_limit, right.line_limit);
    Source a(std::move(left), context), b(std::move(right), context);
    auto advance = [&](Source& source) { return locations ? source.next_key() : source.next(); };
    return write_run(destination_, [&](auto put) {
        bool first = advance(a), second = advance(b);
        while (first || second) {
            if (locations && first && second && a.key == b.key)
                throw Unstable(display(a.key.second) + ": repeated directory entry across chunks");
            if (!second || (first && (locations ? a.key < b.key : a.line < b.line))) {
                put(a.line);
                first = advance(a);
            } else {
                put(b.line);
                second = advance(b);
            }
        }
    }, limit);
}

void Stack::add(Run run) {
    size_t level = 0;
    while (level < levels_.size() && levels_[level]) {
        run = merge(std::move(*levels_[level]), std::move(run));
        levels_[level++].reset();
    }
    if (level == levels_.size()) levels_.emplace_back();
    levels_[level] = std::move(run);
}

std::optional<Run> Stack::finish() {
    std::optional<Run> final;
    for (auto& run : levels_) {
        if (!run) continue;
        if (final)
            final = merge(std::move(*run), std::move(*final));
        else
            final = std::move(*run);
        run.reset();
    }
    return final;
}

void OrderedReport::add(const Key& key, uint64_t score, const std::string& json) {
    std::string prefix = "Q\t";
    if (largest_) prefix += ordinal(std::numeric_limits<uint64_t>::max() - score) + '\t';
    append(key, std::move(prefix), json);
}

void OrderedReport::add_step(const Key& key, uint64_t step, const std::string& json) {
    if (largest_) throw Error("chronological rows cannot have a ranking limit");
    append(key, "Q\t" + ordinal(step) + '\t', json);
}

void OrderedReport::append(const Key& key, std::string line, const std::string& json) {
    // A tab sorts before any label/hex digit, including on prefix ties.
    // Raw names need hex because they can contain tabs, LF or non-UTF-8.
    // Canonical JSON always escapes controls, leaving the last tab unique.
    line += key.first + '\t' + hex(key.second) + '\t' + json;
    lines_.add(std::move(line));
}

bool OrderedReport::emit(std::ostream& out) {
    auto result = lines_.finish();
    if (!result) return false;
    Source source(std::move(*result), "ordered report");
    uint64_t emitted = 0;
    while (source.next()) {
        // Read the entire run, even after reaching the cutoff. The final
        // read verifies the original checksum, including discarded rows.
        if (largest_ && emitted == largest_) continue;
        const std::string_view row = source.line;
        const auto split = row.rfind('\t');
        if (row.substr(0, 2) != "Q\t" || split == row.npos ||
            split + 1 >= row.size() || row[split + 1] != '{')
            throw Error("invalid temporary ordered report");
        out << row.substr(split + 1) << '\n';
        ++emitted;
    }
    return emitted != 0;
}

} // namespace pq::runs
