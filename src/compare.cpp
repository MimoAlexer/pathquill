#include "compare.hpp"

#include "chunks.hpp"
#include "output.hpp"
#include "reader.hpp"

namespace pq {

bool compare_trees(const CompareOptions& options, std::ostream& out, std::ostream* metrics) {
    const Selector selected(options.selection, options.policy);
    Scanner left(options.left, options.policy, false, options.jobs, options.limits);
    Scanner right(options.right, options.policy, false, options.jobs, options.limits);
    // Bind both sides before reading any content. A long first scan must
    // never silently switch the second scan to a replacement directory.
    left.pin_roots();
    right.pin_roots();
    std::optional<Destination> destination;
    if (!options.output.empty()) destination.emplace(options.output, &left, &right);

    auto validate = [&] {
        left.validate_roots();
        right.validate_roots();
    };
    auto ready = [&] {
        validate();
        if (metrics) {
            left.stats().emit(*metrics, 1);
            right.stats().emit(*metrics, 2);
            // A metrics reader can block for an arbitrary amount of time.
            validate();
        }
    };
    bool changed = false;
    if (options.chunk_entries) {
        if (!destination) throw Error("batched comparison requires --output");
        // Each capture has an independent scan budget and a sealed private
        // inventory. The second scan never needs to reopen the left tree.
        auto first = capture_temporary(left, options.policy, *destination,
                                       options.chunk_entries, nullptr);
        auto second = capture_temporary(right, options.policy, *destination,
                                        options.chunk_entries, nullptr);
        wire::SnapshotReader before("left capture", wire::Input::from_start(std::move(first)));
        wire::SnapshotReader after("right capture", wire::Input::from_start(std::move(second)));
        destination->write([&](std::ostream& sink) {
            changed = report_streams(sink, before, after, options.report, selected,
                                     &*destination, options.chunk_entries);
        }, ready);
        return changed;
    }

    Snapshot before{options.policy, left.scan()};
    Snapshot after{options.policy, right.scan()};
    ready();
    if (!destination)
        return report(out, before, after, options.report, selected);
    destination->write([&](std::ostream& sink) {
        changed = report(sink, before, after, options.report, selected);
    });
    return changed;
}

} // namespace pq
