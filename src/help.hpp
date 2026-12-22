#pragma once

#include <iosfwd>
#include <string_view>

namespace pq {

void print_help(std::ostream& out, std::string_view command = {});

} // namespace pq
