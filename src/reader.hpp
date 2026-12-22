#pragma once

#include "records.hpp"

namespace pq::wire {

// Validate parent relationships in lexical order without storing the tree.
// All still-possible parents are prefixes of the previous key. Lengths are
// enough to identify them, even when siblings sort between a parent and '/'.
class Hierarchy {
    const Policy& policy_;
    std::shared_ptr<const Filters> filters_;
    Key previous_;
    std::vector<size_t> lengths_;
public:
    explicit Hierarchy(const Policy& policy)
        : Hierarchy(policy, std::make_shared<Filters>(policy)) {}
    // Parallel validation of steps using the same policy shares compiled globs.
    Hierarchy(const Policy& policy, std::shared_ptr<const Filters> filters)
        : policy_(policy), filters_(std::move(filters)) {}
    void accept(const Key&, const Entry&);
};

// The final next() returning false authenticates neither the author nor the
// filesystem. It does guarantee that the entire canonical snapshot passed
// structural validation and that its recorded checksum matches.
class SnapshotReader {
    std::string name_;
    Input input_;
    Policy policy_;
    std::optional<Hierarchy> hierarchy_;
    Sha256 hash_;
    std::string digest_, line_;
    uint64_t expected_ = 0, seen_ = 0;
    size_t line_number_ = 1;
    bool finished_ = false;

    void read_header();
    [[noreturn]] void problem(const std::exception&) const;

public:
    explicit SnapshotReader(const std::string&);
    explicit SnapshotReader(const Manifest&);
    SnapshotReader(const std::string&, Input&&);
    // hierarchy_ holds a reference to this object's policy_.
    SnapshotReader(const SnapshotReader&) = delete;
    SnapshotReader& operator=(const SnapshotReader&) = delete;
    SnapshotReader(SnapshotReader&&) = delete;
    SnapshotReader& operator=(SnapshotReader&&) = delete;
    bool next(Key&, Entry&);
    // Reuse the same open descriptor and require the previous verified digest.
    void rewind_verified();
    void copy_verified(std::ostream& staged);
    uint64_t verify_remaining();
    const Policy& policy() const { return policy_; }
    const std::string& digest() const {
        if (!finished_) throw Error("incomplete snapshot read");
        return digest_;
    }
};

// Clients stage their output until both readers reach validated EOF. They
// never need to reopen a manifest, even if a pathname changes during a diff.
// Pass the full ordered union, including equal entries, to aggregations.
// Pointers are borrowed for the duration of the call. Null means absent.
template<class Visit>
void zip_snapshots(SnapshotReader& a, SnapshotReader& b, Visit visit) {
    compatible(a.policy(), b.policy());
    Key left, right;
    Entry old, current;
    bool have_a = a.next(left, old);
    bool have_b = b.next(right, current);
    while (have_a || have_b) {
        if (!have_b || (have_a && left < right)) {
            visit(left, &old, nullptr);
            have_a = a.next(left, old);
        } else if (!have_a || right < left) {
            visit(right, nullptr, &current);
            have_b = b.next(right, current);
        } else {
            visit(left, &old, &current);
            have_a = a.next(left, old);
            have_b = b.next(right, current);
        }
    }
}

template<class Observe, class Visit>
void merge_snapshots(SnapshotReader& a, SnapshotReader& b, Observe observe, Visit visit) {
    zip_snapshots(a, b, [&](const Key& key, const Entry* before, const Entry* after) {
        if (before) observe(key, *before, true);
        if (after) observe(key, *after, false);
        if (!before) visit(key, Change{std::nullopt, *after});
        else if (!after) visit(key, Change{*before, std::nullopt});
        else if (*before != *after) visit(key, Change{*before, *after});
    });
}

} // namespace pq::wire
