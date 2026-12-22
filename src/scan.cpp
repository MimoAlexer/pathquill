#include "scan.hpp"
#include "fd.hpp"
#include "format.hpp"
#include "workers.hpp"
#include "redirect.hpp"
#include "retry.hpp"

#include <dirent.h>
#include <fcntl.h>
#include <linux/openat2.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

#include <cerrno>
#include <cstring>
#include <thread>

namespace pq {

struct HashCache {
    struct Item { struct stat identity; std::string digest; };
    std::map<Key, Item> files;
};

Scanner::Scanner(Roots roots, const Policy& policy, bool hash_cache, unsigned jobs,
                 ScanLimits limits)
    : roots_(std::move(roots)), filters_(policy),
      cache_(hash_cache ? std::make_shared<HashCache>() : nullptr), jobs_(jobs), limits_(limits) {
    if (jobs < 1 || jobs > 32) throw Error("--jobs expects a number from 1 to 32");
}

void ScanStats::emit(std::ostream& stream, uint64_t scan) const {
    stream << json(scan) << '\n' << std::flush;
    if (!stream) throw Error("cannot write scan statistics");
}

std::string ScanStats::json(uint64_t scan) const {
    using std::to_string;
    return "{\"schema\":\"pathquill.scan.v1\",\"scan\":" + to_string(scan) +
           ",\"roots\":" + to_string(roots) + ",\"entries\":" + to_string(entries) +
           ",\"files\":" + to_string(files) + ",\"hashed_files\":" + to_string(hashed_files) +
           ",\"bytes_hashed\":" + to_string(bytes_hashed) +
           ",\"cache_hits\":" + to_string(cache_hits) +
           ",\"directories\":" + to_string(directories) +
           ",\"pruned_dirs\":" + to_string(pruned_dirs) +
           ",\"excluded\":" + to_string(excluded) +
           ",\"retries\":" + to_string(retries) +
           ",\"elapsed_us\":" + to_string(elapsed_us) + "}";
}

namespace {

void cancelled() {
    if (stop_requested) throw Interrupted{};
}

[[noreturn]] void failure(const std::string& path, int code) {
    cancelled();
    auto msg = display(path) + ": " + std::strerror(code);
    if (code == ENOENT || code == ESTALE || code == EAGAIN ||
        code == ENOTDIR || code == EISDIR)
        throw Unstable(msg);
    if (code == ELOOP) msg += " (symlink traversal is disabled)";
    if (code == EXDEV) msg += " (nested mount or root escape refused)";
    if (code == ENOSYS) msg += " (Linux openat2 is required)";
    throw Error(msg);
}

// Each lookup constrains the kernel's path resolution. In particular, a
// rename or symlink swap between listing and opening cannot redirect a read
// through a symlink. O_PATH|O_NOFOLLOW opens the link itself for readlinkat.
Fd open_checked(int parent, const std::string& name, int flags,
                const std::string& path, bool root = false) {
    struct open_how how{};
    how.flags = static_cast<uint64_t>(flags | O_CLOEXEC);
    how.resolve = RESOLVE_NO_SYMLINKS | RESOLVE_NO_MAGICLINKS;
    if (!root) how.resolve |= RESOLVE_BENEATH | RESOLVE_NO_XDEV;
    int fd = static_cast<int>(::syscall(SYS_openat2, parent, name.c_str(),
                                        &how, sizeof(how)));
    if (fd < 0) failure(path, errno);
    return Fd(fd);
}

Fd open_root(const std::string& path) {
    return open_checked(AT_FDCWD, path, O_RDONLY | O_DIRECTORY | O_NONBLOCK, path, true);
}

struct stat status(int fd, const std::string& path) {
    struct stat s{};
    if (::fstat(fd, &s) != 0) failure(path, errno);
    return s;
}

bool same_object(const struct stat& a, const struct stat& b) {
    return a.st_dev == b.st_dev && a.st_ino == b.st_ino;
}

bool same_state(const struct stat& a, const struct stat& b) {
    auto same_time = [](timespec x, timespec y) {
        return x.tv_sec == y.tv_sec && x.tv_nsec == y.tv_nsec;
    };
    return same_object(a, b) && a.st_mode == b.st_mode && a.st_size == b.st_size &&
           same_time(a.st_mtim, b.st_mtim) && same_time(a.st_ctim, b.st_ctim);
}

void unchanged(const struct stat& a, const struct stat& b, const std::string& path) {
    if (!same_state(a, b)) throw Unstable(display(path) + ": changed during scan");
}

std::string file_digest(const Fd& file, const std::string& path, const struct stat& expected,
                        const std::atomic<bool>* abort = nullptr) {
    thread_local std::vector<char> buffer(128 * 1024);
    Sha256 hash;
    off_t remaining = expected.st_size;
    for (;;) {
        cancelled();
        if (abort && abort->load(std::memory_order_relaxed)) throw Interrupted{};
        auto n = ::read(file.get(), buffer.data(), buffer.size());
        if (n < 0) {
            if (errno == EINTR) continue;
            failure(path, errno);
        }
        if (!n) break;
        if (n > remaining) throw Unstable(display(path) + ": grew during read");
        remaining -= n;
        hash.update({buffer.data(), static_cast<size_t>(n)});
    }
    if (remaining != 0) throw Unstable(display(path) + ": file size changed during read");
    unchanged(expected, status(file.get(), path), path);
    return hash.finish();
}

std::string link_target(int fd, const std::string& path) {
    std::string out(256, '\0');
    for (;;) {
        auto n = ::readlinkat(fd, "", out.data(), out.size());
        if (n < 0) failure(path, errno);
        if (static_cast<size_t>(n) < out.size()) {
            out.resize(static_cast<size_t>(n));
            return out;
        }
        if (out.size() >= 65536) throw Error(display(path) + ": oversized link target");
        out.resize(out.size() * 2);
    }
}

std::string kind(mode_t mode) {
    if (S_ISREG(mode)) return "file";
    if (S_ISDIR(mode)) return "dir";
    if (S_ISLNK(mode)) return "symlink";
    if (S_ISFIFO(mode)) return "fifo";
    if (S_ISSOCK(mode)) return "socket";
    if (S_ISBLK(mode)) return "block";
    if (S_ISCHR(mode)) return "char";
    throw Error("unsupported directory entry type");
}

class Walk {
    const Filters& filters_;
    Entries& entries_;
    ScanStats& stats_;
    const HashCache* previous_;
    HashCache* next_;
    const Redirections& streams_ = redirections();
    unsigned jobs_;
    ScanBudget budget_;
    ScanBatches* batches_;
    struct Pending {
        Entries::iterator entry;
        struct stat identity;
        std::future<std::string> result;
    };
    std::deque<Pending> pending_;
    std::unique_ptr<HashWorkers> workers_;

    void store(Entries::iterator it, const struct stat& st, std::string digest) {
        if (next_) next_->files.emplace(it->first, HashCache::Item{st, digest});
        it->second.value = std::move(digest);
    }

    void finish_one() {
        auto& work = pending_.front();
        store(work.entry, work.identity, work.result.get());
        pending_.pop_front();
    }

    void drain_batch() {
        // Futures hold iterators into entries_. Finish all hashes before
        // handing a sorted batch to the writer or invalidating an iterator.
        while (!pending_.empty()) finish_one();
        batches_->accept(entries_);
        entries_.clear();
    }

    void hash_file(int parent, const std::string& name, Entries::iterator it,
                   const struct stat& st) {
        const auto& key = it->first;
        const auto& path = key.second;
        ++stats_.files;
        // Bound descriptor ownership before the next data file is opened.
        if (pending_.size() >= 2u * jobs_) finish_one();
        auto file = open_checked(parent, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_NOCTTY, path);
        unchanged(st, status(file.get(), path), path);
        if (previous_) {
            auto prior = previous_->files.find(key);
            if (prior != previous_->files.end() && same_state(st, prior->second.identity)) {
                ++stats_.cache_hits;
                store(it, st, prior->second.digest);
                return;
            }
        }
        ++stats_.hashed_files;
        stats_.bytes_hashed += static_cast<uint64_t>(st.st_size);
        if (jobs_ == 1) {
            store(it, st, file_digest(file, path, st));
            return;
        }
        // Lazy startup keeps a fully cached poll free of worker threads.
        if (!workers_) workers_ = std::make_unique<HashWorkers>(jobs_);
        auto digest = workers_->submit(
            [fd = std::move(file), relative = path, st](const std::atomic<bool>& abort) mutable {
                Fd owned = std::move(fd); // release before the future becomes ready
                return file_digest(owned, relative, st, &abort);
            });
        pending_.push_back(Pending{it, st, std::move(digest)});
    }

    struct CloseDir { void operator()(DIR* p) const { ::closedir(p); } };

public:
    Walk(const Filters& filters, Entries& entries, ScanStats& stats,
         const HashCache* previous, HashCache* next, unsigned jobs, ScanLimits limits,
         ScanBatches* batches)
        : filters_(filters), entries_(entries), stats_(stats), previous_(previous), next_(next),
          jobs_(jobs), budget_(limits), batches_(batches) {}

    void directory(const std::string& label, const std::string& prefix,
                   Fd& fd, const struct stat& initial, unsigned depth = 0) {
        if (depth > 512) throw Error("directory depth exceeds 512 at " + display(prefix));
        ++stats_.directories;
        const int parent = fd.get();
        std::unique_ptr<DIR, CloseDir> dir(::fdopendir(parent));
        if (!dir) failure(prefix, errno);
        fd.release();  // ownership transferred to DIR

        for (;;) {
            cancelled();
            errno = 0;
            auto* raw = ::readdir(dir.get());
            if (!raw) {
                if (errno) failure(prefix, errno);
                break;
            }
            std::string name(raw->d_name);
            if (name == "." || name == "..") continue;
            const auto path = prefix.empty() ? name : prefix + "/" + name;
            if (filters_.excludes(path)) {
                ++stats_.excluded;
                continue;
            }

            auto node = open_checked(parent, name, O_PATH | O_NOFOLLOW, path);
            const auto st = status(node.get(), path);
            const bool include = filters_.includes(path);
            if (S_ISREG(st.st_mode)) streams_.check(st, path, true);
            if (include) {
                Key key{label, path};
                Entry entry{kind(st.st_mode), static_cast<unsigned>(st.st_mode & 07777), 0, {}};
                if (S_ISREG(st.st_mode)) {
                    if (st.st_size < 0) throw Error(display(path) + ": invalid file size");
                    entry.size = static_cast<uint64_t>(st.st_size);
                }
                // Charge once per selected path before opening file data,
                // reusing a cached digest or handing work to another thread.
                budget_.account(entry);
                auto [it, fresh] = entries_.emplace(std::move(key), std::move(entry));
                if (!fresh) throw Unstable(display(path) + ": repeated directory entry");
                ++stats_.entries;
                if (S_ISREG(st.st_mode)) {
                    hash_file(parent, name, it, st);
                } else if (S_ISLNK(st.st_mode)) {
                    it->second.value = link_target(node.get(), path);
                }
                if (batches_ && entries_.size() == batches_->max_entries) drain_batch();
            }
            if (S_ISDIR(st.st_mode) && filters_.descendants(path)) {
                auto child = open_checked(parent, name, O_RDONLY | O_DIRECTORY |
                                          O_NONBLOCK | O_NOFOLLOW, path);
                unchanged(st, status(child.get(), path), path);
                node.reset();  // retain only the readable directory per level
                directory(label, path, child, st, depth + 1);
                continue; // directory() checks its handle again after traversal
            }
            if (S_ISDIR(st.st_mode)) ++stats_.pruned_dirs;
            unchanged(st, status(node.get(), path), path);
        }
        // Validate a directory only after its outstanding hashes succeed.
        while (!pending_.empty()) finish_one();
        unchanged(initial, status(parent, prefix), prefix);
    }
};

} // namespace

// Keeping an O_PATH handle open prevents inode reuse if the original
// directory is removed and recreated between watch polls.
struct RootPin {
    Fd handle;
    struct stat identity;
    explicit RootPin(const std::string& root)
        : handle(open_checked(AT_FDCWD, root, O_PATH | O_DIRECTORY, root, true)),
          identity(status(handle.get(), root)) {}
};

void Scanner::validate_roots() const {
    if (pins_.size() != roots_.size()) throw Error("incomplete root bindings");
    for (const auto& [label, root] : roots_) {
        auto current = open_checked(AT_FDCWD, root, O_PATH | O_DIRECTORY, root, true);
        if (!same_object(status(current.get(), root), pins_.at(label)->identity))
            throw Error("root " + label + " changed during output");
    }
}

void Scanner::require_external(int directory) const {
    // Device and inode comparisons handle relative paths, ".." and alternate
    // spellings. This walks directory handles, never enumerating other trees.
    validate_roots();
    auto cursor = open_checked(directory, ".", O_PATH | O_DIRECTORY, "output", true);
    for (size_t depth = 0; depth < 8192; ++depth) {
        auto here = status(cursor.get(), "output directory");
        for (const auto& [label, pin] : pins_)
            if (same_object(here, pin->identity))
                throw Error("output must be outside root " + label);
        auto parent = open_checked(cursor.get(), "..", O_PATH | O_DIRECTORY, "output parent", true);
        if (same_object(here, status(parent.get(), "output parent"))) return;
        cursor = std::move(parent);
    }
    throw Error("output directory ancestry exceeds limit");
}

void Scanner::pin_roots() {
    for (const auto& [label, root] : roots_) {
        cancelled();
        auto& pin = pins_[label];
        if (!pin) pin = std::make_shared<RootPin>(root);
    }
}

Entries Scanner::scan(bool force_rehash, unsigned unstable_retries, ScanBatches* batches) {
    if (batches && cache_) throw Error("snapshot chunks cannot be used with a watch cache");
    const auto started = std::chrono::steady_clock::now();
    if (unstable_retries > max_unstable_retries)
        throw Error("--unstable-retries expects a number from 0 to 32");

    // A failed walk may never reach the last root. Establish all identities
    // up front for recovery so even an unvisited root cannot be substituted.
    if (unstable_retries) pin_roots();
    auto verify_roots = [&] {
        for (const auto& [label, root] : roots_) {
            cancelled();
            auto fd = open_root(root);
            if (!same_object(status(fd.get(), root), pins_.at(label)->identity))
                throw Error("root " + label + " was replaced, refusing to switch trees");
        }
    };
    auto pause = [](std::chrono::milliseconds delay) {
        using Clock = std::chrono::steady_clock;
        const auto until = Clock::now() + delay;
        while (Clock::now() < until) {
            cancelled();
            std::this_thread::sleep_until(
                std::min(until, Clock::now() + std::chrono::milliseconds(25)));
        }
        cancelled();
    };

    return retry_scan(unstable_retries, [&](unsigned attempt) {
        cancelled();
        if (batches) batches->restart();
        Entries result;
        ScanStats current;
        auto next = cache_ ? std::make_shared<HashCache>() : nullptr;
        const bool rehash = force_rehash || attempt > quick_retries;
        Walk walk(filters_, result, current, rehash ? nullptr : cache_.get(), next.get(),
                  jobs_, limits_, batches);
        for (const auto& [label, root] : roots_) {
            auto fd = open_root(root);
            const auto st = status(fd.get(), root);
            auto& pin = pins_[label];
            if (!pin) pin = std::make_shared<RootPin>(root);
            if (!same_object(st, pin->identity))
                throw Error("root " + label + " was replaced, refusing to switch trees");
            walk.directory(label, "", fd, st);
            auto checked = open_root(root);
            unchanged(st, status(checked.get(), root), root);
        }
        if (unstable_retries) verify_roots();
        if (batches) {
            if (!result.empty()) batches->accept(result);
            result.clear();
            batches->finish(current.entries);
        }
        current.roots = roots_.size();
        current.retries = attempt;
        auto spent = std::chrono::steady_clock::now() - started;
        current.elapsed_us = static_cast<uint64_t>(
            std::chrono::duration_cast<std::chrono::microseconds>(spent).count());
        // Only a fully validated scan may replace the prior cache.
        // Removed or filtered paths disappear immediately on success.
        cache_ = std::move(next);
        stats_ = current;
        return result;
    }, verify_roots, pause);
}

} // namespace pq
