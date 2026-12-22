#pragma once

#include "output.hpp"
#include "reader.hpp"

#include <limits>

namespace pq::runs {

// A private run contains LF-terminated, presorted lines. Its count and
// checksum stay in memory. An independent checksum on every read also guards
// against an I/O error changing the data between hashing and publication.
struct Run {
    Fd file;
    uint64_t count;
    std::string digest;
    size_t line_limit;
};

inline void active() {
    if (stop_requested) throw Interrupted{};
}

template<class Produce>
Run write_run(const Destination& destination, Produce produce, size_t line_limit = wire::max_record) {
    auto file = destination.scratch();
    Sha256 checksum;
    uint64_t count = 0;
    write_buffered(file.get(), [&](std::ostream& out) {
        produce([&](std::string_view line) {
            active();
            if (line.size() > line_limit) throw Error("sorted record exceeds size limit");
            if (count == std::numeric_limits<uint64_t>::max()) throw Error("too many sorted records");
            ++count;
            checksum.update(line);
            checksum.update("\n");
            out << line << '\n';
        });
    });
    return Run{std::move(file), count, checksum.finish(), line_limit};
}

class Source {
    wire::Input input_;
    uint64_t expected_, seen_ = 0;
    std::string digest_;
    Sha256 checksum_;
    const char* context_;
    const size_t line_limit_;

public:
    Key key;
    std::string line;

    explicit Source(Run run, const char* context = "snapshot")
        : input_(std::move(run.file)), expected_(run.count),
          digest_(std::move(run.digest)), context_(context), line_limit_(run.line_limit) {
        input_.rewind();
    }

    void rewind() {
        input_.rewind();
        seen_ = 0;
        checksum_ = Sha256{};
    }

    bool next() {
        active();
        if (!input_.line(line, line_limit_)) {
            if (seen_ != expected_ || checksum_.finish() != digest_)
                throw Error("temporary " + std::string(context_) + " data changed");
            return false;
        }
        if (seen_ >= expected_) throw Error("unexpected temporary sorted record");
        ++seen_;
        checksum_.update(line);
        checksum_.update("\n");
        return true;
    }

    bool next_key() {
        if (!next()) return false;
        Cursor cursor(line);
        wire::parse_location(cursor, key);
        return true;
    }
};

// Carry equal-size runs together and merge smaller tails first. Snapshot
// rows use decoded keys. Move data uses byte order and retains duplicates.
enum class Order { locations, bytes };

class Stack {
    const Destination& destination_;
    const Order order_;
    std::vector<std::optional<Run>> levels_;

    Run merge(Run left, Run right) const;

public:
    Stack(const Destination& destination, Order order)
        : destination_(destination), order_(order) {}
    void reset() { levels_.clear(); }
    void add(Run run);
    std::optional<Run> finish();
};

// Accumulate at most limit records in memory, then use the same checked
// binary-carry merge as a batched inventory. Duplicate records survive.
class SortedLines {
    const Destination& destination_;
    const size_t limit_, line_limit_;
    Stack runs_;
    Strings lines_;

    void flush() {
        if (lines_.empty()) return;
        std::sort(lines_.begin(), lines_.end());
        runs_.add(write_run(destination_, [&](auto put) {
            for (const auto& line : lines_) put(line);
        }, line_limit_));
        lines_.clear();
    }

public:
    SortedLines(const Destination& destination, size_t limit, size_t line_limit = wire::max_record)
        : destination_(destination), limit_(limit), line_limit_(line_limit),
          runs_(destination, Order::bytes) {
        if (!limit_) throw Error("empty sorting batch");
    }

    void add(std::string line) {
        lines_.push_back(std::move(line));
        if (lines_.size() == limit_) flush();
    }

    std::optional<Run> finish() {
        flush();
        return runs_.finish();
    }
};

// Fixed-width digits preserve unsigned ordering under byte comparison.
inline constexpr size_t ordinal_width = std::numeric_limits<uint64_t>::digits10 + 1;
inline std::string ordinal(uint64_t index) {
    const auto digits = std::to_string(index);
    return std::string(ordinal_width - digits.size(), '0') + digits;
}

// Sort canonical JSON by decoded location, optionally preceded by a
// descending rank or ascending step. Strip private keys before publication.
class OrderedReport {
    SortedLines lines_;
    const uint64_t largest_;
    void append(const Key&, std::string prefix, const std::string& json);
public:
    OrderedReport(const Destination& destination, size_t batch, uint64_t largest)
        // A history row can include two fully sized entries. Allow an
        // extra record for the sort key and counters in private runs only.
        : lines_(destination, batch, 3 * wire::max_record), largest_(largest) {}
    void add(const Key&, uint64_t score, const std::string& json);
    void add_step(const Key&, uint64_t step, const std::string& json);
    bool emit(std::ostream&);
};

} // namespace pq::runs
