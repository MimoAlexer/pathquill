#include "compose.hpp"

#include "output.hpp"
#include "reader.hpp"

#include <array>
#include <cerrno>
#include <cstring>
#include <limits>

namespace pq {
namespace {

void active() {
    if (stop_requested) throw Interrupted{};
}

// A selected root occupies a single contiguous range in one input. The
// encoded ranges can be gathered in any donor order, then read in the
// output label order without collecting or sorting individual paths.
struct Range {
    uint64_t offset = 0, length = 0;
    std::string checksum;
};

class Composition {
    const Strings& labels_;
    const Renames& renames_;
    Policy policy_;
    std::map<std::string, Range> ranges_;
    std::map<std::string, std::string> names_;
    uint64_t count_ = 0, bytes_ = 0;
    std::string memory_;
    Fd scratch_;

    void register_roots(const Policy& policy) {
        for (const auto& label : policy.roots) {
            active();
            if (!labels_.empty() && !std::binary_search(labels_.begin(), labels_.end(), label))
                continue;
            const auto rename = renames_.find(label);
            const auto& final_name = rename == renames_.end() ? label : rename->second;
            if (!names_.emplace(label, final_name).second)
                throw Error("more than one source for selected label " + label);
            if (!ranges_.try_emplace(final_name).second)
                throw Error("more than one root maps to " + final_name);
        }
    }

    void gather(wire::SnapshotReader& reader, std::ostream* disk) {
        const auto& policy = reader.policy();
        if (policy.include != policy_.include || policy.exclude != policy_.exclude)
            throw Error("compose requires identical capture filters on every input");
        register_roots(policy);
        Key key;
        Entry entry;
        Range* current = nullptr;
        std::optional<Sha256> checksum;
        while (reader.next(key, entry)) {
            active();
            // Hidden roots still pass the reader's hierarchy and SHA checks.
            const auto chosen = names_.find(key.first);
            if (chosen == names_.end()) continue;
            key.first = chosen->second;
            auto& part = ranges_.at(key.first);
            if (current != &part) {
                if (current) current->checksum = checksum->finish();
                current = &part;
                part.offset = bytes_;
                checksum.emplace();
            }
            auto line = wire::row(key, entry);
            if (line.size() > wire::max_record) throw Error("renamed snapshot entry too large");
            line.push_back('\n');
            const auto maximum = static_cast<uint64_t>(std::numeric_limits<off_t>::max());
            if (line.size() > maximum - bytes_) throw Error("combined snapshot body too large");
            if (disk) *disk << line;
            else memory_ += line;
            checksum->update(line);
            part.length += line.size();
            bytes_ += line.size();
            ++count_;
        }
        if (current) current->checksum = checksum->finish();
    }

    void collect(const Strings& files, std::ostream* disk) {
        bool first = true;
        for (const auto& file : files) {
            active();
            wire::SnapshotReader reader(file);
            if (first) {
                policy_.include = reader.policy().include;
                policy_.exclude = reader.policy().exclude;
                first = false;
            }
            gather(reader, disk);
        }
        for (const auto& label : labels_)
            if (!names_.count(label)) throw Error("unknown selected label " + label);
        for (const auto& rename : renames_)
            if (!names_.count(rename.first))
                throw Error("rename requires a selected source label " + rename.first);
        if (ranges_.empty()) throw Error("compose needs at least one root label");
        for (const auto& item : ranges_) policy_.roots.push_back(item.first);
    }

    template<class Consume>
    void ordered(Consume consume) const {
        std::array<char, 65536> buffer;
        for (const auto& [label, part] : ranges_) {
            active();
            if (!part.length) continue; // Empty roots appear in the header.
            if (scratch_.get() < 0) {
                consume(std::string_view(memory_).substr(part.offset, part.length));
                continue;
            }
            if (::lseek(scratch_.get(), static_cast<off_t>(part.offset), SEEK_SET) < 0)
                throw Error("seek temporary root data: " + std::string(std::strerror(errno)));
            Sha256 checksum;
            auto remaining = part.length;
            while (remaining) {
                active();
                auto size = static_cast<size_t>(std::min<uint64_t>(remaining, buffer.size()));
                auto n = ::read(scratch_.get(), buffer.data(), size);
                if (n < 0 && errno == EINTR) continue;
                if (n < 0) throw Error("read temporary root data: " + std::string(std::strerror(errno)));
                if (!n) throw Error("truncated temporary data for " + label);
                const std::string_view block(buffer.data(), static_cast<size_t>(n));
                checksum.update(block);
                consume(block);
                remaining -= block.size();
            }
            if (checksum.finish() != part.checksum)
                throw Error("temporary data changed for root " + label);
        }
    }

public:
    Composition(const Strings& labels, const Renames& renames)
        : labels_(labels), renames_(renames) {}

    void write(std::ostream& out, const Strings& files, const Destination* target) {
        if (target) {
            scratch_ = target->scratch();
            write_buffered(scratch_.get(), [&](std::ostream& disk) { collect(files, &disk); });
        } else {
            collect(files, nullptr);
        }

        const auto prefix = wire::header(policy_, count_);
        if (wire::sealed(prefix, std::string(64, '0')).size() > wire::max_header)
            throw Error("combined snapshot header too large");
        Sha256 digest;
        digest.update(prefix + "}\n");
        ordered([&](std::string_view block) { digest.update(block); });
        const auto header = wire::sealed(prefix, digest.finish());
        auto emit = [&](std::ostream& sink) {
            sink << header << '\n';
            ordered([&](std::string_view block) { sink << block; });
        };
        if (target) target->write(emit);
        else emit(out);
    }
};

} // namespace

void compose(std::ostream& out, const Strings& files, const Strings& labels,
             const Renames& renames, const std::string& output) {
    std::optional<Destination> destination;
    if (!output.empty()) destination.emplace(output);
    Composition(labels, renames).write(out, files, destination ? &*destination : nullptr);
}

} // namespace pq
