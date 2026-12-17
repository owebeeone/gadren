#pragma once

#include "types.h"
#include "proc.h"
#include <pwd.h>
#include <set>

namespace gadren {
template <class Traits> class Platform {
    using Frame = Inventory<Traits>;
    using Pid = typename Traits::Pid;
    using Birth = typename Traits::Birth;
    using Network = typename Traits::Network;
    using Duration = typename Traits::Duration;
    using Account = typename Traits::Account;
    using Path = proc::Path;
    using Text = proc::Text;
    const long frequency = sysconf(_SC_CLK_TCK);
    const long page = sysconf(_SC_PAGESIZE);
    std::map<Account, std::string> names;
    static constexpr auto sector_bytes = 512;
    static constexpr auto kibibyte = 1024;

    static std::optional<Network> traffic(Text data) {
        using namespace proc;
        Network result{};
        take(data, "\n");
        take(data, "\n");
        bool found = false;
        while (!data.empty()) {
            auto line = take(data, "\n");
            if (line.empty()) {
                break;
            }
            const auto split = line.rfind(':');
            if (split == Text::npos) {
                return {};
            }
            line.remove_prefix(split + 1);
            // Two groups of eight counters, first receive then transmit.
            for (auto direction : {&result.received_bytes, &result.sent_bytes}) {
                auto bytes = number(take(line)), packets = number(take(line));
                if (!bytes || !packets) {
                    return {};
                }
                *direction += *bytes;
                auto &total = direction == &result.received_bytes ? result.received_packets
                                                                  : result.sent_packets;
                total += *packets;
                for (int skip = 2; skip < 8; ++skip) {
                    take(line);
                }
            }
            found = true;
        }
        if (!found) {
            return {};
        }
        return result;
    }

    static void system(Frame &frame) {
        using namespace proc;
        const auto memory = proc::read(root / "meminfo");
        auto total = field(memory, "MemTotal:"), available = field(memory, "MemAvailable:");
        frame.batch.total = number(take(total)).value() * kibibyte;
        frame.batch.available = number(take(available)).value() * kibibyte;
        const auto stat = proc::read(root / "stat");
        Text lines = stat;
        take(lines, "\n");
        while (!lines.empty()) {
            auto line = take(lines, "\n");
            if (!take(line).starts_with("cpu")) {
                break;
            }
            Count elapsed = 0, idle = 0;

            // Guest ticks are already included in user/nice.
            enum Cpu { idle_time = 3, io_wait = 4, steal = 7 };

            for (int i = 0; i <= steal; ++i) {
                const auto ticks = number(take(line)).value_or(0);
                elapsed += ticks;
                if (i == idle_time || i == io_wait) {
                    idle += ticks;
                }
            }
            frame.cores.push_back({{elapsed - idle}, {elapsed}});
        }
        auto &io = frame.io;
        if (auto net = traffic(proc::read(root / "net" / "dev"))) {
            io.network_bytes_received = net->received_bytes;
            io.network_packets_received = net->received_packets;
            io.network_bytes_sent = net->sent_bytes;
            io.network_packets_sent = net->sent_packets;
        }
        const auto disks = proc::read(root / "diskstats");
        lines = disks;
        while (!lines.empty()) {
            auto line = take(lines, "\n");
            if (line.empty()) {
                break;
            }
            take(line);
            take(line);
            const auto device = take(line);
            std::error_code error;
            if (device.empty() ||
                !std::filesystem::exists(Path{"/"} / "sys" / "block" / device, error)) {
                continue;
            }
            // Each operation group has count, merges, sectors, milliseconds.
            for (auto field : {&io.disk_read_bytes, &io.disk_written_bytes}) {
                take(line);
                take(line);
                if (auto sectors = number(take(line))) {
                    *field = field->value_or(0) + *sectors * sector_bytes;
                }
                take(line);
            }
        }
    }

    static std::string network_id(const proc::File &dir) {
        std::array<char, 64> buffer;
        const auto size = readlinkat(dir.descriptor, "ns/net", buffer.data(), buffer.size());
        if (size <= 0) {
            return {};
        }
        const Text link(buffer.data(), size);
        constexpr Text prefix = "net:[";
        if (link.starts_with(prefix) && link.ends_with(']')) {
            auto id = link.substr(prefix.size(), link.size() - prefix.size() - 1);
            if (proc::number(id)) {
                return std::string(id);
            }
        }
        return {};
    }

    void owner(Frame &frame, typename Traits::Row &row, Account uid) {
        row.uid = uid.value;
        if (!names.contains(uid)) {
            std::array<char, 16384> storage;
            passwd user{};
            passwd *result = nullptr;
            if (getpwuid_r(uid.value, &user, storage.data(), storage.size(), &result) != 0 ||
                !result) {
                return;
            }
            names.emplace(uid, user.pw_name);
        }
        row.username = frame.keep(names.at(uid));
    }

    void process(Frame &frame, Pid pid, const Path &dir, std::set<std::string> &seen) {
        using namespace proc;
        // Resolve all files relative to one open proc directory. A reused PID
        // cannot redirect later opens to the replacement process.
        File handle(dir);
        const auto stat =
            handle.descriptor < 0 ? std::nullopt : Stat::parse(proc::read(File(handle, "stat")));
        if (!stat) {
            std::error_code error;
            if (std::filesystem::exists(dir, error)) {
                frame.add(pid, Traits::unknown, Traits::unknown_name);
            }
            return;
        }
        const auto status = proc::read(File(handle, "status"));
        const auto io = proc::read(File(handle, "io"));
        const auto id = network_id(handle);
        auto &entry = frame.add(pid, Birth{stat->birth}, frame.keep(stat->name));
        entry.cpu = std::chrono::duration_cast<Duration>(
            std::chrono::duration<double>(static_cast<double>(stat->cpu) / frequency));
        auto &row = entry.row;
        row.ppid = stat->parent;
        row.pgid = stat->group;
        row.threads = stat->threads;
        // The shared count in statm is the file-backed and shmem RSS.
        auto resident = field(status, "VmRSS:"), file = field(status, "RssFile:"),
             shmem = field(status, "RssShmem:");
        auto rss = number(take(resident)), mapped = number(take(file)),
             shared = number(take(shmem));
        if (rss && mapped && shared) {
            row.rss = *rss * kibibyte;
            row.shared = (*mapped + *shared) * kibibyte;
        } else {
            const auto memory = proc::read(File(handle, "statm"));
            Text pages = memory;
            take(pages);
            if (auto count = number(take(pages))) {
                row.rss = *count * page;
            }
            if (auto count = number(take(pages))) {
                row.shared = *count * page;
            }
        }
        auto ids = field(status, "Uid:");
        take(ids);
        if (auto uid = number(take(ids))) {
            owner(frame, row, Account{static_cast<unsigned>(*uid)});
        }
        auto reads = field(io, "read_bytes:"), writes = field(io, "write_bytes:");
        row.disk_read_bytes = number(take(reads));
        row.disk_written_bytes = number(take(writes));
        if (!id.empty()) {
            row.netns = frame.keep(id);
            if (!seen.contains(id)) {
                auto totals = traffic(proc::read(File(handle, "net/dev")));
                if (totals && network_id(handle) == id) {
                    seen.insert(id);
                    totals->netns = *row.netns;
                    frame.networks.push_back(*totals);
                }
            }
        }
    }

  public:
    static void binary_output() {}

    void read(Inventory<Traits> &frame) {
        if (frequency <= 0 || page <= 0) {
            throw std::runtime_error("unknown kernel units");
        }
        std::set<std::string> seen;
        for (const auto &item : std::filesystem::directory_iterator(proc::root)) {
            if (auto pid = proc::number(item.path().filename().string())) {
                process(frame, Pid{*pid}, item.path(), seen);
            }
        }
        system(frame);
    }
};
} // namespace gadren
