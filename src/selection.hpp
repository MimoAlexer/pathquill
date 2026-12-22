#pragma once

#include "model.hpp"

namespace pq {

// Reporting selections are independent of a snapshot's capture policy.
struct Selection {
    Strings labels, only, omit;

    void normalize() {
        for (auto* list : {&labels, &only, &omit}) {
            std::sort(list->begin(), list->end());
            list->erase(std::unique(list->begin(), list->end()), list->end());
        }
    }
};

class Selector {
    Filters filters_;
    Strings labels_;
    bool all_roots_, any_omit_;
public:
    Selector(const Selection& options, const Policy& saved)
        : filters_(Policy{{}, options.only, options.omit}),
          labels_(options.labels.empty() ? saved.roots : options.labels),
          all_roots_(options.labels.empty()), any_omit_(!options.omit.empty()) {
        if (!all_roots_)
            for (const auto& label : labels_)
                if (!std::binary_search(saved.roots.begin(), saved.roots.end(), label))
                    throw Error("unknown saved root label " + label);
    }
    const Strings& labels() const { return labels_; }
    bool matches(const Key& key) const {
        if (!all_roots_ && !std::binary_search(labels_.begin(), labels_.end(), key.first))
            return false;
        std::string_view path = key.second;
        if (!filters_.includes(path)) return false;
        if (!any_omit_) return true;
        // Excluded directories cut off descendants even when the original
        // capture policy omitted the directory row from a sparse snapshot.
        for (;;) {
            if (filters_.excludes(path)) return false;
            auto slash = path.rfind('/');
            if (slash == std::string_view::npos) return true;
            path = path.substr(0, slash);
        }
    }
};

} // namespace pq
