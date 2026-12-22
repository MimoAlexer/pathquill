#include "net_watch.hpp"

#include <cstdlib>
#include <iostream>
#include <map>
#include <optional>
#include <random>
#include <set>
#include <string>
#include <vector>

namespace {

using pq::Entries;
using pq::Entry;
using pq::Key;
using Value = std::optional<Entry>;
using Originals = std::map<Key, Value>;

size_t polls = 0, events = 0;

void require(bool ok, const char* message) {
    if (ok) return;
    std::cerr << "watch net at poll " << polls << ", settled event " << events
              << ": " << message << '\n';
    std::exit(1);
}

// Digests of "abc" and "foo", respectively. These files have the same size.
const Entry abc{"file", 0644, 3,
    "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"};
const Entry foo{"file", 0644, 3,
    "2c26b46b68ffc68ff99b453c1d30413413422d706483bfa0f98a5e886266e7ae"};
const Entry private_abc{"file", 0600, 3, abc.value};
const Entry folder{"dir", 0755, 0, {}};
const Entry link_entry{"symlink", 0777, 0, "missing-\xfe"};
const Entry pipe_entry{"fifo", 0600, 0, {}};

Value lookup(const Entries& tree, const Key& key) {
    auto it = tree.find(key);
    if (it == tree.end()) return std::nullopt;
    return it->second;
}

// Build the expected answer afresh from both endpoints. No transition history
// or production diff, watcher or report-selection code enters this calculation.
Originals endpoint_oracle(const Entries& initial, const Entries& current) {
    Originals result;
    for (const auto& [key, original] : initial) {
        const auto now = current.find(key);
        if (now == current.end() || now->second != original)
            result.emplace(key, original);
    }
    for (const auto& item : current)
        if (!initial.count(item.first)) result.emplace(item.first, std::nullopt);
    return result;
}

class Trace {
    const Entries initial_;
    Entries last_;
    pq::WatchNet net_;
public:
    explicit Trace(const Entries& initial) : initial_(initial), last_(initial) {
        require(net_.originals().empty(), "new net must be empty");
    }

    void poll(const Entries& current) {
        ++polls;
        std::set<Key> keys;
        for (const auto& item : last_) keys.insert(item.first);
        for (const auto& item : current) keys.insert(item.first);
        for (const auto& key : keys) {
            const auto before = lookup(last_, key);
            const auto after = lookup(current, key);
            if (before == after) continue;
            ++events;
            net_.observe(key, pq::Change{before, after});
        }
        const auto expected = endpoint_oracle(initial_, current);
        require(net_.originals().size() == expected.size(), "stale or missing originals");
        require(net_.originals() == expected, "wrong keys or initial metadata");
        last_ = current;
    }
};

void examples() {
    const Key a{"app", "config"}, b{"art", "config"}, branch{"app", "src"};
    const Key old_name{"app", "src/\xff"}, new_name{"app", "src/\x80"};
    const Key scratch{"art", "scratch-\n\"\\"};
    const Entries initial{{a, abc}, {b, foo}, {branch, folder}, {old_name, foo}};
    Trace trace(initial);
    trace.poll(initial);
    // Same relative path across roots; mode-only change, deletion, rename,
    // and a transient addition settle in a single poll.
    Entries state{{a, private_abc}, {branch, folder}, {new_name, foo}, {scratch, pipe_entry}};
    trace.poll(state);
    trace.poll(state); // A silent poll must preserve all originals.
    state = {{a, foo}, {b, abc}, {branch, link_entry}, {scratch, folder}};
    trace.poll(state); // Original absence must survive a type replacement.
    state = {{b, foo}, {branch, folder}, {old_name, private_abc}};
    trace.poll(state); // Other root restored, transient gone, old name reused.
    trace.poll(initial);
    trace.poll({}); // Start a second burst after a complete reversion.
    trace.poll({{a, link_entry}, {b, private_abc}, {scratch, foo}});
    trace.poll(initial);

    Trace empty({});
    empty.poll(initial);
    empty.poll(state);
    empty.poll({});
}

void property() {
    std::mt19937 rng(0x4e455457u);
    const Entry values[] = {abc, foo, private_abc, folder, link_entry, pipe_entry};
    std::vector<Key> keys;
    for (const auto* label : {"A", "A0", "b", "z"})
        for (const auto* path : {"item", "item!", "item0", ".hidden", "tab\t",
                                 "quote\"", "back\\slash", "line\n", "\x80", "\xff"})
            keys.emplace_back(label, path);
    Entries initial;
    for (size_t i = 0; i < keys.size(); ++i)
        if (i % 3) initial.emplace(keys[i], values[i % 6]);
    Trace trace(initial);
    Entries current = initial;
    for (unsigned step = 1; step <= 1024; ++step) {
        if (step % 128 == 0) {
            current = initial;
        } else if (step % 31 == 0) {
            current.clear();
        } else if (step % 17 != 0) {
            // Multiple writes to one key in a poll settle as one transition.
            const auto writes = 1 + rng() % 12;
            for (unsigned i = 0; i < writes; ++i) {
                const auto& key = keys[rng() % keys.size()];
                const auto action = rng() % 10;
                if (action < 6) current.insert_or_assign(key, values[action]);
                else if (action < 8 || !initial.count(key)) current.erase(key);
                else current.insert_or_assign(key, initial.at(key));
            }
        }
        trace.poll(current);
    }
}

} // namespace

int main() {
    examples();
    property();
    std::cout << "watch net: " << polls << " polls, " << events
              << " settled transitions checked\n";
}
