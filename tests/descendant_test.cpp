#include "glob.hpp"

#include <cstdlib>
#include <iostream>
#include <string>
#include <utility>
#include <vector>

namespace {

std::size_t checked = 0;

void check(const pq::Glob& glob, const std::string& pattern,
           const std::string& prefix, bool expected) {
    ++checked;
    if (glob.could_match_descendant(prefix) != expected) {
        std::cerr << "glob [" << pattern << "] below [" << prefix
                  << "] expected " << expected << '\n';
        std::exit(1);
    }
}

void examples() {
    struct Example { std::string pattern, prefix; bool expected; };
    const Example cases[] = {
        {"leaf", "", true}, {"leaf", "leaf", false}, {"leaf", "leaf/x", false},
        {"*", "x", false}, {"**", "x", true}, {"a/*", "a", true},
        {"a/*", "a/b", false}, {"a/**", "a", true}, {"a/**", "b", false},
        {"**/leaf", "leaf", true}, {"a/**/b", "a/b/c", true},
        {"a/**/b", "A/b/c", false}, {"a/**/**/b", "a/c", true},
        {"src/*.cc", "src/nested", false}, {"src/**/*.cc", "src/nested", true},
        {"a*/b/leaf", "ab/x", false}, {"a*/b/leaf", "aa/b", true},
        {"[x]/file", "[x]", true}, {"[x]/file", "x", false},
        {"?/*", "\xff", true}, {"?/*", "\xc3\xa9", false},
        {"?" "?/*", "\xc3\xa9", true}, {"a/.*/file", "a/.x", true},
        {"**", ".", false}, {"**", "..", false}, {"**", "/x", false},
        {"**", "x//y", false}, {"**", "x/", false}, {"**", "x/../y", false},
        {"**", std::string("x\0y", 3), false}
    };
    for (const auto& t : cases)
        check(pq::Glob(t.pattern), t.pattern, t.prefix, t.expected);

    std::string long_prefix = "src";
    for (int i = 0; i < 20000; ++i) long_prefix += "/x";
    check(pq::Glob("src/**/leaf"), "deep", long_prefix, true);
    check(pq::Glob("src/*/leaf"), "deep", long_prefix, false);
    check(pq::Glob(long_prefix), "deep", long_prefix, false);
    check(pq::Glob(long_prefix + "/?"), "deep", long_prefix, true);
}

// The oracle uses a finite alphabet and a hand-written component truth table.
// It never calls either the production matcher or the pruning predicate.
const std::vector<std::string> names{"a", "b", "ab", ".x"};
const std::vector<std::string> tokens{"a", "b", "?", "*", "**", "a?", "*b", ".?"};
constexpr unsigned accepted[] = {0b0001, 0b0010, 0b0011, 0b1111, 0, 0b0100, 0b0110, 0b1000};
using Word = std::vector<std::size_t>;

std::vector<Word> words(std::size_t alphabet, int depth) {
    std::vector<Word> result(1); // Include the empty word.
    std::size_t first = 0;
    for (int d = 0; d < depth; ++d) {
        const auto last = result.size();
        for (std::size_t i = first; i < last; ++i) {
            for (std::size_t t = 0; t < alphabet; ++t) {
                auto next = result[i];
                next.push_back(t);
                result.push_back(std::move(next));
            }
        }
        first = last;
    }
    return result;
}

std::string render(const Word& word, const std::vector<std::string>& alphabet) {
    std::string text;
    for (auto index : word) {
        if (!text.empty()) text += '/';
        text += alphabet[index];
    }
    return text;
}

bool accepts(const Word& pattern, const Word& path, std::size_t i = 0, std::size_t j = 0) {
    if (i == pattern.size()) return j == path.size();
    if (tokens[pattern[i]] == "**") {
        for (auto k = j; k <= path.size(); ++k)
            if (accepts(pattern, path, i + 1, k)) return true;
        return false;
    }
    return j < path.size() && (accepted[pattern[i]] & (1u << path[j]))
        && accepts(pattern, path, i + 1, j + 1);
}

void property_test() {
    // Every normal token has a witness in names. Any matching descendant
    // can be shortened to at most one extra component per pattern token:
    // erase excess globstar matches while retaining at least one new name.
    // Thus this search checks false positives as well as false negatives.
    const auto patterns = words(tokens.size(), 3);
    const auto prefixes = words(names.size(), 4);
    const auto suffixes = words(names.size(), 3);
    for (const auto& pattern : patterns) {
        if (pattern.empty()) continue;
        const auto text = render(pattern, tokens);
        const pq::Glob glob(text);
        for (const auto& prefix : prefixes) {
            auto path = prefix;
            bool possible = false;
            for (const auto& suffix : suffixes) {
                if (suffix.empty()) continue;
                path.resize(prefix.size());
                path.insert(path.end(), suffix.begin(), suffix.end());
                if (accepts(pattern, path)) {
                    possible = true;
                    break;
                }
            }
            check(glob, text, render(prefix, names), possible);
        }
    }
}

} // namespace

int main() {
    examples();
    property_test();
    std::cout << "descendant: " << checked << " checks passed\n";
}
