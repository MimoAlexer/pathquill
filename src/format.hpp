#pragma once

#include "manifest.hpp"

#include <ostream>

namespace pq {

namespace wire { class SnapshotReader; }

bool utf8(std::string_view s);
std::string quote(std::string_view text);
std::string display(std::string_view bytes);
std::string change_json(const Key&, const Change&, uint64_t scan = 0);
std::string move_json(const Key&, const std::string& source, const Entry&, const Entry&);
// Return the exact checksum stored in the header. A recorder can link
// its first delta to this state without another pass over the inventory.
std::string write_snapshot(std::ostream&, const Policy&, const Entries&);
inline void write_snapshot(std::ostream& out, const Snapshot& snapshot) {
    (void)write_snapshot(out, snapshot.policy, snapshot.entries);
}
Snapshot read_snapshot(const Manifest& file, std::string* digest = nullptr);
uint64_t verify_snapshot(const std::string& file);
// Only a private Destination can roll back output after a late input error.
enum class OutputMode { standard, staged };
void write_delta(std::ostream& out, const std::string& before, const std::string& after,
                 OutputMode mode);
void write_delta(std::ostream&, const Snapshot& before, const Snapshot& after);
void write_delta(std::ostream&, wire::SnapshotReader&, wire::SnapshotReader&, OutputMode);
Snapshot read_baseline(const Manifest& base, const Manifests& steps, std::string* digest = nullptr);
void verify_chain(std::ostream&, const Manifests& files, bool stream);
void seal_recording(std::ostream&, const Manifests& files, bool stream);
void require_recording_seal(const std::string& path, const Manifests& files);
struct SquashOptions {
    bool stream, reverse;
    uint64_t after_scan;
};
void squash_chain(std::ostream&, const Manifests& files, const SquashOptions&);
void replay_to_staging(std::ostream&, const Manifests& files, bool stream);
void replay_to_staging(std::ostream&, wire::SnapshotReader&, const Manifests& steps, bool stream);
void compatible(const Policy&, const Policy&);

} // namespace pq
