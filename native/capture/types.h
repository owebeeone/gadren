#pragma once

#include <chrono>
#include <cmath>
#include <compare>
#include <deque>
#include <map>
#include <memory>
#include <optional>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#include "wire.hpp"
#include "limits.hpp"

namespace gadren {
using namespace std::chrono_literals;

template <class Tag, class Rep = long long> struct Quantity {
    Rep value{};
    auto operator<=>(const Quantity &) const = default;
};

struct WireTraits {
    using Pid = Quantity<struct ProcessTag>;
    using Birth = Quantity<struct BirthTag>;
    using Sequence = Quantity<struct SequenceTag>;
    using Capacity = Quantity<struct SampleCapacityTag, int>;
    static constexpr Capacity default_capacity{8};
    static constexpr Capacity max_capacity{256};
    using Ticks = Quantity<struct TickTag>;
    using Account = Quantity<struct AccountTag, unsigned>;
    using Duration = std::chrono::nanoseconds;
    using Interval = std::chrono::milliseconds;
    using Clock = std::chrono::steady_clock;
    using Wall = std::chrono::system_clock;
    using Row = taut::Row;
    using Patch = taut::Patch;
    using Batch = taut::Batch;
    using Network = taut::Network;
    using IO = taut::SystemIO;
    using Buffer = taut::Buf;
    using Part = taut::Part;
    static constexpr Birth unknown{};
    static constexpr Sequence initial{};
    static constexpr Sequence baseline{-1};
    static constexpr auto unknown_name = "Restricted";
    static constexpr auto metrics_only = "unavailable";
    static constexpr auto minimum = 250ms;
    static constexpr auto maximum = 60s;
};

template <class Traits> struct Load {
    typename Traits::Ticks busy;
    typename Traits::Ticks total;
};

// Generated TAUT string views borrow their backing storage until encoding ends.
// Keep two generations alive to compare identities and make patches.
template <class Traits> struct Inventory {
    using Pid = typename Traits::Pid;
    using Birth = typename Traits::Birth;
    using Duration = typename Traits::Duration;
    using Row = typename Traits::Row;

    struct Process {
        Row row{};
        std::optional<Duration> cpu;
    };

    std::deque<std::string> arena;
    std::map<Pid, Process> processes;
    std::vector<Load<Traits>> cores;
    std::vector<typename Traits::Network> networks;
    typename Traits::IO io{};
    typename Traits::Batch batch{};

    std::string_view keep(std::string text) {
        if (!taut::cbor_detail::valid_utf8(text)) {
            for (auto &ch : text) {
                if (static_cast<unsigned char>(ch) >= 128) {
                    ch = '?';
                }
            }
        }
        return arena.emplace_back(std::move(text));
    }

    Process &add(Pid pid, Birth birth, std::string_view name) {
        auto [pos, added] = processes.try_emplace(pid);
        if (!added) {
            throw std::runtime_error("duplicate process");
        }
        auto &row = pos->second.row;
        row.pid = pid.value;
        row.birth = birth.value;
        row.name = name;
        row.detail = Traits::metrics_only;
        return pos->second;
    }
};
} // namespace gadren
