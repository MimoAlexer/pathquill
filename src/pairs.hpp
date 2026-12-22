#pragma once

#include "model.hpp"

#include <functional>

namespace pq::wire {

// One sorted union of before/after entries, including equal pairs.
// A null pointer represents absence. At least one entry is present.
// Borrowed data lasts only until the callback returns.
using PairVisitor = std::function<void(const Key&, const Entry*, const Entry*)>;
// A second visit must read the same verified inputs. Reports stay private
// until all requested visits succeed.
using PairScan = std::function<void(const PairVisitor&)>;

} // namespace pq::wire
