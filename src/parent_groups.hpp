#pragma once

#include "runs.hpp"

namespace pq {

// Assign each selected path to exactly one parent prefix. A shorter path
// stays at its deepest parent. The empty prefix is rendered as ".".
inline std::string_view parent_bucket(std::string_view path, unsigned depth) {
    size_t length = 0;
    for (unsigned i = 0; i < depth; ++i) {
        const auto slash = path.find('/', length ? length + 1 : 0);
        if (slash == std::string_view::npos) break;
        length = slash;
    }
    return path.substr(0, length);
}

// Entries arrive sorted by (label, raw path). The direct children of a
// directory may be interleaved with subtrees, but its slash-prefixed
// range is contiguous. Keep only active frames and one copy of the path.
template<class Counts>
class ParentGroups {
    struct Frame {
        size_t length;
        Counts counts{};
    };

    const unsigned depth_;
    Key last_;
    std::vector<Frame> open_;

    bool contains(const std::string& label, std::string_view path) const {
        if (label != last_.first) return false;
        const auto n = open_.back().length;
        return n == 0 || (path.size() >= n &&
               (path.size() == n || path[n] == '/') &&
               path.substr(0, n) == std::string_view(last_.second).substr(0, n));
    }

    template<class Sink>
    void close(const Sink& sink) {
        const auto& frame = open_.back();
        sink(Key{last_.first, frame.length ? last_.second.substr(0, frame.length) : "."},
             frame.counts);
        open_.pop_back();
    }

public:
    explicit ParentGroups(unsigned depth) : depth_(depth) {}

    template<class Sink>
    Counts& enter(const Key& key, const Sink& sink) {
        const auto path = parent_bucket(key.second, depth_);
        while (!open_.empty() && !contains(key.first, path)) close(sink);
        if (open_.empty() || open_.back().length != path.size())
            open_.push_back(Frame{path.size(), {}});
        last_.first = key.first;
        last_.second.assign(path);
        return open_.back().counts;
    }

    template<class Sink>
    void finish(const Sink& sink) {
        while (!open_.empty()) close(sink);
    }
};

// Group completion order need not match key order. Even equal scores
// must compare the entire key before evicting a retained group.
template<class Row>
class GroupReport {
    const unsigned depth_;
    const uint64_t largest_;
    runs::OrderedReport* ordered_;
    std::vector<Row> rows_;

    static bool better(const Row& a, const Row& b) {
        const auto left = a.score(), right = b.score();
        return left != right ? left > right : a.key < b.key;
    }

public:
    GroupReport(unsigned depth, uint64_t largest, runs::OrderedReport* ordered)
        : depth_(depth), largest_(largest), ordered_(ordered) {}

    void add(Row row) {
        if (ordered_) {
            ordered_->add(row.key, row.score(), row.json(depth_));
            return;
        }
        if (largest_ && rows_.size() == largest_) {
            if (!better(row, rows_.front())) return;
            std::pop_heap(rows_.begin(), rows_.end(), better);
            rows_.pop_back();
        }
        rows_.emplace_back(std::move(row));
        if (largest_) std::push_heap(rows_.begin(), rows_.end(), better);
    }

    bool emit(std::ostream& out) {
        if (ordered_) return ordered_->emit(out);
        if (largest_)
            std::sort_heap(rows_.begin(), rows_.end(), better);
        else
            std::sort(rows_.begin(), rows_.end(),
                      [](const Row& a, const Row& b) { return a.key < b.key; });
        for (const auto& row : rows_) out << row.json(depth_) << '\n';
        return !rows_.empty();
    }
};

} // namespace pq
