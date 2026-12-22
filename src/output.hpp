#pragma once

#include "fd.hpp"
#include "scan.hpp"

#include <functional>
#include <ostream>

namespace pq {

// A destination is pinned during the watch and rechecked on publication.
// No name is reserved or created until write() is called.
using Producer = std::function<void(std::ostream&)>;
void write_buffered(int fd, const Producer&, Sha256* checksum = nullptr);

class Destination {
    std::string parent_, leaf_;
    Fd directory_;

    const Scanner* guard_;
    const Scanner* second_guard_;
    void validate() const;
public:
    explicit Destination(const std::string& path, const Scanner* guard = nullptr,
                         const Scanner* second_guard = nullptr);
    // A sequence of files must use the original directory handle throughout.
    // Check its identity and placement even on polls that produce no file.
    void validate_directory() const;
    void require_distinct_directory(int input) const;
    void require_empty_directory() const;
    void select_leaf(std::string leaf);
    Fd scratch() const;
    // The callback can flush a report while the completed file remains private.
    void write(const Producer&, const std::function<void()>& before_commit = {}) const;
};

} // namespace pq
