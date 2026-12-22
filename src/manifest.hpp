#pragma once

#include "fd.hpp"
#include "model.hpp"

#include <sys/stat.h>

namespace pq {

// A recording owns one directory descriptor. Ordinary chain readers can
// close each member after use, even with thousands of steps. Ignore atime
// because reading a member can change it.
struct FileStamp {
    dev_t device;
    ino_t inode;
    mode_t mode;
    off_t size;
    timespec modified, changed;

    explicit FileStamp(const struct stat& st)
        : device(st.st_dev), inode(st.st_ino), mode(st.st_mode), size(st.st_size),
          modified(st.st_mtim), changed(st.st_ctim) {}

    bool operator==(const FileStamp& other) const {
        return device == other.device && inode == other.inode && mode == other.mode &&
               size == other.size && modified.tv_sec == other.modified.tv_sec &&
               modified.tv_nsec == other.modified.tv_nsec &&
               changed.tv_sec == other.changed.tv_sec && changed.tv_nsec == other.changed.tv_nsec;
    }
};

class Recording {
    using Members = std::map<std::string, FileStamp>;
    std::string path_;
    Fd directory_;
    FileStamp original_;
    Members entries_;
    Members inspect() const;

public:
    explicit Recording(std::string directory);
    // Positive scan number, or zero for an invalid step name.
    static uint64_t step_scan(std::string_view name);
    int descriptor() const { return directory_.get(); }
    const Members& members() const { return entries_; }
    void validate() const;
};

struct Manifest {
    std::string name;
    std::shared_ptr<const Recording> recording;

    Manifest(std::string path, std::shared_ptr<const Recording> owner = {})
        : name(std::move(path)), recording(std::move(owner)) {}

    void recheck() const {
        if (recording) recording->validate();
    }
};

using Manifests = std::vector<Manifest>;

// Count recorded deltas through a scan, whether or not the supplied
// sequence also contains the base. Positional chains have no scan index.
size_t steps_through(const Manifests&, uint64_t scan);

inline Manifests manifests(const Strings& names, const std::shared_ptr<const Recording>& owner = {}) {
    Manifests result;
    result.reserve(names.size());
    for (const auto& name : names) result.emplace_back(name, owner);
    return result;
}

} // namespace pq
