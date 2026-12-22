#include "reader.hpp"
#include "interrupt.hpp"
#include "paths.hpp"

namespace pq::wire {

void Hierarchy::accept(const Key& key, const Entry& entry) {
    const auto& [label, path] = key;
    if (key <= previous_) throw Error("duplicate or unsorted entry");
    if (!std::binary_search(policy_.roots.begin(), policy_.roots.end(), label))
        throw Error("unknown root");
    if (path.empty() || path.back() == '/' || !filters_->includes(path))
        throw Error("invalid or unselected path");

    if (previous_.first != label) {
        lengths_.clear();
    } else {
        const auto& prior = previous_.second;
        auto mismatch = std::mismatch(prior.begin(), prior.end(), path.begin(), path.end());
        auto common = static_cast<size_t>(mismatch.first - prior.begin());
        // For directory P, all descendants are in [P+'/', P+'0'). A name
        // like P+'!' must retain P for later rows even though it is a sibling.
        // Earlier lengths stay valid whenever the longest valid one survives.
        while (!lengths_.empty()) {
            size_t n = lengths_.back();
            if (n <= common && n < path.size() && static_cast<unsigned char>(path[n]) < '0')
                break;
            lengths_.pop_back();
        }
    }

    path_prefixes(path, [&](std::string_view prefix, bool last) {
        if (filters_->excludes(prefix)) throw Error("excluded path");
        if (!last && filters_->includes(prefix) &&
            !std::binary_search(lengths_.begin(), lengths_.end(), prefix.size()))
            throw Error("missing or non-directory parent");
    });
    if (entry.kind == "dir") lengths_.push_back(path.size());
    previous_ = key;
}

[[noreturn]] void SnapshotReader::problem(const std::exception& e) const {
    throw Error(display(name_) + " line " + std::to_string(line_number_) + ": " + e.what());
}

SnapshotReader::SnapshotReader(const std::string& file)
    : SnapshotReader(file, Input(file)) {}

SnapshotReader::SnapshotReader(const Manifest& file)
    : SnapshotReader(file.name, Input(file)) {}

SnapshotReader::SnapshotReader(const std::string& file, Input&& input)
    : name_(file), input_(std::move(input)) {
    try {
        read_header();
    } catch (const std::exception& e) {
        problem(e);
    }
}

void SnapshotReader::read_header() {
    if (!input_.line(line_, max_header)) throw Error("empty snapshot");
    Cursor h(line_);
    h.expect("{\"schema\":\"pathquill.snapshot.v1\",\"roots\":");
    policy_.roots = h.strings();
    if (policy_.roots.empty()) throw Error("missing roots");
    for (const auto& root : policy_.roots)
        if (!label_ok(root)) throw Error("invalid root label");
    h.expect(",\"include\":");
    policy_.include = h.strings();
    h.expect(",\"exclude\":");
    policy_.exclude = h.strings();
    h.expect(",\"entries\":");
    expected_ = h.number();
    h.expect(",\"sha256\":");
    digest_ = h.digest();
    h.expect("}");
    h.end();
    const auto prefix = header(policy_, expected_);
    if (line_ != sealed(prefix, digest_)) throw Error("noncanonical header");
    hash_.update(prefix + "}\n");
    hierarchy_.emplace(policy_);
}

void SnapshotReader::rewind_verified() {
    const std::string expected = digest();
    try {
        input_.rewind();
        line_number_ = 1;
        seen_ = 0;
        finished_ = false;
        hierarchy_.reset();
        hash_ = Sha256{};
        read_header();
        if (digest_ != expected) throw Error("snapshot changed between comparison passes");
    } catch (const std::exception& e) {
        problem(e);
    }
}

// Staging only. Validate the same file through EOF before publication.
void SnapshotReader::copy_verified(std::ostream& staged) {
    rewind_verified();
    staged << sealed(header(policy_, expected_), digest_) << '\n';
    Key key;
    Entry entry;
    // The staging sink checks cancellation on every buffer flush.
    while (next(key, entry)) staged << line_ << '\n';
}

uint64_t SnapshotReader::verify_remaining() {
    Key key;
    Entry entry;
    while (next(key, entry)) {}
    return seen_;
}

bool SnapshotReader::next(Key& key, Entry& entry) {
    check_interrupt();
    if (finished_) return false;
    ++line_number_;
    try {
        if (!input_.line(line_, max_record)) {
            if (seen_ != expected_) throw Error("truncated snapshot");
            if (hash_.finish() != digest_) throw Error("snapshot checksum mismatch");
            finished_ = true;
            return false;
        }
        if (seen_ >= expected_) throw Error("too many entries");
        parse_entry_row(line_, key, entry);
        hierarchy_->accept(key, entry);
        hash_.update(line_);
        hash_.update("\n");
        ++seen_;
        return true;
    } catch (const std::exception& e) {
        problem(e);
    }
}

} // namespace pq::wire

namespace pq {

Snapshot read_snapshot(const Manifest& file, std::string* digest) {
    wire::SnapshotReader reader(file);
    Snapshot result{reader.policy(), {}};
    Key key;
    Entry entry;
    while (reader.next(key, entry))
        result.entries.emplace_hint(result.entries.end(), std::move(key), std::move(entry));
    if (digest) *digest = reader.digest();
    return result;
}

uint64_t verify_snapshot(const std::string& file) {
    wire::SnapshotReader reader(file);
    return reader.verify_remaining();
}

} // namespace pq
