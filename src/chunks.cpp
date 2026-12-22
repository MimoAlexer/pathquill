#include "chunks.hpp"

#include "runs.hpp"

namespace pq {
namespace {

class Chunks final : public ScanBatches {
    const Destination& destination_;
    runs::Stack runs_;
    std::optional<runs::Run> final_;

public:
    Chunks(size_t capacity, const Destination& destination)
        : ScanBatches(capacity), destination_(destination),
          runs_(destination, runs::Order::locations) {}

    void scan(Scanner& scanner, std::ostream* metrics) {
        scanner.scan(false, 0, this);
        if (metrics) scanner.stats().emit(*metrics, 1);
    }

    void restart() override {
        runs_.reset();
        final_.reset();
    }

    void accept(const Entries& entries) override {
        if (entries.empty()) return;
        runs_.add(runs::write_run(destination_, [&](auto put) {
            for (const auto& [key, entry] : entries) put(wire::row(key, entry));
        }));
    }

    void finish(uint64_t count) override {
        final_ = runs_.finish();
        if ((final_ ? final_->count : 0) != count)
            throw Error("temporary snapshot entry count mismatch");
    }

    void write(std::ostream& out, const Policy& policy) {
        if (!final_) {
            write_snapshot(out, Snapshot{policy, {}});
            return;
        }
        const auto prefix = wire::header(policy, final_->count);
        runs::Source rows(std::move(*final_));
        Sha256 hash;
        hash.update(prefix + "}\n");
        wire::Hierarchy hierarchy(policy);
        Entry entry;
        while (rows.next()) {
            wire::parse_entry_row(rows.line, rows.key, entry);
            hierarchy.accept(rows.key, entry);
            hash.update(rows.line);
            hash.update("\n");
        }
        const auto header = wire::sealed(prefix, hash.finish());
        if (header.size() > wire::max_header) throw Error("snapshot header too large");
        rows.rewind();
        out << header << '\n';
        while (rows.next()) out << rows.line << '\n';
    }
};

} // namespace

void capture_chunks(Scanner& scanner, const Policy& policy, const std::string& output,
                    size_t entries_per_chunk, bool stats, std::ostream& diagnostics) {
    // Establish every root identity before placing any temporary or final
    // data. The destination rechecks its pinned directory before each use.
    scanner.pin_roots();
    Destination destination(output, &scanner);
    Chunks chunks(entries_per_chunk, destination);
    chunks.scan(scanner, stats ? &diagnostics : nullptr);
    destination.write([&](std::ostream& out) { chunks.write(out, policy); });
}

Fd capture_temporary(Scanner& scanner, const Policy& policy, const Destination& destination,
                     size_t entries_per_chunk, std::ostream* metrics) {
    Chunks chunks(entries_per_chunk, destination);
    chunks.scan(scanner, metrics);
    auto file = destination.scratch();
    write_buffered(file.get(), [&](std::ostream& out) { chunks.write(out, policy); });
    return file;
}

} // namespace pq
