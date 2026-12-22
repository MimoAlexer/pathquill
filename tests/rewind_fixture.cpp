// Link only into the test executable with GNU ld --wrap=lseek.
// Count zero-offset rewinds across all relevant descriptors in call order.
#include <atomic>
#include <cerrno>
#include <cstdlib>
#include <unistd.h>

extern "C" off_t __real_lseek(int, off_t, int);

extern "C" off_t __wrap_lseek(int fd, off_t offset, int whence) {
    if (offset == 0 && whence == SEEK_SET) {
        const auto ordinal = [](const char* name) {
            const char* text = std::getenv(name);
            if (text && text[0] >= '1' && text[0] <= '9') {
                const auto first = static_cast<unsigned>(text[0] - '0');
                if (!text[1]) return first;
                if (text[1] >= '0' && text[1] <= '9' && !text[2])
                    return 10u * first + static_cast<unsigned>(text[1] - '0');
            }
            return 0u;
        };
        static const auto fail_at = ordinal("PATHQUILL_TEST_REWIND");
        static const auto wait_at = ordinal("PATHQUILL_TEST_WAIT");
        static std::atomic<unsigned long long> rewinds{0};
        const auto here = ++rewinds;
        if (here == wait_at) {
            // The parent controls a deterministic file replacement without
            // ever naming, opening or changing a path inside this helper.
            constexpr char message[] = "rewind pending\n";
            char reply{};
            if (::write(STDERR_FILENO, message, sizeof(message) - 1) != sizeof(message) - 1 ||
                ::read(STDIN_FILENO, &reply, 1) != 1 || reply != 'g') {
                errno = EIO;
                return -1;
            }
        }
        if (here == fail_at) {
            errno = EIO;
            return -1;
        }
    }
    return __real_lseek(fd, offset, whence);
}
