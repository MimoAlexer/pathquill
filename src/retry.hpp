#pragma once

#include "scan.hpp"

namespace pq {

struct Unstable : Error { using Error::Error; };

// The original two short pauses are always available. Opting in adds a
// bounded number of whole attempts, with every pin checked on both sides
// of a pause. Only an explicitly unstable observation may enter this path.
template<class Work, class Confirm, class Pause>
auto retry_scan(unsigned extra, Work attempt, Confirm confirm, Pause pause)
    -> decltype(attempt(0u)) {
    if (extra > max_unstable_retries)
        throw Error("--unstable-retries expects a number from 0 to 32");
    bool recovering = false;
    try {
        for (unsigned index = 0; ; ++index) {
            try {
                return attempt(index);
            } catch (const Unstable& e) {
                if (index >= quick_retries + extra) {
                    const auto reason = extra ? " (after " + std::to_string(index + 1) + " attempts)"
                                              : " (after three attempts)";
                    throw Error(std::string(e.what()) + reason);
                }
            }
            // A root failure here must propagate, including a typed lookup
            // failure that would have been retryable on a descendant.
            if (extra) {
                recovering = true;
                confirm();
            }
            const unsigned ms = index < quick_retries ? 10u :
                50u << std::min(4u, index - quick_retries);
            pause(std::chrono::milliseconds(ms));
            if (extra) confirm();
        }
    } catch (const Interrupted& signal) {
        throw Interrupted{recovering || signal.recovering};
    }
}

} // namespace pq
