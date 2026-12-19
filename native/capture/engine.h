#pragma once

#include "types.h"
#include <algorithm>
#include <concepts>
#include <condition_variable>
#include <exception>
#include <mutex>
#include <thread>

namespace gadren {
template <class Source, class Traits>
concept CaptureSource = requires(Source &source, Inventory<Traits> &frame) {
    { source.read(frame) } -> std::same_as<void>;
};

template <class Traits> class Engine {
    using Source = typename Traits::Source;
    using Snapshot = Inventory<Traits>;
    using Clock = typename Traits::Clock;
    using Wall = typename Traits::Wall;
    using Duration = typename Traits::Duration;
    using Batch = typename Traits::Batch;
    using Row = typename Traits::Row;
    using Patch = typename Traits::Patch;
    using Buffer = typename Traits::Buffer;
    using Sequence = typename Traits::Sequence;
    static_assert(CaptureSource<Source, Traits>);

    Source source;
    std::string epoch;
    Sequence sequence = Traits::initial;
    std::unique_ptr<Snapshot> previous;

    static Patch delta(const Row &before, const Row &after) {
        Patch patch{};
        patch.pid = after.pid;
        patch.birth = after.birth;
// Generated from the same field order used by the Python reducer.
#include "changes.inc"
        return patch;
    }

    void processes(Snapshot &frame) const {
        auto &batch = frame.batch;
        for (auto &[pid, entry] : frame.processes) {
            auto &after = entry.row;
            if (!previous || after.birth == Traits::unknown.value ||
                !previous->processes.contains(pid)) {
                batch.adds.push_back(after);
                continue;
            }
            const auto &old = previous->processes.at(pid);
            if (old.row.birth != after.birth) {
                batch.adds.push_back(after);
                continue;
            }
            const Duration elapsed{batch.clock - previous->batch.clock};
            if (old.cpu && entry.cpu && *entry.cpu >= *old.cpu && elapsed > Duration::zero()) {
                const double ratio = static_cast<double>((*entry.cpu - *old.cpu).count()) /
                                     static_cast<double>(elapsed.count());
                after.cpu = std::round(ratio * 1000.0) / 10.0;
            }
            auto patch = delta(old.row, after);
            if (patch.mask != 0) {
                batch.changes.push_back(patch);
            }
        }
        if (previous) {
            for (const auto &[pid, entry] : previous->processes) {
                const auto &before = entry.row;
                const auto it = frame.processes.find(pid);
                if (before.birth != Traits::unknown.value &&
                    (it == frame.processes.end() ||
                     (it->second.row.birth != Traits::unknown.value &&
                      it->second.row.birth != before.birth))) {
                    batch.exits.push_back({before.pid, before.birth});
                }
            }
        }
    }

    void utilization(Snapshot &frame) const {
        auto &batch = frame.batch;
        auto &cores = batch.cpu_per_core.emplace();
        double busy = 0;
        double total = 0;
        for (const auto &now : frame.cores) {
            double percent = 0;
            if (previous && previous->cores.size() == frame.cores.size()) {
                const auto &old = previous->cores[cores.size()];
                if (now.total > old.total && now.busy >= old.busy) {
                    const double elapsed = now.total.value - old.total.value;
                    const double active =
                        std::min<double>(elapsed, now.busy.value - old.busy.value);
                    busy += active;
                    total += elapsed;
                    percent = std::round(1000.0 * active / elapsed) / 10.0;
                }
            }
            cores.push_back(percent);
        }
        batch.cpu = total > 0 ? std::round(1000.0 * busy / total) / 10.0 : 0.0;
    }

  public:
    explicit Engine(std::string session, Source adapter = Source{})
        : source(std::move(adapter)), epoch(std::move(session)) {}

    Buffer sample() {
        auto frame = std::make_unique<Snapshot>();
        auto &batch = frame->batch;
        batch.epoch = epoch;
        batch.seq = sequence.value;
        batch.base = previous ? previous->batch.seq : Traits::baseline.value;
        batch.clock = std::chrono::duration_cast<Duration>(Clock::now().time_since_epoch()).count();
        batch.wall = std::chrono::duration_cast<Duration>(Wall::now().time_since_epoch()).count();
        source.read(*frame);
        if (frame->processes.empty() || frame->cores.empty() || batch.total <= 0 ||
            batch.available < 0 || batch.available > batch.total) {
            throw std::runtime_error("incomplete inventory");
        }
        utilization(*frame);
        processes(*frame);
        batch.system_io = frame->io;
        batch.namespaces = std::move(frame->networks);
        Buffer result;
        batch.to_cbor(result);
        if (result.n > max_batch) {
            throw std::length_error("oversize batch");
        }
        previous = std::move(frame);
        ++sequence.value;
        return result;
    }

    template <class Sink>
    void stream(typename Traits::Interval period, Sink &sink,
                typename Traits::Capacity capacity = Traits::default_capacity) {
        if (period < Traits::minimum || period > Traits::maximum) {
            throw std::invalid_argument("invalid interval");
        }
        if (capacity.value <= 0 || capacity > Traits::max_capacity) {
            throw std::invalid_argument("invalid sample buffer");
        }

        struct Frame {
            Sequence seq;
            std::vector<unsigned char> bytes;
        };

        std::deque<Frame> pending;
        std::mutex mutex;
        std::condition_variable changed;
        bool closed = false;
        std::exception_ptr failure;
        std::thread producer([&] {
            try {
                std::unique_lock lock(mutex);
                auto deadline = Clock::now();
                while (true) {
                    changed.wait(lock, [&] {
                        return closed || pending.size() < static_cast<std::size_t>(capacity.value);
                    });
                    if (!closed) {
                        Traits::wait_until(changed, lock, deadline, closed);
                    }
                    if (closed) {
                        return;
                    }
                    lock.unlock();
                    deadline = Clock::now() + period;
                    const auto seq = sequence;
                    auto bytes = sample().encoded_bytes();
                    lock.lock();
                    pending.push_back({seq, std::move(bytes)});
                    changed.notify_one();
                }
            } catch (...) {
                std::lock_guard lock(mutex);
                failure = std::current_exception();
                changed.notify_one();
            }
        });
        try {
            while (true) {
                std::unique_lock lock(mutex);
                changed.wait(lock, [&] { return failure || !pending.empty(); });
                if (pending.empty()) {
                    std::rethrow_exception(failure);
                }
                auto frame = std::move(pending.front());
                pending.pop_front();
                lock.unlock();
                changed.notify_one();
                const auto &bytes = frame.bytes;
                const std::string_view payload(reinterpret_cast<const char *>(bytes.data()),
                                               bytes.size());
                const auto parts =
                    static_cast<long long>((bytes.size() + chunk_size - 1) / chunk_size);
                if (parts > max_parts) {
                    throw std::length_error("too many parts");
                }
                for (long long part = 0; part < parts; ++part) {
                    typename Traits::Part message{epoch, frame.seq.value, part, parts,
                                                  payload.substr(part * chunk_size, chunk_size)};
                    sink.write(message);
                }
            }
        } catch (...) {
            {
                std::lock_guard lock(mutex);
                closed = true;
            }
            changed.notify_one();
            producer.join();
            throw;
        }
    }
};
} // namespace gadren
