#include "manifest.hpp"

#include "redirect.hpp"
#include "scan.hpp"

#include <algorithm>
#include <charconv>
#include <cstring>
#include <dirent.h>

namespace pq {
namespace {

[[noreturn]] void io_error(const std::string& name, int code) {
    throw Error("recording " + display(name) + ": " + std::strerror(code));
}

Fd open_directory(const std::string& path) {
    struct open_how how{};
    how.flags = O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NONBLOCK;
    how.resolve = RESOLVE_NO_SYMLINKS | RESOLVE_NO_MAGICLINKS;
    Fd result(static_cast<int>(::syscall(SYS_openat2, AT_FDCWD, path.c_str(), &how, sizeof(how))));
    if (result.get() < 0) io_error(path, errno);
    return result;
}

FileStamp stamp(int fd) {
    struct stat st{};
    if (::fstat(fd, &st)) io_error("directory", errno);
    return FileStamp(st);
}

} // namespace

size_t steps_through(const Manifests& files, uint64_t scan) {
    if (!scan || files.empty() || !files.front().recording) return 0;
    auto first = files.begin();
    if (first->name == "base.pq") ++first;
    const auto end = std::upper_bound(first, files.end(), scan,
        [](uint64_t n, const Manifest& step) { return n < Recording::step_scan(step.name); });
    return static_cast<size_t>(end - first);
}

uint64_t Recording::step_scan(std::string_view name) {
    if (name.size() != 31 || name.substr(0, 5) != "step-" || name.substr(25) != ".delta")
        return 0;
    uint64_t number = 0;
    const auto end = name.data() + 25;
    auto result = std::from_chars(name.data() + 5, end, number);
    return result.ec == std::errc{} && result.ptr == end ? number : 0;
}

Recording::Recording(std::string path)
    : path_(std::move(path)), directory_(open_directory(path_)), original_(stamp(descriptor())),
      entries_(inspect()) {
    if (!entries_.count("base.pq")) throw Error("recording has no base.pq");
    if (!(stamp(descriptor()) == original_)) throw Error("recording changed during discovery");
}

Recording::Members Recording::inspect() const {
    // A dup would share the directory offset with previous enumerations.
    Fd copy(::openat(descriptor(), ".", O_RDONLY | O_CLOEXEC | O_DIRECTORY | O_NOFOLLOW));
    if (copy.get() < 0) io_error(path_, errno);
    auto close = [](DIR* dir) { ::closedir(dir); };
    std::unique_ptr<DIR, decltype(close)> dir(::fdopendir(copy.get()), close);
    if (!dir) io_error(path_, errno);
    copy.release();
    Members result;
    std::string problem;
    for (;;) {
        if (stop_requested) throw Interrupted{};
        errno = 0;
        const auto* row = ::readdir(dir.get());
        if (!row) {
            if (errno) io_error(path_, errno);
            break;
        }
        std::string name(row->d_name);
        if (name == "." || name == "..") continue;
        struct stat st{};
        if (::fstatat(descriptor(), name.c_str(), &st, AT_SYMLINK_NOFOLLOW))
            io_error(name, errno);
        // Check every member before reporting a format error. A later
        // member might be the same inode as redirected diagnostics.
        try {
            redirections().check(st, name, false);
        } catch (const Error& error) {
            problem = error.what();
        }
        if (!S_ISREG(st.st_mode) || (name != "base.pq" && !step_scan(name)))
            problem = "unexpected recording member " + display(name);
        else if (!result.try_emplace(name, st).second)
            problem = "duplicate recording member " + display(name);
    }
    if (!problem.empty()) throw Error(problem);
    return result;
}

void Recording::validate() const {
    auto current = open_directory(path_);
    if (!(stamp(current.get()) == original_) || inspect() != entries_ ||
        !(stamp(descriptor()) == original_))
        throw Error("recording changed while being read");
}

} // namespace pq
