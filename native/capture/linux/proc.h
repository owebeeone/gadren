#pragma once

#include "limits.hpp"
#include <array>
#include <charconv>
#include <filesystem>
#include <fcntl.h>
#include <optional>
#include <string_view>
#include <unistd.h>

namespace gadren::proc {
using Path = std::filesystem::path;
using Text = std::string_view;
using Count = long long;
inline const Path root = Path{"/"} / "proc";

struct File {
    int descriptor;

    explicit File(const Path &path) : descriptor(open(path.c_str(), O_RDONLY | O_CLOEXEC)) {}

    File(const File &parent, const char *name)
        : descriptor(openat(parent.descriptor, name, O_RDONLY | O_CLOEXEC)) {}

    ~File() {
        if (descriptor >= 0) {
            close(descriptor);
        }
    }

    File(const File &) = delete;
    File &operator=(const File &) = delete;
};

inline std::string read(const File &file) {
    if (file.descriptor < 0) {
        return {};
    }
    std::string data;
    std::array<char, 8192> buffer;
    while (true) {
        const auto count = ::read(file.descriptor, buffer.data(), buffer.size());
        if (count == 0) {
            return data;
        }
        if (count < 0) {
            if (errno == EINTR) {
                continue;
            }
            return {};
        }
        data.append(buffer.data(), count);
    }
}

inline std::string read(const Path &path) {
    return read(File(path));
}

inline Text take(Text &text, Text delimiters = " \t\n") {
    const auto first = text.find_first_not_of(delimiters);
    if (first == Text::npos) {
        text = {};
        return {};
    }
    text.remove_prefix(first);
    const auto field = text.substr(0, text.find_first_of(delimiters));
    text.remove_prefix(field.size());
    return field;
}

inline std::optional<Count> number(Text token) {
    if (!token.empty()) {
        Count value{};
        const auto end = token.data() + token.size();
        const auto result = std::from_chars(token.data(), end, value);
        if (result.ec == std::errc{} && result.ptr == end && value >= 0) {
            return value;
        }
    }
    return std::nullopt;
}

inline Text field(Text text, Text label) {
    // Missing RSS fields are common for kernel threads. Search directly
    // instead of tokenising the entire status file for each absent key.
    auto pos = text.find(label);
    while (pos != Text::npos) {
        if (pos == 0 || text[pos - 1] == '\n') {
            text.remove_prefix(pos + label.size());
            return text.substr(0, text.find('\n'));
        }
        pos = text.find(label, pos + 1);
    }
    return {};
}

struct Stat {
    std::string name;
    Count parent;
    Count group;
    Count cpu;
    Count threads;
    Count birth;

    static std::optional<Stat> parse(Text data) {
        const auto start = data.find('(');
        const auto end = data.rfind(')');
        if (start == Text::npos || end == Text::npos || start >= end) {
            return {};
        }
        const auto name = data.substr(start + 1, end - start - 1);
        data.remove_prefix(end + 1);

        // Linux proc_pid_stat columns, counting from 1 and including pid and comm.
        enum Column {
            state = 3,
            ppid = 4,
            pgid = 5,
            user = 14,
            system = 15,
            count = 20,
            created = 22
        };

        std::array<Text, created + 1> fields;
        for (auto i = static_cast<int>(state); i <= created; ++i) {
            fields[i] = take(data);
        }
        const auto p = number(fields[ppid]), g = number(fields[pgid]), u = number(fields[user]),
                   s = number(fields[system]), n = number(fields[count]),
                   b = number(fields[created]);
        if (!(p && g && u && s && n && b) || *b >= linux_boot_tick) {
            return {};
        }
        // Only a verified tick zero gets the reserved token. A failed stat
        // read still follows the sample-scoped unknown identity path.
        const auto birth_token = *b ? *b : linux_boot_tick;
        return Stat{std::string(name), *p, *g, *u + *s, *n, birth_token};
    }
};
} // namespace gadren::proc
