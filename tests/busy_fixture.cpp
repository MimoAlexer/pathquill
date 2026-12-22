// Linked only into build/busy_fixture using GNU ld --wrap=read. The
// production executable contains no fixture triggers. All real operations
// still use the scanner's existing descriptors and bounded read sizes.
#include <atomic>
#include <cerrno>
#include <csignal>
#include <cstdlib>
#include <sys/stat.h>
#include <string_view>
#include <unistd.h>

extern "C" ssize_t __real_read(int, void*, size_t);

extern "C" ssize_t __wrap_read(int fd, void* buffer, size_t size) {
    const auto n = __real_read(fd, buffer, size);
    if (n <= 0) return n;
    const std::string_view content(static_cast<const char*>(buffer), static_cast<size_t>(n));
    // Simulate a silently changed scratch read. Only the returned test
    // buffer changes. No bytes are ever written to a source or scratch fd.
    const char* fault = std::getenv("PATHQUILL_TEST_CHUNK_READ");
    const auto* kind = std::getenv("PATHQUILL_TEST_TEMP_KIND");
    const std::string_view category = kind ? kind : "run";
    const std::string_view prefix = (category == "order" || category == "order-tail") ? "Q\t" :
                                    category == "duplicates" ? "D\t" :
                                    category == "counts" ? "C\t" :
                                    category == "ordinal" ? "I\t" :
                                    category == "signature" ? "S\t" :
                                    category == "pair" ? "P\t" :
                                    category == "report" ? "{\"schema\":\"pathquill.change.v1\"" :
                                    category == "snapshot" ? "{\"schema\":\"pathquill.snapshot.v1\"" :
                                    "{\"root\":";
    if (fault && fault[0] >= '1' && fault[0] <= '5' && !fault[1] &&
        content.substr(0, prefix.size()) == prefix) {
        struct stat info{};
        if (!::fstat(fd, &info) && S_ISREG(info.st_mode) && !info.st_nlink) {
            static std::atomic<unsigned> seen{0};
            if (++seen == static_cast<unsigned>(fault[0] - '0')) {
                if (category == "order-tail") {
                    // Damage the second record after a one-row ranking cutoff.
                    const auto next = content.find("\nQ\t");
                    if (next != content.npos && next + 3 < content.size())
                        static_cast<char*>(buffer)[next + 3] ^= 1;
                    return n;
                }
                if (category == "signature" || category == "pair" || category == "counts" ||
                    category == "duplicates" || category == "ordinal" || category == "order") {
                    // Alter a field byte without changing framing or the
                    // record length. Run validation must still catch it.
                    if (content.size() > 2) static_cast<char*>(buffer)[2] ^= 1;
                    return n;
                }
                const auto pos = content.find("\"mode\":\"");
                if (pos != content.npos && content.size() - pos > 11)
                    static_cast<char*>(buffer)[pos + 11] ^= 1;
            }
        }
    }
    const auto newline = content.find('\n');
    if (newline == content.npos || content.substr(0, 6) != "PQFIX:") return n;
    const auto tag = content.substr(0, newline);
    static std::atomic<unsigned> reads{0};
    const unsigned index = ++reads;
    if (tag == "PQFIX:pause" && index == 1) {
        constexpr char message[] = "scan paused\n";
        char answer{};
        if (::write(STDERR_FILENO, message, sizeof(message) - 1) != sizeof(message) - 1 ||
            __real_read(STDIN_FILENO, &answer, 1) != 1 || answer != 'g') {
            errno = EIO;
            return -1;
        }
    }
    // EOF on the first read of a nonempty regular file exercises the
    // ordinary size-change path. One fixture contains just one marked file.
    if ((tag == "PQFIX:short:2" && index <= 2) ||
        (tag == "PQFIX:short:3" && index <= 3) ||
        (tag == "PQFIX:short:4" && index <= 4)) return 0;
    if (tag == "PQFIX:later:3" || tag == "PQFIX:interrupt:3") {
        if (index >= 2 && index <= 4) return 0;
        if (tag == "PQFIX:interrupt:3" && index == 5) std::raise(SIGINT);
    }
    if (tag == "PQFIX:io:1" && index == 1) {
        errno = EIO;
        return -1;
    }
    return n;
}
