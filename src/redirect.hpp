#pragma once

#include "fd.hpp"
#include "format.hpp"

#include <cerrno>
#include <fcntl.h>
#include <linux/openat2.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

namespace pq {

// Even a diagnostic would corrupt a colliding input. This signal bypasses
// ordinary exception wrappers and is handled silently at the CLI boundary.
struct UnsafeDiagnostics {};

class Redirections {
    struct Identity {
        struct stat info{};
        explicit Identity(int fd) {
            if (::fstat(fd, &info) != 0) info.st_mode = 0;
        }
        bool matches(const struct stat& st) const {
            return S_ISREG(info.st_mode) && info.st_dev == st.st_dev && info.st_ino == st.st_ino;
        }
    };
    Identity output_{STDOUT_FILENO}, diagnostics_{STDERR_FILENO};

public:
    void check(const struct stat& st, const std::string& path, bool live) const {
        if (diagnostics_.matches(st)) throw UnsafeDiagnostics{};
        if (output_.matches(st))
            throw Error(display(path) + (live ? ": redirect output outside the scanned roots"
                                              : ": standard output would modify an input file"));
    }

    // Check saved inputs and destinations only when stderr is a regular
    // file. A later read or publish checks the opened object again.
    void protect_diagnostics(const std::string& path) const {
        if (path.empty() || !S_ISREG(diagnostics_.info.st_mode)) return;
        struct open_how how{};
        how.flags = O_PATH | O_CLOEXEC;
        how.resolve = RESOLVE_NO_SYMLINKS | RESOLVE_NO_MAGICLINKS;
        Fd probe(static_cast<int>(::syscall(SYS_openat2, AT_FDCWD, path.c_str(),
                                            &how, sizeof(how))));
        // A symlink is never followed to identify a log. When stderr is
        // regular, a link prevents safely ruling out an alias to that file.
        if (probe.get() < 0 && errno == ELOOP) throw UnsafeDiagnostics{};
        struct stat st{};
        if (probe.get() >= 0 && ::fstat(probe.get(), &st) == 0 && diagnostics_.matches(st))
            throw UnsafeDiagnostics{};
    }
};

inline const Redirections& redirections() {
    static const Redirections streams;
    return streams;
}

} // namespace pq
