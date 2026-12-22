#include "reader.hpp"
#include "delta_reader.hpp"
#include "net_watch.hpp"
#include "scan.hpp"

#include <limits>

namespace pq {

std::string wire::delta_prefix(const std::string& base, const std::string& target, uint64_t count) {
    return "{\"schema\":\"pathquill.delta.v1\",\"base\":" + quote(base) +
           ",\"target\":" + quote(target) + ",\"changes\":" + std::to_string(count);
}

std::string wire::delta_row(const Key& key, const Entry* after) {
    auto out = "{" + location(key);
    if (!after) return out + ",\"op\":\"drop\"}";
    return out + ",\"op\":\"put\"," + fields(*after) + "}";
}

namespace {

using namespace wire;

std::string operation(const Key& key, const std::optional<Entry>& after) {
    return delta_row(key, after ? &*after : nullptr);
}

struct Transition {
    std::string base, target, digest;
    uint64_t changes = 0;
    std::string prefix() const { return delta_prefix(base, target, changes); }
};

Transition parse_transition(const std::string& line) {
    Cursor c(line);
    Transition t;
    c.expect("{\"schema\":\"pathquill.delta.v1\",\"base\":");
    t.base = c.digest();
    c.expect(",\"target\":");
    t.target = c.digest();
    c.expect(",\"changes\":");
    t.changes = c.number();
    c.expect(",\"sha256\":");
    t.digest = c.digest();
    c.expect("}");
    c.end();
    if (line != sealed(t.prefix(), t.digest)) throw Error("noncanonical delta header");
    return t;
}

Edit parse_edit(const std::string& line, Key& last) {
    Cursor c(line);
    Key key;
    parse_location(c, key);
    if (key <= last) throw Error("duplicate or unsorted delta operation");
    last = key;
    c.expect(",\"op\":");
    std::optional<Entry> after;
    if (c.take("\"put\",")) after = parse_fields(c);
    else c.expect("\"drop\"");
    c.expect("}");
    c.end();
    if (line != operation(key, after)) throw Error("noncanonical delta operation");

    return Edit{std::move(key), std::move(after)};
}

// Saved inputs stage changed lines until validation completes. Live checks
// can regenerate each operation from two in-memory maps without allocating a
// third copy of all edits. Both paths use one wire encoder.
template<class Lines>
void emit_delta(std::ostream& out, const std::string& base, const std::string& target,
                uint64_t count, Lines each) {
    const auto prefix = delta_prefix(base, target, count);
    Sha256 hash;
    hash.update(prefix + "}\n");
    each([&](const std::string& line) {
        if (line.size() > max_record) throw Error("delta record too large");
        hash.update(line);
        hash.update("\n");
    });
    out << sealed(prefix, hash.finish()) << '\n';
    each([&](const std::string& line) { out << line << '\n'; });
}

} // namespace

void write_delta(std::ostream& out, const std::string& before, const std::string& after,
                 OutputMode mode) {
    wire::SnapshotReader a(before), b(after);
    write_delta(out, a, b, mode);
}

void write_delta(std::ostream& out, wire::SnapshotReader& a, wire::SnapshotReader& b,
                 OutputMode mode) {
    using namespace wire;
    auto merge = [&](auto accept) {
        merge_snapshots(a, b, [](const Key&, const Entry&, bool) {
            if (stop_requested) throw Interrupted{};
        }, accept);
    };

    // A sparse delta needs just one input pass. Bound encoded operations
    // (including LF) for private staging. The ordinary stdout path must
    // finish validating everything before it can release the first byte.
    constexpr size_t buffered_limit = 1024 * 1024;
    size_t available = buffered_limit;
    uint64_t count = 0;
    bool reread = false;
    Strings edits;
    merge([&](const Key& key, const Change& change) {
        if (count == std::numeric_limits<uint64_t>::max()) throw Error("too many delta operations");
        ++count;
        if (reread) return;
        auto line = operation(key, change.after);
        if (line.size() > max_record) throw Error("delta record too large");
        if (mode == OutputMode::staged) {
            if (line.size() + 1 > available) {
                reread = true;
                Strings{}.swap(edits);
                return;
            }
            available -= line.size() + 1;
        }
        edits.emplace_back(std::move(line));
    });

    // The count precedes the operations in the checksummed byte stream.
    // Large deltas use one pass to hash and another to emit. Both recheck
    // the original input digests through the same open descriptors.
    const auto base = a.digest(), target = b.digest();
    emit_delta(out, base, target, count, [&](auto visit) {
        if (!reread) {
            for (const auto& line : edits) {
                if (stop_requested) throw Interrupted{};
                visit(line);
            }
            return;
        }
        a.rewind_verified();
        b.rewind_verified();
        merge([&](const Key& key, const Change& change) { visit(operation(key, change.after)); });
    });
}

void write_delta(std::ostream& out, const Snapshot& before, const Snapshot& after) {
    compatible(before.policy, after.policy);
    uint64_t count = 0;
    differences(before.entries, after.entries, [&](const Key&, const Change&) { ++count; });
    emit_delta(out, wire::snapshot_digest(before), wire::snapshot_digest(after), count,
        [&](auto visit) {
            differences(before.entries, after.entries, [&](const Key& key, const Change& change) {
                visit(operation(key, change.after));
            });
        });
}

std::string WatchNet::write(std::ostream& out, const std::string& base_digest,
                            const Policy& policy, const Entries& entries) const {
    if (base_digest.empty()) throw Error("missing watch baseline digest");
    auto digest = wire::snapshot_digest(policy, entries);
    emit_delta(out, base_digest, digest, originals_.size(), [&](auto visit) {
        for (const auto& [key, initial] : originals_) {
            if (stop_requested) throw Interrupted{};
            std::optional<Entry> target;
            auto it = entries.find(key);
            if (it != entries.end()) target = it->second;
            if (target == initial) throw Error("redundant watch delta operation");
            visit(operation(key, target));
        }
    });
    return digest;
}

void wire::encode_delta(std::ostream& out, const Delta& delta) {
    emit_delta(out, delta.base, delta.target, delta.edits.size(), [&](auto visit) {
        for (const auto& edit : delta.edits) {
            if (stop_requested) throw Interrupted{};
            visit(operation(edit.key, edit.after));
        }
    });
}

void wire::Edit::validate(const Entry* current) const {
    if (!after && !current) throw Error("drop references a missing entry");
    if (after && current && *after == *current) throw Error("redundant put operation");
}

[[noreturn]] void wire::DeltaReader::problem(const std::exception& error) const {
    throw Error(display(name_) + " line " + std::to_string(line_no_) + ": " + error.what());
}

wire::DeltaReader::DeltaReader(const Manifest& file) : name_(file.name), input_(file) {
    try {
        read_header();
    } catch (const std::exception& error) {
        problem(error);
    }
}

void wire::DeltaReader::read_header() {
    if (!input_.line(line_, max_header)) throw Error("empty delta");
    const auto header = parse_transition(line_);
    base_ = header.base;
    target_ = header.target;
    digest_ = header.digest;
    expected_ = header.changes;
    hash_.update(header.prefix() + "}\n");
}

bool wire::DeltaReader::next(Edit& edit) {
    if (complete_) return false;
    if (stop_requested) throw Interrupted{};
    ++line_no_;
    try {
        if (!input_.line(line_, max_record)) {
            if (seen_ != expected_) throw Error("truncated delta");
            if (hash_.finish() != digest_) throw Error("delta checksum mismatch");
            complete_ = true;
            return false;
        }
        if (seen_ >= expected_) throw Error("too many delta operations");
        ++seen_;
        edit = parse_edit(line_, previous_);
        hash_.update(line_);
        hash_.update("\n");
        return true;
    } catch (const std::exception& error) {
        problem(error);
    }
}

void wire::DeltaReader::rewind_verified() {
    if (!complete_) throw Error("incomplete delta read");
    try {
        const auto original = digest_;
        input_.rewind();
        previous_ = Key{};
        line_no_ = 1;
        seen_ = 0;
        complete_ = false;
        hash_ = Sha256{};
        read_header();
        if (digest_ != original) throw Error("delta changed between comparison passes");
    } catch (const std::exception& error) {
        problem(error);
    }
}

wire::Delta wire::read_delta(const Manifest& file) {
    DeltaReader reader(file);
    Delta delta{reader.base(), reader.target(), {}};
    Edit edit;
    // The declared count is untrusted. Allocate only for actual rows.
    while (reader.next(edit)) delta.edits.emplace_back(std::move(edit));
    return delta;
}

// A materialized endpoint needs only one decoded operation at a time.
// The entire private state is discarded if a later checksum fails.
Snapshot read_baseline(const Manifest& base, const Manifests& steps, std::string* digest) {
    using namespace wire;
    std::string actual;
    auto state = read_snapshot(base, &actual);
    for (size_t i = 0; i < steps.size(); ++i) {
        if (stop_requested) throw Interrupted{};
        DeltaReader delta(steps[i]);
        try {
            if (delta.base() != actual) throw Error("delta does not match the base snapshot");
            Edit edit;
            while (delta.next(edit)) {
                const auto found = state.entries.find(edit.key);
                edit.validate(found == state.entries.end() ? nullptr : &found->second);
                if (edit.after)
                    state.entries.insert_or_assign(std::move(edit.key), std::move(*edit.after));
                else
                    state.entries.erase(found);
            }

            // Validate every intermediate tree. A later operation cannot
            // legitimize a broken parent relationship in an earlier step.
            Hierarchy check(state.policy);
            for (const auto& [key, entry] : state.entries) {
                if (stop_requested) throw Interrupted{};
                check.accept(key, entry);
            }
            actual = snapshot_digest(state);
            if (actual != delta.target()) throw Error("delta target checksum mismatch");
        } catch (const Error& e) {
            throw Error("chain step " + std::to_string(i + 1) + " " + display(steps[i].name) + ": " + e.what());
        }
    }
    base.recheck();
    if (digest) *digest = std::move(actual);
    return state;
}

} // namespace pq
