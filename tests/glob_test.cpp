#include "glob.hpp"

#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace {

using View = std::string_view;
using Words = std::vector<std::string>;
std::size_t checks = 0;

void check(const pq::Glob& glob, View pattern, View path, bool want) {
    ++checks;
    if (glob.matches(path) != want) {
        std::cerr << "glob [" << pattern << "] on [" << path
                  << "] expected " << want << '\n';
        std::exit(1);
    }
}

void examples() {
    struct Example { std::string pattern, path; bool want; };
    const Example cases[] = {
        {"foo", "foo", true}, {"foo", "sub/foo", false}, {"Foo", "foo", false},
        {"*", ".env", true}, {"*", "tmp/x", false}, {"a*b", "ab", true},
        {"a*?", "a", false}, {"a*?", "a*", true}, {"a*?*", "a?", true},
        {"dir/*", "dir/.dot", true}, {"dir/*", "dir", false},
        {"**", "file", true}, {"**", "a/b/c", true},
        {"**/*.cc", ".cc", true}, {"**/*.cc", ".src/f.cc", true},
        {"a/**", "a", true}, {"a/**", "ab", false},
        {"a/**/z", "a/z", true}, {"a/**/z", "a/b/c/z", true},
        {"a/**/**/z", "a/z", true}, {"**/**/**", "a", true},
        {"**/x/**/y", "x/x/y", true}, {"**/x/**/y", "x/y/z", false},
        {"**/x/y", "a/x/x/y", true}, {"**/x/y", "a/x/y/z", false},
        {"**/x/y/**", "a/x/y/z", true}, {"**/*/x", "x", false},
        {"[ab]", "a", false}, {"[ab]", "[ab]", true},
        {R"(a\b)", "a/b", false}, {R"(a\b)", R"(a\b)", true},
        {"a{b,c}", "ac", false}, {"!test", "!test", true},
        {"?", "\xc3\xa9", false}, {"??", "\xc3\xa9", true},
        {"?", "\xff", true}, {"\xfe", "\xff", false},
        {"a?b", "a\nb", true}, {"*.log", " x\t.log", true}
    };
    for (const auto& t : cases)
        check(pq::Glob(t.pattern), t.pattern, t.path, t.want);

    const Words invalid_paths = {"", "/", "/x", "x/", "a//x", ".", "..", "x/.",
                                 "./x", "x/../y", "x/..", std::string("a\0b", 3)};
    const pq::Glob all("**");
    for (const auto& path : invalid_paths)
        check(all, "**", path, false);

    Words invalid = invalid_paths;
    invalid.insert(invalid.end(), {"***", "x**", "**x", "x/***/y", "x/a**b/y", "?**?"});
    for (const auto& p : invalid) {
        ++checks;
        try {
            const pq::Glob bad(p);
            std::cerr << "invalid pattern accepted [" << p << "]\n";
            std::exit(1);
        } catch (const std::invalid_argument&) {}
    }
}

// Small, intentionally exhaustive oracle. Try every possible wildcard width.
// Only the short generated cases below use these recursive functions.
bool reference_name(View p, View name) {
    if (p.empty()) return name.empty();
    if (p.front() == '*') {
        for (std::size_t n = 0; n <= name.size(); ++n)
            if (reference_name(p.substr(1), name.substr(n))) return true;
        return false;
    }
    return !name.empty() && (p.front() == '?' || p.front() == name.front())
        && reference_name(p.substr(1), name.substr(1));
}

std::pair<View, View> split(View v) {
    const auto pos = v.find('/');
    if (pos == View::npos) return {v, {}};
    return {v.substr(0, pos), v.substr(pos + 1)};
}

bool reference_path(View p, View path) {
    if (p.empty()) return path.empty();
    auto [head, tail] = split(p);
    if (head == "**") {
        while (!reference_path(tail, path)) {
            if (path.empty()) return false;
            path = split(path).second;
        }
        return true;
    }
    auto [name, rest] = split(path);
    return !path.empty() && reference_name(head, name) && reference_path(tail, rest);
}

Words combinations(const Words& alphabet, const std::string& sep, int max_depth) {
    Words all;
    Words level{""};
    for (int depth = 0; depth < max_depth; ++depth) {
        Words next;
        for (const auto& prefix : level)
            for (const auto& token : alphabet)
                next.push_back(prefix + (depth ? sep : "") + token);
        all.insert(all.end(), next.begin(), next.end());
        level = std::move(next);
    }
    return all;
}

void compare_oracle() {
    const auto names = combinations({"a", "b", "*", "?"}, "", 4);
    for (const auto& p : combinations({"a", "b", "*", "?"}, "", 5)) {
        if (p.find("**") != std::string::npos) continue;
        const pq::Glob g(p);
        for (const auto& name : names) check(g, p, name, reference_name(p, name));
    }

    const auto paths = combinations({"a", "b", "aa", "ab", ".b"}, "/", 3);
    for (const auto& p : combinations({"a", "b", "?", "*", "**", "*a*", "a?", ".*"}, "/", 3)) {
        const pq::Glob g(p);
        for (const auto& path : paths) check(g, p, path, reference_path(p, path));
    }
}

void adversarial() {
    std::string bytes, components, path;
    for (int i = 0; i < 100; ++i) {
        bytes += "*a";
        components += "**/a/";
        path += "a/a/";
    }
    check(pq::Glob(bytes + "z"), "many stars", std::string(200, 'a'), false);
    check(pq::Glob(components + "z"), "many globstars", path + "b", false);
    check(pq::Glob(components + "z"), "many globstars", path + "z", true);
    std::string deep;
    for (int i = 0; i < 20000; ++i) deep += "a/";
    check(pq::Glob("**/tail"), "deep path", deep + "tail", true);
    check(pq::Glob(deep + "tail"), "deep pattern", deep + "tail", true);
}

} // namespace

int main() {
    examples();
    compare_oracle();
    adversarial();
    std::cout << "glob: " << checks << " checks passed\n";
}
