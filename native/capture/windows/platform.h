#pragma once

#include "types.h"
#include <winsock2.h>
#include <windows.h>
#include <ws2tcpip.h>
#include <iphlpapi.h>
#include <winioctl.h>
#include <winternl.h>
#include <fcntl.h>
#include <io.h>
#include <array>

namespace gadren::windows {
// Fixed portion of SYSTEM_PROCESS_INFORMATION through WorkingSetSize.
// The public SDK spells the creation time and parent fields as reserved.
struct ProcessEntry {
    ULONG next;
    ULONG threads;
    LARGE_INTEGER private_size;
    ULONG faults;
    ULONG peak_threads;
    ULONGLONG cycles;
    LARGE_INTEGER created;
    LARGE_INTEGER user;
    LARGE_INTEGER kernel;
    UNICODE_STRING name;
    LONG priority;
    HANDLE pid;
    HANDLE parent;
    ULONG handles;
    ULONG session;
    ULONG_PTR key;
    SIZE_T peak_virtual;
    SIZE_T virtual_size;
    ULONG page_faults;
    SIZE_T peak_working_set;
    SIZE_T working_set;
};

static_assert(offsetof(ProcessEntry, created) == 32);
static_assert(offsetof(ProcessEntry, pid) == offsetof(SYSTEM_PROCESS_INFORMATION, UniqueProcessId));
static_assert(offsetof(ProcessEntry, working_set) ==
              offsetof(SYSTEM_PROCESS_INFORMATION, WorkingSetSize));

enum class Info : ULONG { processes = 5, processors = 8 };

class Table {
    using Query = NTSTATUS(NTAPI *)(ULONG, PVOID, ULONG, PULONG);
    Query query = reinterpret_cast<Query>(
        GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "NtQuerySystemInformation"));
    static constexpr auto resize_status = static_cast<NTSTATUS>(0xc0000004u);
    static constexpr ULONG maximum = 128u << 20;
    static constexpr ULONG initial = 64u << 10;
    std::vector<std::byte> bytes;

  public:
    std::span<const std::byte> read(Info kind) {
        if (!query) {
            throw std::runtime_error("system inventory unavailable");
        }
        if (bytes.empty()) {
            bytes.resize(initial);
        }
        while (true) {
            ULONG size = 0;
            // Processor queries reject any partial record at the end of the buffer.
            auto capacity = static_cast<ULONG>(bytes.size());
            if (kind == Info::processors) {
                capacity -= capacity % sizeof(SYSTEM_PROCESSOR_PERFORMANCE_INFORMATION);
            }
            const auto status = query(static_cast<ULONG>(kind), bytes.data(), capacity, &size);
            if (status >= 0 && size <= bytes.size()) {
                return {bytes.data(), size};
            }
            if (status != resize_status || size > maximum || bytes.size() >= maximum) {
                throw std::runtime_error("cannot read system inventory");
            }
            bytes.resize(std::min(maximum, std::max(size, static_cast<ULONG>(bytes.size() * 2))));
        }
    }
};

using Handle = std::unique_ptr<void, decltype(&CloseHandle)>;

inline std::string text(std::wstring_view input) {
    if (input.empty()) {
        return {};
    }
    const auto length = static_cast<int>(input.size());
    const auto size =
        WideCharToMultiByte(CP_UTF8, 0, input.data(), length, nullptr, 0, nullptr, nullptr);
    std::string output(size, '\0');
    WideCharToMultiByte(CP_UTF8, 0, input.data(), length, output.data(), size, nullptr, nullptr);
    return output;
}

class Accounts {
    std::map<std::string, std::string> names;

  public:
    std::string lookup(HANDLE process) {
        HANDLE raw{};
        if (!OpenProcessToken(process, TOKEN_QUERY, &raw)) {
            return {};
        }
        Handle token(raw, CloseHandle);
        alignas(TOKEN_USER) std::array<std::byte, sizeof(TOKEN_USER) + SECURITY_MAX_SID_SIZE> data;
        DWORD required{};
        if (!GetTokenInformation(raw, TokenUser, data.data(), static_cast<DWORD>(data.size()),
                                 &required)) {
            return {};
        }
        const auto sid = reinterpret_cast<const TOKEN_USER *>(data.data())->User.Sid;
        const std::string key(static_cast<const char *>(sid), GetLengthSid(sid));
        if (auto it = names.find(key); it != names.end()) {
            return it->second;
        }
        wchar_t account[256], domain[256];
        DWORD n = std::size(account), d = std::size(domain);
        SID_NAME_USE use{};
        if (!LookupAccountSidW(nullptr, sid, account, &n, domain, &d, &use)) {
            return {};
        }
        auto value = d ? text(domain) + "\\" + text(account) : text(account);
        names.emplace(key, value);
        return value;
    }
};
} // namespace gadren::windows

namespace gadren {
template <class Traits> class Platform {
    using Frame = Inventory<Traits>;
    using Pid = typename Traits::Pid;
    using Birth = typename Traits::Birth;
    using Entry = windows::ProcessEntry;
    using IO = typename Traits::IO;
    using FileTicks = std::chrono::duration<long long, std::ratio<1, 10000000>>;
    windows::Accounts accounts;
    windows::Table table;

    void process(Frame &frame, const Entry &info) {
        const auto id = HandleToULong(info.pid);
        Pid pid{id};
        windows::Handle process(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, id),
                                CloseHandle);
        FILETIME created{}, stopped{}, kernel{}, user{};
        if (!process || !GetProcessTimes(process.get(), &created, &stopped, &kernel, &user)) {
            // The snapshot pairs PID and creation time even for restricted processes.
            // Keep unavailable times sample-scoped and never mix in handle data.
            const Birth birth =
                info.created.QuadPart > 0 ? Birth{info.created.QuadPart} : Traits::unknown;
            frame.add(pid, birth, Traits::unknown_name);
            return;
        }
        ULARGE_INTEGER filetime{};
        filetime.LowPart = created.dwLowDateTime;
        filetime.HighPart = created.dwHighDateTime;
        if (filetime.QuadPart != static_cast<ULONGLONG>(info.created.QuadPart)) {
            return;
        }
        auto name = info.name.Length
                        ? windows::text({info.name.Buffer, info.name.Length / sizeof(wchar_t)})
                        : Traits::unknown_name;
        auto &entry = frame.add(pid, Birth{info.created.QuadPart}, frame.keep(std::move(name)));
        entry.cpu = FileTicks{info.kernel.QuadPart + info.user.QuadPart};
        entry.row.ppid = HandleToULong(info.parent);
        entry.row.rss = info.working_set;
        entry.row.threads = info.threads;
        auto owner = accounts.lookup(process.get());
        if (!owner.empty()) {
            entry.row.username = frame.keep(std::move(owner));
        }
    }

    static void network(IO &io) {
        MIB_IF_TABLE2 *raw{};
        if (GetIfTable2(&raw) != NO_ERROR) {
            return;
        }
        std::unique_ptr<MIB_IF_TABLE2, decltype(&FreeMibTable)> table(raw, FreeMibTable);
        for (ULONG i = 0; i < raw->NumEntries; ++i) {
            const auto &nic = raw->Table[i];
            if (nic.InterfaceAndOperStatusFlags.FilterInterface) {
                continue;
            }
            io.network_bytes_received = io.network_bytes_received.value_or(0) + nic.InOctets;
            io.network_bytes_sent = io.network_bytes_sent.value_or(0) + nic.OutOctets;
            io.network_packets_received =
                io.network_packets_received.value_or(0) + nic.InUcastPkts + nic.InNUcastPkts;
            io.network_packets_sent =
                io.network_packets_sent.value_or(0) + nic.OutUcastPkts + nic.OutNUcastPkts;
        }
    }

    static void disks(IO &io) {
        std::array<wchar_t, 32768> devices;
        if (!QueryDosDeviceW(nullptr, devices.data(), static_cast<DWORD>(devices.size()))) {
            return;
        }
        for (auto device = devices.data(); *device; device += wcslen(device) + 1) {
            if (!std::wstring_view(device).starts_with(L"PhysicalDrive")) {
                continue;
            }
            const auto path = std::wstring(L"\\\\.\\") + device;
            const auto raw = CreateFileW(path.c_str(), 0, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                         nullptr, OPEN_EXISTING, 0, nullptr);
            if (raw == INVALID_HANDLE_VALUE) {
                continue;
            }
            windows::Handle drive(raw, CloseHandle);
            DISK_PERFORMANCE info{};
            DWORD returned{};
            if (DeviceIoControl(raw, IOCTL_DISK_PERFORMANCE, nullptr, 0, &info, sizeof(info),
                                &returned, nullptr)) {
                io.disk_read_bytes = io.disk_read_bytes.value_or(0) + info.BytesRead.QuadPart;
                io.disk_written_bytes =
                    io.disk_written_bytes.value_or(0) + info.BytesWritten.QuadPart;
            }
        }
    }

  public:
    static void binary_output() {
        if (_setmode(_fileno(stdout), _O_BINARY) == -1) {
            throw std::runtime_error("binary output unavailable");
        }
    }

    void read(Inventory<Traits> &frame) {
        using namespace windows;
        auto data = table.read(Info::processes);
        while (true) {
            if (data.size() < sizeof(Entry)) {
                throw std::runtime_error("truncated process entry");
            }
            const auto &info = *reinterpret_cast<const Entry *>(data.data());
            process(frame, info);
            if (!info.next) {
                break;
            }
            if (info.next < sizeof(Entry) || info.next > data.size()) {
                throw std::runtime_error("invalid process offset");
            }
            data = data.subspan(info.next);
        }
        data = table.read(Info::processors);
        using Core = SYSTEM_PROCESSOR_PERFORMANCE_INFORMATION;
        while (data.size() >= sizeof(Core)) {
            const auto &core = *reinterpret_cast<const Core *>(data.data());
            const auto total = core.KernelTime.QuadPart + core.UserTime.QuadPart;
            frame.cores.push_back({{total - core.IdleTime.QuadPart}, {total}});
            data = data.subspan(sizeof(Core));
        }
        MEMORYSTATUSEX memory{};
        memory.dwLength = sizeof(memory);
        if (!GlobalMemoryStatusEx(&memory)) {
            throw std::runtime_error("cannot read memory counters");
        }
        frame.batch.total = memory.ullTotalPhys;
        frame.batch.available = memory.ullAvailPhys;
        network(frame.io);
        disks(frame.io);
    }
};
} // namespace gadren
