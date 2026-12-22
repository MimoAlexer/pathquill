#include "budget.hpp"

#include <iostream>

namespace {

using namespace pq;
constexpr uint64_t max_value = ScanLimits::unlimited;
size_t checked = 0;

Entry regular(uint64_t size) { return Entry{"file", 0600, size, {}}; }

void expect(ScanBudget& budget, const Entry& entry, std::string_view flag = {}) {
    ++checked;
    try {
        budget.account(entry);
    } catch (const Error& e) {
        if (flag.empty() || std::string_view(e.what()).find(flag) == std::string_view::npos)
            throw;
        return;
    }
    if (!flag.empty()) throw Error("scan accepted a limit violation");
}

void boundaries() {
    ScanBudget huge({});
    expect(huge, regular(max_value / 2));
    expect(huge, regular(max_value / 2));
    expect(huge, regular(2), "--limit-bytes");
    expect(huge, regular(1));
    expect(huge, regular(1), "--limit-bytes");
    expect(huge, regular(0));

    ScanBudget at_zero({3, 0, 0});
    expect(at_zero, regular(1), "--limit-file-bytes");
    expect(at_zero, Entry{"symlink", 0777, 0, "target"});
    expect(at_zero, Entry{"dir", 0755, 0, {}});
    expect(at_zero, regular(0));
    expect(at_zero, regular(0), "--limit-entries");
}

void small_sequences() {
    // Try every combination of selected entries in a three-element stream.
    // Negative values describe metadata-only entries. A rejected entry must
    // leave both independent budgets untouched.
    for (unsigned entries = 0; entries <= 3; ++entries) {
        for (unsigned bytes = 0; bytes <= 6; ++bytes) {
            for (unsigned single = 0; single <= 3; ++single) {
                for (unsigned n = 0; n < 125; ++n) {
                    ScanBudget budget({entries, bytes, single});
                    unsigned left = entries, space = bytes;
                    for (unsigned scale : {1u, 5u, 25u}) {
                        unsigned kind = (n / scale) % 5;
                        const bool metadata = !kind;
                        unsigned amount = metadata ? 0 : kind - 1;
                        auto entry = metadata ? Entry{"fifo", 0600, 0, {}} : regular(amount);
                        if (!left) expect(budget, entry, "--limit-entries");
                        else if (amount > single) expect(budget, entry, "--limit-file-bytes");
                        else if (amount > space) expect(budget, entry, "--limit-bytes");
                        else {
                            expect(budget, entry);
                            --left;
                            space -= amount;
                        }
                    }
                }
            }
        }
    }
}

} // namespace

int main() {
    boundaries();
    small_sequences();
    std::cout << "budget: " << checked << " accounting decisions passed\n";
}
