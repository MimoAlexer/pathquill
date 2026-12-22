#include "duplicates.hpp"
#include "format.hpp"
#include "query_source.hpp"

#include <unistd.h>

#include <iostream>
#include <sstream>

namespace {

// Feed an explicitly generated regular file to the real verified reader.
struct Fixture {
    char name[48] = "./build/duplicate-blocks-XXXXXX";
    int fd = ::mkstemp(name);
    Fixture() {
        if (fd < 0) throw pq::Error("cannot create block test fixture");
    }
    ~Fixture() {
        ::close(fd);
        ::unlink(name);
    }
    void save(const pq::Snapshot& data) const {
        std::ostringstream encoded;
        pq::write_snapshot(encoded, data);
        const auto bytes = encoded.str();
        if (::write(fd, bytes.data(), bytes.size()) != static_cast<ssize_t>(bytes.size()))
            throw pq::Error("fixture write failed");
    }
};

pq::Snapshot inventory() {
    pq::Snapshot snapshot{{{"a", "b"}, {}, {}}, {}};
    for (const auto& root : snapshot.policy.roots) {
        auto& rows = snapshot.entries;
        rows[{root, "dir"}] = pq::Entry{"dir", 0755, 0, {}};
        rows[{root, "dir/link"}] = pq::Entry{"symlink", 0777, 0, "10"};
        for (unsigned n = 10; n < 27; ++n) {
            // A very common group, a group crossing both roots, a pair
            // local to one block, and varying excluded or empty records.
            auto payload = std::to_string(n) + root;
            if (n % 3 == 0) payload = "every third file";
            if (n == 10 || n == 26) payload = "shared";
            if (root == "b" && (n == 11 || n == 12)) payload = "pair";
            if (n == 22) payload.clear();
            pq::Sha256 hash;
            hash.update(payload);
            rows[{root, "dir/" + std::to_string(n)}] =
                pq::Entry{"file", 0640u + (n % 2), payload.size(), hash.finish()};
        }
    }
    return snapshot;
}

} // namespace

int main() {
    Fixture fixture;
    fixture.save(inventory());
    unsigned runs = 0;
    for (const auto& selection : std::vector<pq::Selection>{
             {}, {{"b"}, {"dir/1?"}, {"dir/10"}}, {{}, {"dir/2?"}, {}},
             {{"a"}, {"dir/10"}, {}}, {{}, {"absent"}, {}}}) {
        for (bool summary : {false, true}) {
            pq::InventoryOptions options;
            options.summary = summary;
            options.minimum = 0;
            std::ostringstream expected;
            pq::wire::QuerySource source({pq::Manifest(fixture.name)}, false);
            bool status = pq::duplicates(expected, source, selection, options);
            for (size_t size : {1u, 2u, 3u, 7u, 9u, 16u, 17u, 18u, 33u, 34u, 35u}) {
                std::ostringstream actual;
                const auto found = pq::duplicates(actual, source, selection, options,
                                                      pq::DuplicatePlan{nullptr, 0, size});
                if (found != status || actual.str() != expected.str())
                    throw pq::Error("different duplicate results for block " + std::to_string(size));
                ++runs;
            }
        }
    }
    std::cout << "duplicate blocks: " << runs << " byte-identical reports and statuses\n";
}
