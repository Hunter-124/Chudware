// The on-disk spelling of a file reference that a save writes (util/portable_ref.h).
#include "util/portable_ref.h"

#if defined(_WIN32)
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

namespace chudware::util {

std::filesystem::path spelledOnDisk(const std::filesystem::path& target,
                                    const std::filesystem::path& base) {
#if defined(_WIN32)
    namespace fs = std::filesystem;
    const fs::path want = target.lexically_normal();
    const fs::path from = base.lexically_normal();
    auto it = want.begin();
    fs::path out;
    // The folder shared with `base` keeps the spelling `base` has, so the written
    // reference stays relative to it.
    for (auto b = from.begin(); it != want.end() && b != from.end() && *it == *b; ++it, ++b)
        out /= *it;
    for (; it != want.end(); ++it) {
        fs::path next = out / *it;
        const auto& name = it->native();
        if (!it->has_root_path() && name != L".." && name.find_first_of(L"*?") == name.npos) {
            // No wildcard, so this finds the one entry the name denotes, as it is stored.
            WIN32_FIND_DATAW found;
            const HANDLE h = FindFirstFileExW(next.c_str(), FindExInfoBasic, &found,
                                              FindExSearchNameMatch, nullptr, 0);
            if (h != INVALID_HANDLE_VALUE) {
                FindClose(h);
                next = out / fs::path(found.cFileName);
            }
        }
        out = std::move(next);
    }
    return out;
#else
    (void)base;
    return target;
#endif
}

}  // namespace chudware::util
