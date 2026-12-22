#include "stream_chain.hpp"

#include "delta_reader.hpp"
#include "reader.hpp"
#include "scan.hpp"

#include <limits>

namespace pq::wire {
namespace {

void active() {
    if (stop_requested) throw Interrupted{};
}

struct Step {
    DeltaReader input;
    Edit edit;
    bool present = false;
    uint64_t count = 0;

    explicit Step(const Manifest& file) : input(file) {}
};

using Steps = std::vector<std::unique_ptr<Step>>;

// A compact delta needs a count before the checksum and the checksum
// before its first operation. Keep only the running digest across keys.
// The staging file stays private through verification of the third pass.
class Compaction {
    enum class Phase { count, hash, write };
    Phase phase_ = Phase::count;
    uint64_t count_ = 0, remaining_ = 0;
    std::string prefix_, digest_;
    Sha256 hash_;
    std::ostream& out_;

    void start_pass() {
        remaining_ = count_;
        hash_ = Sha256{};
        hash_.update(prefix_ + "}\n");
    }

public:
    const size_t offset;
    const bool reverse;

    Compaction(std::ostream& out, size_t first, bool backwards)
        : out_(out), offset(first), reverse(backwards) {}

    void endpoint(const Key& key, const Entry* before, const Entry* after) {
        if (before == after || (before && after && *before == *after)) return;
        if (phase_ == Phase::count) {
            if (count_ == std::numeric_limits<uint64_t>::max()) throw Error("delta count overflow");
            ++count_;
            return;
        }
        if (!remaining_) throw Error("unexpected extra endpoint operation");
        --remaining_;
        const auto line = delta_row(key, reverse ? before : after);
        if (line.size() > max_record) throw Error("delta record too large");
        hash_.update(line);
        hash_.update("\n");
        if (phase_ == Phase::write) out_ << line << '\n';
    }

    void start_hash(const std::string& base, const std::string& target) {
        prefix_ = reverse ? delta_prefix(target, base, count_) : delta_prefix(base, target, count_);
        phase_ = Phase::hash;
        start_pass();
    }

    void start_output() {
        if (remaining_) throw Error("missing endpoint operations");
        digest_ = hash_.finish();
        out_ << sealed(prefix_, digest_) << '\n';
        phase_ = Phase::write;
        start_pass();
    }

    void finish() {
        if (remaining_ || hash_.finish() != digest_)
            throw Error("compact delta changed during final pass");
    }
};

// Keep one current row per input. At a given key, apply operations in
// chronological order. Defer advancing readers until all states at this
// key have been visited, so every borrowed Entry pointer remains valid.
template<class Visit>
void merge(SnapshotReader& base, Steps& steps, Compaction* compact,
           const StepVisitor& changes, Visit visit) {
    Key left;
    Entry original;
    bool have_base = base.next(left, original);
    for (auto& step : steps) step->present = step->input.next(step->edit);

    for (;;) {
        active();
        const Key* lowest = have_base ? &left : nullptr;
        for (const auto& step : steps)
            if (step->present && (!lowest || step->edit.key < *lowest))
                lowest = &step->edit.key;
        if (!lowest) break;
        const Key key = *lowest;
        const bool in_base = have_base && left == key;
        const Entry* value = in_base ? &original : nullptr;
        const Entry* start = value;
        const Entry* encoded = nullptr;
        std::string line;
        for (size_t index = 0; index < steps.size(); ++index) {
            auto& step = *steps[index];
            if (step.present && step.edit.key == key) {
                try {
                    step.edit.validate(value);
                } catch (const Error& error) {
                    throw Error("chain step " + std::to_string(index + 1) + ": " + error.what());
                }
                // A drop has no resulting entry. Report the transition
                // before the ordinary reconstructed-row callback skips it.
                if (changes) changes(index + 1, key, step.edit.transition(value));
                value = step.edit.after ? &*step.edit.after : nullptr;
            }
            // A lower endpoint can itself be a deletion. Capture it
            // before skipping absent rows. Readers advance only after
            // both endpoint values have been consumed.
            if (compact && compact->offset == index + 1) start = value;
            if (!value) continue;
            // The count pass never serializes entries. An unchanged value
            // shared across consecutive states needs only one encoding.
            auto canonical = [&]() -> const std::string& {
                if (encoded != value) {
                    line = row(key, *value);
                    if (line.size() > max_record) throw Error("replayed record too large");
                    line.push_back('\n');
                    encoded = value;
                }
                return line;
            };
            visit(index, key, *value, canonical);
        }
        // Include base-only drops and absent endpoints. A name that only
        // appears in the middle has two null endpoints and no net edit.
        if (compact) compact->endpoint(key, start, value);
        if (in_base) have_base = base.next(left, original);
        for (auto& step : steps)
            if (step->present && step->edit.key == key)
                step->present = step->input.next(step->edit);
    }
}

struct Observation {
    Hierarchy hierarchy;
    Sha256 checksum;
    uint64_t seen = 0;

    Observation(const Policy& policy, std::shared_ptr<const Filters> filters)
        : hierarchy(policy, std::move(filters)) {}
};

ChainState process(SnapshotReader& base, const Manifests& files, std::ostream* staged,
                   Compaction* compact, const StepVisitor& changes = {},
                   const FinalVisitor& endpoint = {}) {
    if (files.empty()) throw Error("expected a base snapshot and at least one delta");
    Steps steps;
    for (const auto& file : files) {
        active();
        steps.emplace_back(std::make_unique<Step>(file));
    }

    // Counts are part of canonical snapshot headers. Determine all of
    // them in a first pass that also validates and pins each input digest.
    merge(base, steps, compact, {}, [&](size_t index, const Key&, const Entry&, auto) {
        auto& count = steps[index]->count;
        if (count == std::numeric_limits<uint64_t>::max()) throw Error("snapshot count overflow");
        ++count;
    });
    auto expected = base.digest();
    for (size_t i = 0; i < steps.size(); ++i) {
        const auto& reader = steps[i]->input;
        if (reader.base() != expected)
            throw Error("delta does not match the base at step " + std::to_string(i + 1));
        expected = reader.target();
    }

    if (compact) {
        const auto& start = compact->offset ? steps.at(compact->offset - 1)->input.target()
                                            : base.digest();
        compact->start_hash(start, expected);
    }
    base.rewind_verified();
    std::vector<Observation> observations;
    observations.reserve(steps.size());
    auto filters = std::make_shared<Filters>(base.policy());
    for (size_t i = 0; i < steps.size(); ++i) {
        active();
        auto& step = *steps[i];
        step.input.rewind_verified();
        observations.emplace_back(base.policy(), filters);
        const auto prefix = header(base.policy(), step.count);
        const auto first = sealed(prefix, step.input.target());
        if (first.size() > max_header) throw Error("snapshot header too large");
        observations.back().checksum.update(prefix + "}\n");
        if (staged && i + 1 == steps.size()) *staged << first << '\n';
    }

    // Verify every intermediate tree independently. A later edit cannot
    // repair an invalid hierarchy or conceal an incorrect earlier digest.
    merge(base, steps, compact, changes,
          [&](size_t index, const Key& key, const Entry& entry, auto canonical) {
        auto& check = observations[index];
        if (check.seen == steps[index]->count) throw Error("snapshot count changed between passes");
        ++check.seen;
        try {
            check.hierarchy.accept(key, entry);
        } catch (const Error& error) {
            throw Error("chain step " + std::to_string(index + 1) + ": " + error.what());
        }
        const auto& line = canonical();
        check.checksum.update(line);
        if (index + 1 == steps.size()) {
            if (staged) *staged << line;
            if (endpoint) endpoint(key, entry);
        }
    });
    for (size_t i = 0; i < steps.size(); ++i) {
        auto& check = observations[i];
        if (check.seen != steps[i]->count || check.checksum.finish() != steps[i]->input.target())
            throw Error("delta target checksum mismatch at step " + std::to_string(i + 1));
    }
    if (compact) {
        compact->start_output();
        base.rewind_verified();
        for (auto& step : steps) step->input.rewind_verified();
        // All logical states have passed. Each original input must reach
        // the same verified digest again during this final emission.
        merge(base, steps, compact, {}, [](size_t, const Key&, const Entry&, auto) {});
        compact->finish();
    }
    active();
    return ChainState{steps.back()->count, std::move(expected)};
}

} // namespace

ChainState stream_chain(SnapshotReader& base, const Manifests& files, std::ostream* staged,
                        const FinalVisitor& endpoint, const StepVisitor& edits) {
    return process(base, files, staged, nullptr, edits, endpoint);
}

void visit_ordered_steps(SnapshotReader& base, const Manifests& steps, const StepVisitor& visit) {
    (void)process(base, steps, nullptr, nullptr, visit);
}

void stream_squash(SnapshotReader& base, const Manifests& steps, std::ostream& staged,
                   size_t offset, bool reverse) {
    Compaction compact(staged, offset, reverse);
    (void)process(base, steps, nullptr, &compact);
}

} // namespace pq::wire
