#include "output.hpp"
#include "fd.hpp"
#include "format.hpp"
#include "redirect.hpp"

#include <dirent.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <linux/openat2.h>
#include <sys/random.h>
#include <sys/stat.h>
#include <sys/syscall.h>

#include <array>
#include <cerrno>
#include <cstring>
#include <ostream>
#include <streambuf>

namespace pq {
namespace {

[[noreturn]] void io_error(const std::string& action, int code) {
    throw Error(action + ": " + std::strerror(code));
}

Fd parent_directory(const std::string& parent) {
    struct open_how how{};
    how.flags = O_RDONLY | O_DIRECTORY | O_NONBLOCK | O_CLOEXEC;
    how.resolve = RESOLVE_NO_SYMLINKS | RESOLVE_NO_MAGICLINKS;
    int fd = static_cast<int>(::syscall(SYS_openat2, AT_FDCWD, parent.c_str(), &how, sizeof(how)));
    if (fd < 0) io_error("open destination directory " + display(parent), errno);
    return Fd(fd);
}

struct stat info(int fd) {
    struct stat st{};
    if (::fstat(fd, &st)) io_error("inspect destination", errno);
    return st;
}

bool same(const struct stat& a, const struct stat& b) {
    return a.st_dev == b.st_dev && a.st_ino == b.st_ino;
}

std::string temp_name() {
    std::array<char, 16> random{};
    size_t done = 0;
    while (done < random.size()) {
        auto n = ::getrandom(random.data() + done, random.size() - done, 0);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) io_error("generate temporary filename", n < 0 ? errno : EIO);
        done += static_cast<size_t>(n);
    }
    return ".pathquill-" + hex({random.data(), random.size()}) + ".tmp";
}

// Do not keep a second serialized copy of a large snapshot in memory.
class Sink : public std::streambuf {
    int fd_;
    Sha256* checksum_;
    std::array<char, 65536> buffer_{};

    int sync() override {
        auto* p = pbase();
        if (checksum_ && p != pptr())
            checksum_->update(std::string_view(p, static_cast<size_t>(pptr() - p)));
        while (p != pptr()) {
            if (stop_requested) throw Interrupted{};
            auto written = ::write(fd_, p, static_cast<size_t>(pptr() - p));
            if (written < 0 && errno == EINTR) continue;
            if (written <= 0) io_error("write snapshot", written < 0 ? errno : EIO);
            p += written;
        }
        setp(buffer_.data(), buffer_.data() + buffer_.size());
        return 0;
    }

    int_type overflow(int_type c) override {
        sync();
        if (!traits_type::eq_int_type(c, traits_type::eof())) {
            *pptr() = traits_type::to_char_type(c);
            pbump(1);
        }
        return traits_type::not_eof(c);
    }
public:
    Sink(int fd, Sha256* checksum) : fd_(fd), checksum_(checksum) {
        setp(buffer_.data(), buffer_.data() + buffer_.size());
    }
};

class StagingFile {
    int directory_;
    std::string name_;
    Fd fd_;
    bool published_ = false;

    bool still_ours() const noexcept {
        struct stat expected{}, actual{};
        return !::fstat(fd_.get(), &expected) &&
               !::fstatat(directory_, name_.c_str(), &actual, AT_SYMLINK_NOFOLLOW) &&
               same(expected, actual);
    }

public:
    explicit StagingFile(int directory) : directory_(directory), name_(temp_name()) {
        int fd = ::openat(directory_, name_.c_str(),
            O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
        if (fd < 0) io_error("create private staging file", errno);
        fd_ = Fd(fd);
    }

    ~StagingFile() {
        if (!published_ && still_ours())
            ::unlinkat(directory_, name_.c_str(), 0);
    }

    void write(const Producer& produce) {
        if (::fchmod(fd_.get(), 0600)) io_error("set snapshot mode", errno);
        write_buffered(fd_.get(), produce);
        if (::fsync(fd_.get())) io_error("sync snapshot data", errno);
    }

    void commit(const std::string& leaf) {
        if (!still_ours()) throw Error("staging file identity changed");
        if (stop_requested) throw Interrupted{};
        // The kernel arbitrates concurrent writers. A preflight existence
        // test alone would permit an overwrite in the check-to-rename gap.
        if (::syscall(SYS_renameat2, directory_, name_.c_str(), directory_, leaf.c_str(),
                      RENAME_NOREPLACE))
            io_error("publish snapshot " + display(leaf), errno);
        published_ = true;
        if (::fsync(directory_))
            io_error("snapshot published, destination directory sync failed", errno);
    }
};

} // namespace

Destination::Destination(const std::string& path, const Scanner* guard, const Scanner* second_guard)
    : guard_(guard), second_guard_(second_guard) {
    const auto split = path.rfind('/');
    parent_ = split == std::string::npos ? std::string(".") :
              split == 0 ? std::string("/") : path.substr(0, split);
    leaf_ = split == std::string::npos ? path : path.substr(split + 1);
    if (leaf_.empty() || leaf_ == "." || leaf_ == "..") throw Error("invalid output filename");
    directory_ = parent_directory(parent_);
    validate();
}

void Destination::validate_directory() const {
    auto current = parent_directory(parent_);
    if (!same(info(directory_.get()), info(current.get())))
        throw Error("output directory changed");
    if (guard_) guard_->require_external(directory_.get());
    if (second_guard_) second_guard_->require_external(directory_.get());
}

void Destination::require_distinct_directory(int input) const {
    if (same(info(directory_.get()), info(input)))
        throw Error("save output outside the recording directory");
}

void Destination::require_empty_directory() const {
    validate_directory();
    Fd copy(::openat(directory_.get(), ".", O_RDONLY | O_CLOEXEC | O_DIRECTORY | O_NOFOLLOW));
    if (copy.get() < 0) io_error("open recording directory", errno);
    auto close = [](DIR* dir) { ::closedir(dir); };
    std::unique_ptr<DIR, decltype(close)> dir(::fdopendir(copy.get()), close);
    if (!dir) io_error("inspect recording directory", errno);
    copy.release();
    for (;;) {
        errno = 0;
        const auto* row = ::readdir(dir.get());
        if (!row) {
            if (errno) io_error("read recording directory", errno);
            return;
        }
        const std::string_view name(row->d_name);
        if (name != "." && name != "..") throw Error("--record-steps requires an empty directory");
    }
}

void Destination::select_leaf(std::string leaf) {
    if (leaf.empty() || leaf == "." || leaf == ".." || leaf.find('/') != std::string::npos)
        throw Error("invalid output filename");
    leaf_ = std::move(leaf);
    validate();
}

void Destination::validate() const {
    validate_directory();
    struct stat item{};
    if (!::fstatat(directory_.get(), leaf_.c_str(), &item, AT_SYMLINK_NOFOLLOW)) {
        redirections().check(item, leaf_, false);
        throw Error("destination exists, refusing to replace " + display(leaf_));
    }
    if (errno != ENOENT) io_error("inspect destination " + display(leaf_), errno);
}

void write_buffered(int fd, const Producer& produce, Sha256* checksum) {
    Sink sink(fd, checksum);
    std::ostream stream(&sink);
    stream.exceptions(std::ios::badbit | std::ios::failbit);
    produce(stream);
    stream.flush();
}

Fd Destination::scratch() const {
    validate();
    // No directory entry is ever created. With O_EXCL even linkat cannot
    // publish this O_TMPFILE. Closing the last handle releases the data.
    Fd file(::openat(directory_.get(), ".", O_TMPFILE | O_EXCL | O_RDWR |
                     O_CLOEXEC | O_NOFOLLOW, 0600));
    if (file.get() < 0)
        io_error("create anonymous snapshot chunk (destination must support O_TMPFILE)", errno);
    return file;
}

void Destination::write(const Producer& produce, const std::function<void()>& before_commit) const {
    validate();
    StagingFile staged(directory_.get());
    staged.write(produce);
    validate();
    if (before_commit) {
        before_commit();
        // Output may have blocked while the root or target was replaced.
        validate();
    }
    staged.commit(leaf_);
}

} // namespace pq
