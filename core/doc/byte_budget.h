// Cheap size estimates and undo-stack trimming shared by the document sessions.
#pragma once

#include <cstddef>
#include <string>
#include <vector>

#include <nlohmann/json.hpp>

namespace chudware::doc {

// Approximate resident bytes of a JSON value.
inline std::size_t json_bytes(const nlohmann::json& value) {
    constexpr std::size_t kMapNode = 32;
    std::size_t total = sizeof(nlohmann::json);
    if (value.is_string()) {
        const auto& text = value.get_ref<const std::string&>();
        total += sizeof(text) + text.size();
    } else if (value.is_array()) {
        for (const auto& item : value) total += json_bytes(item);
    } else if (value.is_object()) {
        for (auto it = value.begin(); it != value.end(); ++it)
            total += kMapNode + sizeof(std::string) + it.key().size() + json_bytes(it.value());
    }
    return total;
}

// Undo snapshots are whole documents, so a count alone does not bound memory.
constexpr std::size_t kUndoStackBytes = 256u * 1024u * 1024u;  // per stack
constexpr std::size_t kUndoMinSteps = 10;  // kept however large the document is

// Drop the oldest entries (front) past `max_count`, or past `max_bytes` while more than
// `min_count` remain. `bytes_of(entry)` gives one entry's size.
template <typename Entry, typename BytesOf>
void trim_undo_stack(std::vector<Entry>& stack, std::size_t max_count, std::size_t max_bytes,
                     std::size_t min_count, BytesOf bytes_of) {
    std::size_t total = 0;
    for (const Entry& entry : stack) total += bytes_of(entry);
    std::size_t drop = 0;
    while (stack.size() - drop > max_count ||
           (stack.size() - drop > min_count && total > max_bytes))
        total -= bytes_of(stack[drop++]);
    stack.erase(stack.begin(), stack.begin() + static_cast<std::ptrdiff_t>(drop));
}

}  // namespace chudware::doc
