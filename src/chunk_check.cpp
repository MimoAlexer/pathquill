#include "chunks.hpp"

#include "output.hpp"
#include "reader.hpp"

#include <array>
#include <cerrno>
#include <cstring>

namespace pq {
namespace {

void validate(wire::SnapshotReader& snapshot) {
    Key key;
    Entry entry;
    while (snapshot.next(key, entry))
        if (stop_requested) throw Interrupted{};
}

// Never emit a report until every input has passed its final checksum.
// A dense live comparison can be larger than both inventories combined.
class PrivateReport {
    Fd file_;
    std::string expected_;

    void read(std::ostream* destination) const {
        if (::lseek(file_.get(), 0, SEEK_SET) < 0)
            throw Error("rewind staged report: " + std::string(std::strerror(errno)));
        std::array<char, 65536> buffer;
        Sha256 digest;
        for (;;) {
            if (stop_requested) throw Interrupted{};
            auto n = ::read(file_.get(), buffer.data(), buffer.size());
            if (n < 0 && errno == EINTR) continue;
            if (n < 0) throw Error("read staged report: " + std::string(std::strerror(errno)));
            if (!n) break;
            digest.update(std::string_view(buffer.data(), static_cast<size_t>(n)));
            if (destination) destination->write(buffer.data(), n);
        }
        if (digest.finish() != expected_) throw Error("temporary change report changed");
    }

public:
    PrivateReport(const Destination& destination, const Producer& produce)
        : file_(destination.scratch()) {
        Sha256 digest;
        write_buffered(file_.get(), produce, &digest);
        expected_ = digest.finish();
    }

    void deliver(std::ostream& out) const {
        read(nullptr);
        read(&out);
        out.flush();
    }
};

} // namespace

bool check_chunks(Scanner& scanner, wire::SnapshotReader& base, const ChunkCheck& options,
                  std::ostream& report, std::ostream* metrics) {
    // Pin every root for placement checks before creating any scratch file.
    // The baseline may be huge or an ordered chain. In either case validate
    // every state before reading the live tree, then keep the same reader.
    scanner.pin_roots();
    Destination destination(options.output, &scanner);
    if (options.source) destination.require_distinct_directory(options.source->descriptor());
    std::optional<wire::SnapshotReader> endpoint;
    if (!options.steps.empty()) {
        auto file = destination.scratch();
        write_buffered(file.get(), [&](std::ostream& out) {
            replay_to_staging(out, base, options.steps, options.stream_steps);
        });
        endpoint.emplace("reconstructed baseline", wire::Input::from_start(std::move(file)));
        compatible(base.policy(), endpoint->policy());
    }
    auto& before = endpoint ? *endpoint : base;
    validate(before);
    if (options.source) options.source->validate();

    auto current = capture_temporary(scanner, before.policy(), destination,
                                     options.entries_per_chunk, metrics);
    wire::SnapshotReader after("live observation", wire::Input::from_start(std::move(current)));
    before.rewind_verified();
    bool changed = false;
    PrivateReport pending(destination, [&](std::ostream& sink) {
        changed = report_streams(sink, before, after, options.report, options.selected,
                                 &destination, options.entries_per_chunk);
    });

    // Only immutable scan data is used after capture. A failed stream or
    // failed late validation prevents publication of the new baseline.
    destination.write([&](std::ostream& sink) {
        if (options.delta) {
            before.rewind_verified();
            after.rewind_verified();
            write_delta(sink, before, after, OutputMode::staged);
        } else {
            after.copy_verified(sink);
        }
    }, [&] {
        if (options.source) options.source->validate();
        pending.deliver(report);
        if (options.source) options.source->validate();
    });
    return changed;
}

} // namespace pq
