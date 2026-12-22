#pragma once

#include "format.hpp"

#include <charconv>
#include <limits>

namespace pq {

// The reader accepts exactly the canonical NDJSON produced by this version.
// Literal field names and order are checked by callers. It deliberately has
// no recursive general-purpose JSON value or support for skipped fields.
class Cursor {
    std::string_view rest_;

    static int digit(char c) {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        throw Error("invalid lowercase hex");
    }

    unsigned code_unit() {
        if (rest_.size() < 4) throw Error("incomplete Unicode escape");
        unsigned result = 0;
        for (char c : rest_.substr(0, 4)) {
            if (c >= 'A' && c <= 'F') c = static_cast<char>(c + ('a' - 'A'));
            result = result * 16 + static_cast<unsigned>(digit(c));
        }
        rest_.remove_prefix(4);
        return result;
    }

    void unicode(std::string& out) {
        unsigned value = code_unit();
        if (value >= 0xd800 && value <= 0xdbff) {
            expect("\\u");
            unsigned low = code_unit();
            if (low < 0xdc00 || low > 0xdfff) throw Error("invalid surrogate pair");
            value = 0x10000 + ((value - 0xd800) << 10) + low - 0xdc00;
        } else if (value >= 0xdc00 && value <= 0xdfff) {
            throw Error("unpaired low surrogate");
        }
        auto push = [&](unsigned v) { out += static_cast<char>(v); };
        if (value <= 0x7f) {
            push(value);
        } else {
            if (value <= 0x7ff) {
                push(0xc0 | (value >> 6));
            } else {
                if (value <= 0xffff) push(0xe0 | (value >> 12));
                else {
                    push(0xf0 | (value >> 18));
                    push(0x80 | ((value >> 12) & 63));
                }
                push(0x80 | ((value >> 6) & 63));
            }
            push(0x80 | (value & 63));
        }
    }

    char byte() {
        if (rest_.size() < 2) throw Error("incomplete hex byte");
        auto value = static_cast<char>(16 * digit(rest_[0]) + digit(rest_[1]));
        rest_.remove_prefix(2);
        return value;
    }

public:
    explicit Cursor(std::string_view line) : rest_(line) {}

    bool take(std::string_view literal) {
        if (rest_.substr(0, literal.size()) != literal) return false;
        rest_.remove_prefix(literal.size());
        return true;
    }

    void expect(std::string_view literal) {
        if (!take(literal)) throw Error("unexpected field or token, expected " + quote(literal));
    }

    // Only editable filter profiles allow whitespace between tokens.
    void whitespace() {
        auto n = rest_.find_first_not_of(" \t\r\n");
        rest_.remove_prefix(n == std::string_view::npos ? rest_.size() : n);
    }

    void end() const {
        if (!rest_.empty()) throw Error("trailing data");
    }

    uint64_t number() {
        uint64_t n = 0;
        auto r = std::from_chars(rest_.data(), rest_.data() + rest_.size(), n);
        if (r.ec != std::errc{} || (rest_[0] == '0' && r.ptr != rest_.data() + 1))
            throw Error("invalid unsigned integer");
        rest_.remove_prefix(static_cast<size_t>(r.ptr - rest_.data()));
        return n;
    }

    std::string str() {
        expect("\"");
        std::string out;
        while (!rest_.empty()) {
            char c = rest_[0];
            rest_.remove_prefix(1);
            if (c == '"') {
                if (!utf8(out) || out.find('\0') != std::string::npos)
                    throw Error("invalid UTF-8 or NUL in string");
                return out;
            }
            if (static_cast<unsigned char>(c) < 0x20) throw Error("unescaped control byte");
            if (c != '\\') {
                out += c;
                continue;
            }
            if (take("\"")) out += '"';
            else if (take("\\")) out += '\\';
            else if (take("n")) out += '\n';
            else if (take("r")) out += '\r';
            else if (take("t")) out += '\t';
            else if (take("b")) out += '\b';
            else if (take("f")) out += '\f';
            else if (take("/")) out += '/';
            else if (take("u")) unicode(out);
            else throw Error("unsupported escape sequence");
        }
        throw Error("unterminated string");
    }

    std::string raw(std::string_view field) {
        if (!take("null")) return str();
        expect(",\"");
        expect(field);
        expect("_hex\":\"");
        std::string out;
        while (!take("\"")) out += byte();
        if (utf8(out) || out.find('\0') != std::string::npos)
            throw Error("invalid raw byte field");
        return out;
    }

    Strings strings() {
        expect("[");
        Strings result;
        if (!take("]")) {
            do {
                auto s = str();
                if (!result.empty() && s <= result.back())
                    throw Error("array must be sorted and unique");
                result.push_back(std::move(s));
            } while (take(","));
            expect("]");
        }
        return result;
    }

    std::string digest() {
        auto s = str();
        if (s.size() != 64 || s.find_first_not_of("0123456789abcdef") != std::string::npos)
            throw Error("invalid SHA-256 digest");
        return s;
    }
};

} // namespace pq
