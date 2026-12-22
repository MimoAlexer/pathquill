#pragma once

#include "format.hpp"
#include "json.hpp"
#include "redirect.hpp"

#include <fcntl.h>
#include <linux/openat2.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

#include <cerrno>
#include <cstring>

namespace pq::wire {

// Common canonical record operations for snapshot and delta files.
std::string array(const Strings&);
std::string sealed(const std::string& prefix, const std::string& digest);
std::string fields(const Entry&);
std::string object(const std::optional<Entry>&);
std::string location(const Key&);
std::string raw(std::string_view field, std::string_view value);
Entry parse_fields(Cursor&);
void parse_location(Cursor&, Key&);
void parse_entry_row(std::string_view, Key&, Entry&);
std::string header(const Policy&, uint64_t count);
std::string row(const Key&, const Entry&);
std::string snapshot_digest(const Policy&, const Entries&);
inline std::string snapshot_digest(const Snapshot& snapshot) {
    return snapshot_digest(snapshot.policy, snapshot.entries);
}

// Never follow symlinks, block on a FIFO, or allocate an unbounded line for
// a damaged manifest. All reads are from the explicit manifest argument.
class Input {
    int fd_;
    std::array<char, 65536> buffer_{};
    size_t pos_ = 0, size_ = 0;
public:
    // An already owned anonymous scratch file has no pathname to resolve.
    explicit Input(Fd scratch) : fd_(scratch.release()) {}
    explicit Input(const std::string& name) : Input(Manifest(name)) {}
    explicit Input(const Manifest& file) {
        const auto& name = file.name;
        struct open_how how{};
        how.flags = O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOCTTY;
        how.resolve = RESOLVE_NO_SYMLINKS | RESOLVE_NO_MAGICLINKS;
        int parent = AT_FDCWD;
        if (file.recording) {
            parent = file.recording->descriptor();
            how.resolve |= RESOLVE_BENEATH | RESOLVE_NO_XDEV;
        }
        fd_ = static_cast<int>(::syscall(SYS_openat2, parent, name.c_str(), &how, sizeof(how)));
        if (fd_ < 0) throw Error(display(name) + ": " + std::strerror(errno));
        Fd pending(fd_);
        struct stat s{};
        if (::fstat(fd_, &s) != 0 || !S_ISREG(s.st_mode))
            throw Error(display(name) + ": expected regular manifest file");
        redirections().check(s, name, false);
        if (file.recording && !(file.recording->members().at(name) == FileStamp(s)))
            throw Error("recording member changed before reading " + display(name));
        pending.release();
    }
    Input(const Input&) = delete;
    Input& operator=(const Input&) = delete;
    Input(Input&& other) noexcept
        : fd_(std::exchange(other.fd_, -1)), buffer_(other.buffer_),
          pos_(other.pos_), size_(other.size_) {}
    ~Input() { if (fd_ >= 0) ::close(fd_); }
    // A freshly written anonymous file is positioned at its end.
    static Input from_start(Fd file) {
        Input input(std::move(file));
        input.rewind();
        return input;
    }
    void rewind() {
        if (::lseek(fd_, 0, SEEK_SET) < 0) throw Error(std::strerror(errno));
        pos_ = size_ = 0;
    }
    // Probe a canonical schema prefix without consuming bytes or reopening
    // the file. A standalone profile can use general JSON whitespace.
    bool starts_with(std::string_view prefix) const {
        std::string bytes(prefix.size(), '\0');
        size_t offset = 0;
        while (offset < bytes.size()) {
            auto n = ::pread(fd_, bytes.data() + offset, bytes.size() - offset,
                             static_cast<off_t>(offset));
            if (n < 0 && errno == EINTR) continue;
            if (n < 0) throw Error(std::strerror(errno));
            if (!n) return false;
            offset += static_cast<size_t>(n);
        }
        return bytes == prefix;
    }
    std::string document(size_t limit) {
        std::string result;
        for (;;) {
            if (size_ - pos_ > limit - result.size()) throw Error("profile exceeds size limit");
            result.append(buffer_.data() + pos_, size_ - pos_);
            pos_ = size_;
            if (!refill()) return result;
        }
    }
private:
    bool refill() {
        ssize_t n;
        do { n = ::read(fd_, buffer_.data(), buffer_.size()); }
        while (n < 0 && errno == EINTR);
        if (n < 0) throw Error(std::strerror(errno));
        pos_ = 0;
        size_ = static_cast<size_t>(n);
        return n != 0;
    }
public:
    bool line(std::string& result, size_t limit) {
        result.clear();
        for (;;) {
            if (pos_ == size_ && !refill()) {
                if (result.empty()) return false;
                throw Error("missing final newline");
            }
            auto* begin = buffer_.data() + pos_;
            auto* end = std::find(begin, buffer_.data() + size_, '\n');
            auto n = static_cast<size_t>(end - begin);
            if (result.size() + n > limit) throw Error("record exceeds size limit");
            result.append(begin, n);
            pos_ += n;
            if (pos_ < size_) {
                ++pos_;
                return true;
            }
        }
    }
};

inline constexpr size_t max_header = 16 * 1024 * 1024;
inline constexpr size_t max_record = 2 * 1024 * 1024;

} // namespace pq::wire
