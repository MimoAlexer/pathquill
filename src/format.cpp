#include "records.hpp"

namespace pq {

bool utf8(std::string_view s) {
    for (size_t i = 0; i < s.size();) {
        unsigned char first = s[i++];
        if (first < 0x80) continue;
        if (first < 0xc2 || first > 0xf4) return false;
        unsigned n = first < 0xe0 ? 1 : first < 0xf0 ? 2 : 3;
        if (s.size() - i < n) return false;
        unsigned char second = s[i];
        if ((first == 0xe0 && second < 0xa0) || (first == 0xed && second >= 0xa0) ||
            (first == 0xf0 && second < 0x90) || (first == 0xf4 && second >= 0x90))
            return false;
        while (n--) if ((static_cast<unsigned char>(s[i++]) & 0xc0) != 0x80) return false;
    }
    return true;
}

std::string quote(std::string_view s) {
    std::string out = "\"";
    for (char c : s) {
        switch (c) {
        case '"': out += "\\\""; break;
        case '\\': out += "\\\\"; break;
        case '\t': out += "\\t"; break;
        case '\r': out += "\\r"; break;
        case '\n': out += "\\n"; break;
        case '\b': out += "\\b"; break;
        case '\f': out += "\\f"; break;
        default:
            if (static_cast<unsigned char>(c) < 0x20)
                out += "\\u00" + hex({&c, 1});
            else out += c;
        }
    }
    out += '"';
    return out;
}

std::string display(std::string_view bytes) {
    return utf8(bytes) ? quote(bytes) : "hex(" + hex(bytes) + ")";
}

namespace wire {

std::string raw(std::string_view field, std::string_view value) {
    return utf8(value) ? quote(value)
                       : "null,\"" + std::string(field) + "_hex\":\"" + hex(value) + "\"";
}

std::string array(const Strings& items) {
    std::string out = "[";
    for (const auto& s : items) {
        if (out.size() > 1) out += ",";
        out += quote(s);
    }
    return out + "]";
}

std::string header(const Policy& policy, uint64_t count) {
    return "{\"schema\":\"pathquill.snapshot.v1\",\"roots\":" + array(policy.roots) +
           ",\"include\":" + array(policy.include) + ",\"exclude\":" + array(policy.exclude) +
           ",\"entries\":" + std::to_string(count);
}

std::string sealed(const std::string& prefix, const std::string& digest) {
    return prefix + ",\"sha256\":" + quote(digest) + "}";
}

std::string fields(const Entry& e) {
    std::string mode(4, '0');
    for (unsigned i = 0; i < 4; ++i)
        mode[3-i] = static_cast<char>('0' + ((e.mode >> (3*i)) & 7));
    auto out = "\"kind\":" + quote(e.kind) + ",\"mode\":" + quote(mode);
    if (e.kind == "file")
        out += ",\"size\":" + std::to_string(e.size) + ",\"sha256\":" + quote(e.value);
    if (e.kind == "symlink") out += ",\"target\":" + raw("target", e.value);
    return out;
}

std::string location(const Key& key) {
    return "\"root\":" + quote(key.first) + ",\"path\":" + raw("path", key.second);
}

void parse_location(Cursor& cursor, Key& key) {
    cursor.expect("{\"root\":");
    key.first = cursor.str();
    cursor.expect(",\"path\":");
    key.second = cursor.raw("path");
}

std::string row(const Key& key, const Entry& e) {
    return "{" + location(key) + "," + fields(e) + "}";
}

void parse_entry_row(std::string_view line, Key& key, Entry& entry) {
    Cursor cursor(line);
    parse_location(cursor, key);
    cursor.expect(",");
    entry = parse_fields(cursor);
    cursor.expect("}");
    cursor.end();
    if (line != row(key, entry)) throw Error("noncanonical record");
}

std::string object(const std::optional<Entry>& e) {
    return e ? "{" + fields(*e) + "}" : "null";
}

Entry parse_fields(Cursor& c) {
    Entry e;
    c.expect("\"kind\":");
    e.kind = c.str();
    c.expect(",\"mode\":");
    auto mode = c.str();
    if (mode.size() != 4 || mode.find_first_not_of("01234567") != std::string::npos)
        throw Error("invalid mode");
    for (char v : mode) e.mode = e.mode * 8 + static_cast<unsigned>(v - '0');
    if (e.kind == "file") {
        c.expect(",\"size\":");
        e.size = c.number();
        if (e.size > static_cast<uint64_t>(std::numeric_limits<int64_t>::max()))
            throw Error("file too large");
        c.expect(",\"sha256\":");
        e.value = c.digest();
    } else if (e.kind == "symlink") {
        c.expect(",\"target\":");
        e.value = c.raw("target");
        if (e.value.empty()) throw Error("empty link target");
    } else if (e.kind != "dir" && e.kind != "fifo" && e.kind != "socket" &&
               e.kind != "block" && e.kind != "char") {
        throw Error("unknown entry kind");
    }
    return e;
}

} // namespace wire

using namespace wire;

std::string change_json(const Key& key, const Change& change, uint64_t scan) {
    std::string out = "{\"schema\":\"pathquill.change.v1\"";
    if (scan) out += ",\"scan\":" + std::to_string(scan);
    return out + "," + location(key) + ",\"event\":" + quote(change.event()) +
           ",\"before\":" + object(change.before) + ",\"after\":" + object(change.after) + "}";
}

std::string move_json(const Key& destination, const std::string& source,
                      const Entry& before, const Entry& after) {
    return "{\"schema\":\"pathquill.change.v1\"," + location(destination) +
           ",\"event\":\"moved\",\"from_path\":" + raw("from_path", source) +
           ",\"basis\":\"unique-file-content\",\"before\":{" + fields(before) +
           "},\"after\":{" + fields(after) + "}}";
}

std::string wire::snapshot_digest(const Policy& policy, const Entries& entries) {
    Sha256 hash;
    const auto prefix = header(policy, entries.size());
    // Every state used by a delta must be representable as a snapshot,
    // including intermediate states that are never written to disk.
    static const size_t trailer = sealed("", std::string(64, '0')).size();
    if (prefix.size() > max_header - trailer) throw Error("snapshot header too large");
    hash.update(prefix + "}\n");
    for (const auto& [key, entry] : entries) {
        auto line = row(key, entry);
        if (line.size() > max_record) throw Error("entry too large to encode");
        hash.update(line);
        hash.update("\n");
    }
    return hash.finish();
}

std::string write_snapshot(std::ostream& out, const Policy& policy, const Entries& entries) {
    const auto prefix = header(policy, entries.size());
    auto digest = snapshot_digest(policy, entries);
    auto first = sealed(prefix, digest);
    if (first.size() > max_header) throw Error("snapshot header too large");
    out << first << '\n';
    for (const auto& [key, entry] : entries)
        out << row(key, entry) << '\n';
    return digest;
}

void compatible(const Policy& a, const Policy& b) {
    if (a.roots != b.roots) throw Error("different root labels, refusing comparison");
    if (!(a == b)) throw Error("different filters, refusing comparison");
}

} // namespace pq
