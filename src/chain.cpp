#include "delta.hpp"
#include "reader.hpp"
#include "scan.hpp"
#include "stream_chain.hpp"

#include <limits>

namespace pq {
namespace {

using Overlay = std::map<Key, std::optional<Entry>>;
// A lower bound needs the previous value of just those keys edited
// later. Whole-chain compaction obtains the original values for free
// from the final base/overlay merge.
struct NetEdits {
    const size_t offset;
    const bool reverse;
    Overlay originals;
    wire::Delta result;

    NetEdits(size_t first, bool backwards) : offset(first), reverse(backwards) {}

    void observe(size_t step, const Key& key, const Entry* prior) {
        if (!offset || step <= offset) return;
        auto [it, first] = originals.try_emplace(key);
        if (first && prior) it->second = *prior;
    }

    void endpoint(const Key& key, const Entry* before, const Entry* after) {
        if (offset) {
            const auto found = originals.find(key);
            if (found == originals.end()) return;
            before = found->second ? &*found->second : nullptr;
        }
        if (before == after || (before && after && *before == *after)) return;
        const auto* value = reverse ? before : after;
        result.edits.push_back(wire::Edit{key, std::nullopt});
        if (value) result.edits.back().after = *value;
    }
};

using State = wire::ChainState;

void increment(uint64_t& count) {
    if (count == std::numeric_limits<uint64_t>::max()) throw Error("snapshot count overflow");
    ++count;
}

void active() {
    if (stop_requested) throw Interrupted{};
}

// Merge the immutable base with the latest operation at each touched path.
// Missing values mask base entries. New names sort alongside ordinary rows.
template<class Visit>
void rows(wire::SnapshotReader& base, const Overlay& overlay, Visit visit,
          NetEdits* net = nullptr) {
    auto it = overlay.begin();
    Key key;
    Entry entry;
    bool present = base.next(key, entry);
    while (present || it != overlay.end()) {
        active();
        if (it == overlay.end() || (present && key < it->first)) {
            visit(key, entry);
            present = base.next(key, entry);
        } else {
            const bool replaces = present && key == it->first;
            // Only the final pass may collect a compact delta. Reverted
            // values and transient paths have no endpoint operation.
            if (net) net->endpoint(it->first, replaces ? &entry : nullptr,
                                   it->second ? &*it->second : nullptr);
            if (it->second) visit(it->first, *it->second);
            ++it;
            if (replaces) present = base.next(key, entry);
        }
    }
}

// The first walk validates the base directly. Further walks validate the
// original descriptor again, plus the hierarchy and digest of the logical
// state formed by applying the overlay. Only a private staging sink may
// receive a final reconstruction before the last checks have passed.
template<class Visit>
void walk(wire::SnapshotReader& base, const Overlay& overlay, const State& state,
          std::ostream* staged, Visit visit, NetEdits* net = nullptr) {
    if (state.digest.empty()) {
        rows(base, overlay, visit);
        return;
    }
    base.rewind_verified();
    const auto prefix = wire::header(base.policy(), state.count);
    const auto sealed = wire::sealed(prefix, state.digest);
    if (sealed.size() > wire::max_header) throw Error("snapshot header too large");
    if (staged) *staged << sealed << '\n';
    wire::Hierarchy hierarchy(base.policy());
    Sha256 hash;
    hash.update(prefix + "}\n");
    uint64_t seen = 0;
    rows(base, overlay, [&](const Key& key, const Entry& entry) {
        hierarchy.accept(key, entry);
        const auto line = wire::row(key, entry);
        if (line.size() > wire::max_record) throw Error("replayed record too large");
        hash.update(line);
        hash.update("\n");
        increment(seen);
        if (staged) *staged << line << '\n';
        visit(key, entry);
    }, net);
    if (seen != state.count || hash.finish() != state.digest)
        throw Error("delta target checksum mismatch");
}

// Check each operation against the prior state, including keys missing
// between two base rows. Count the resulting inventory during the same
// pass so its canonical header is known before hashing the next state.
State advance(wire::SnapshotReader& base, Overlay& overlay, const State& state,
              wire::Delta& delta, size_t step, const wire::StepVisitor& visit, NetEdits* net) {
    auto it = delta.edits.begin();
    uint64_t count = 0;
    auto consume = [&](const Entry* current) {
        active();
        it->validate(current);
        if (net) net->observe(step, it->key, current);
        if (visit) visit(step, it->key, it->transition(current));
        if (it->after) increment(count);
        ++it;
    };
    walk(base, overlay, state, nullptr, [&](const Key& key, const Entry& entry) {
        while (it != delta.edits.end() && it->key < key) consume(nullptr);
        if (it != delta.edits.end() && it->key == key) consume(&entry);
        else increment(count);
    });
    while (it != delta.edits.end()) consume(nullptr);
    if (delta.base != (state.digest.empty() ? base.digest() : state.digest))
        throw Error("delta does not match the base snapshot");

    // A directory and its children may be removed in the same delta. Check
    // the hierarchy only on a complete state, never on a partial edit set.
    for (auto& edit : delta.edits) {
        active();
        overlay.insert_or_assign(std::move(edit.key), std::move(edit.after));
    }
    return State{count, std::move(delta.target)};
}

struct Chain {
    std::string base;
    State target;
};

Chain process(wire::SnapshotReader& base, const Manifests& steps, std::ostream* staged,
              NetEdits* net = nullptr, const wire::StepVisitor& visit = {},
              const wire::FinalVisitor& endpoint = {}) {
    if (steps.empty()) throw Error("expected a base snapshot and at least one delta");
    Overlay overlay;
    State state;
    for (size_t i = 0; i < steps.size(); ++i) {
        active();
        auto delta = wire::read_delta(steps[i]);
        try {
            state = advance(base, overlay, state, delta, i + 1, visit, net);
            if (net && net->offset == i + 1) net->result.base = state.digest;
        } catch (const Error& e) {
            throw Error("chain step " + std::to_string(i + 1) + ": " + e.what());
        }
    }
    walk(base, overlay, state, staged, [&](const Key& key, const Entry& value) {
        if (endpoint) endpoint(key, value);
    }, net);
    active();
    return Chain{base.digest(), std::move(state)};
}

Chain process(const Manifests& files, std::ostream* staged, NetEdits* net = nullptr,
              bool stream = false) {
    if (files.empty()) throw Error("missing base snapshot");
    wire::SnapshotReader base(files.front());
    if (files.size() == 1) {
        // A quiet recording is one real observation with no transitions.
        auto count = base.verify_remaining();
        if (staged) base.copy_verified(*staged);
        return Chain{base.digest(), State{count, base.digest()}};
    }
    const Manifests steps(files.begin() + 1, files.end());
    if (!stream) return process(base, steps, staged, net);
    if (net) throw Error("unexpected in-memory edit collection during streaming");
    auto result = wire::stream_chain(base, steps, staged);
    return Chain{base.digest(), std::move(result)};
}

} // namespace

void wire::QuerySource::consume(const FinalVisitor& visitor, const StepVisitor& edits) {
    if (visited_) {
        // Revalidate the same base descriptor on every duplicate or move pass.
        files_.front().recheck();
        base_.rewind_verified();
    }
    visited_ = true;
    if (files_.size() == 1) {
        // A quiet recording and a plain snapshot have no delta readers.
        Key key;
        Entry entry;
        while (base_.next(key, entry))
            if (visitor) visitor(key, entry);
    } else {
        const Manifests steps(files_.begin() + 1, files_.end());
        if (stream_) (void)stream_chain(base_, steps, nullptr, visitor, edits);
        else (void)process(base_, steps, nullptr, nullptr, edits, visitor);
    }
    // A change to any recording member, including a skipped suffix, must
    // invalidate the query before its caller can expose a stdout report.
    files_.front().recheck();
}

void wire::QuerySource::visit_pairs(uint64_t after_scan, const PairVisitor& pair) {
    if (!files_.front().recording) throw Error("recorded comparison requires a recording");
    const auto offset = steps_through(files_, after_scan);

    // The value before a key's first later edit is its starting value.
    // Keys with no such edit have the same value at both endpoints.
    // Final rows arrive in key order. Earlier keys still waiting for a
    // final row have disappeared or were absent at both endpoints.
    Overlay starts;
    auto missing = [&](const Key* until) {
        while (!starts.empty()) {
            const auto it = starts.begin();
            if (until && !(it->first < *until)) break;
            active();
            if (it->second) pair(it->first, &*it->second, nullptr);
            starts.erase(it);
        }
    };
    auto record = [&](size_t step, const Key& key, const Change& change) {
        if (step <= offset) return;
        // Streamed steps are already grouped by path. Finish any previous
        // drop before accepting this key, keeping one starting value.
        if (stream_) missing(&key);
        starts.try_emplace(key, change.before);
    };
    consume([&](const Key& key, const Entry& final) {
        missing(&key);
        auto it = starts.begin();
        if (it == starts.end() || it->first != key) {
            pair(key, &final, &final);
        } else {
            pair(key, it->second ? &*it->second : nullptr, &final);
            starts.erase(it);
        }
    }, record);
    missing(nullptr);
    files_.front().recheck();
}

void wire::visit_steps(wire::SnapshotReader& base, const Manifests& steps,
                       const wire::StepVisitor& visit) {
    (void)process(base, steps, nullptr, nullptr, visit);
}

void replay_to_staging(std::ostream& staged, wire::SnapshotReader& base,
                       const Manifests& steps, bool stream) {
    if (stream) (void)wire::stream_chain(base, steps, &staged);
    else (void)process(base, steps, &staged);
}

void replay_to_staging(std::ostream& staged, const Manifests& files, bool stream) {
    (void)process(files, &staged, nullptr, stream);
}

void squash_chain(std::ostream& out, const Manifests& files, const SquashOptions& options) {
    const auto offset = steps_through(files, options.after_scan);
    if (options.stream && files.size() > 1) {
        wire::SnapshotReader base(files.front());
        wire::stream_squash(base, Manifests(files.begin() + 1, files.end()), out,
                            offset, options.reverse);
        return;
    }
    NetEdits compact(offset, options.reverse);
    auto chain = process(files, nullptr, &compact);
    files.front().recheck();
    if (!offset) compact.result.base = std::move(chain.base);
    compact.result.target = std::move(chain.target.digest);
    if (options.reverse) std::swap(compact.result.base, compact.result.target);
    wire::encode_delta(out, compact.result);
}

namespace {

// Every canonical header includes the checksum over its header and body.
// Include the ordered filenames as well, so renumbering a scan changes
// the seal even when the deltas themselves are identical.
std::string seal_line(const Manifests& files) {
    if (files.empty() || !files.front().recording || files.front().name != "base.pq")
        throw Error("expected a recording for seal");
    Sha256 hash;
    hash.update("pathquill.recording-seal.v1\n");
    std::string header;
    for (const auto& file : files) {
        active();
        wire::Input source(file);
        if (!source.line(header, wire::max_header))
            throw Error("empty recording member " + display(file.name));
        hash.update(file.name);
        hash.update("\n");
        hash.update(header);
        hash.update("\n");
    }
    files.front().recheck();
    const auto last = Recording::step_scan(files.back().name);
    return "{\"schema\":\"pathquill.recording-seal.v1\",\"deltas\":" +
           std::to_string(files.size() - 1) + ",\"last_scan\":" +
           (last ? std::to_string(last) : "null") + ",\"sha256\":" + quote(hash.finish()) + "}";
}

} // namespace

void seal_recording(std::ostream& out, const Manifests& files, bool stream) {
    // Never issue a reference for a chain that fails full verification.
    (void)process(files, nullptr, nullptr, stream);
    out << seal_line(files) << '\n';
}

void require_recording_seal(const std::string& path, const Manifests& files) {
    // Read one canonical record from the trusted reference. A match only
    // confirms the selected headers. All consumers still verify the full
    // chain, including the body checksums and each intermediate state.
    wire::Input expected(path);
    std::string line, extra;
    if (!expected.line(line, 256) || expected.line(extra, 256))
        throw Error("expected exactly one recording seal");
    if (line != seal_line(files)) throw Error("recording seal mismatch");
}

void verify_chain(std::ostream& out, const Manifests& files, bool stream) {
    const auto chain = process(files, nullptr, nullptr, stream);
    files.front().recheck();
    out << "{\"schema\":\"pathquill.chain.v1\",\"valid\":true,\"deltas\":"
        << files.size() - 1 << ",\"entries\":" << chain.target.count
        << ",\"base\":" << quote(chain.base) << ",\"target\":" << quote(chain.target.digest)
        << "}\n";
}

} // namespace pq
