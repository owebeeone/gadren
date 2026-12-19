#include "engine.h"
#include <bit>
#include <gtest/gtest.h>

namespace {
using namespace std::chrono_literals;

struct Simulation : gadren::WireTraits {
    struct Clock {
        using time_point = std::chrono::steady_clock::time_point;
        static inline time_point current{1s};

        static time_point now() {
            return current;
        }
    };

    using Wall = Clock;

    static void wait_until(std::condition_variable &, std::unique_lock<std::mutex> &,
                           Clock::time_point deadline, const bool &) {
        Clock::current = std::max(Clock::current, deadline);
    }

    struct Progress {
        std::mutex lock;
        std::condition_variable changed;
        Sequence reads{};
        Capacity limit;
    };

    struct Source {
        Progress *progress = nullptr;

        void read(gadren::Inventory<Simulation> &frame) {
            const auto tick = frame.batch.seq;
            if (progress) {
                std::lock_guard guard(progress->lock);
                if (tick == progress->limit.value + 3) {
                    throw std::runtime_error("source failed");
                }
                ++progress->reads.value;
                progress->changed.notify_one();
            }
            frame.batch.total = 1024;
            frame.cores.push_back({{tick}, {tick * 2}});
            constexpr auto reuse = 2;
            const Birth birth = tick < reuse ? Birth{10} : Birth{20};
            auto &entry = frame.add(Pid{7}, birth, "fixture");
            entry.cpu = tick * 1500ms;
            if (tick == initial.value) {
                entry.row.threads = 3;
            }
        }
    };
};

struct Done {};

struct Receiver {
    void write(const Simulation::Part &message) {
        const auto result = Simulation::Batch::try_decode(message.data);
        if (!result) {
            throw std::runtime_error("bad frame");
        }
        const auto &batch = result.value;
        EXPECT_EQ(message.seq, batch.seq);
        switch (batch.seq) {
        case 0: {
            EXPECT_EQ(batch.adds.at(0).threads, 3);
            break;
        }
        case 1: {
            EXPECT_EQ(batch.cpu, 50.0);
            const auto &patch = batch.changes.at(0);
            EXPECT_EQ(patch.cpu, 150.0);
            EXPECT_FALSE(patch.threads.has_value());
            EXPECT_EQ(std::popcount(static_cast<unsigned long long>(patch.mask)), 2);
            break;
        }
        case 2: {
            EXPECT_EQ(batch.exits.at(0).birth, 10);
            EXPECT_EQ(batch.adds.at(0).birth, 20);
            EXPECT_FALSE(batch.adds.at(0).cpu.has_value());
            throw Done{};
        }
        default: {
            throw std::runtime_error("missing batch");
        }
        }
    }
};

TEST(NativeCapture, ReuseAndCounterLoss) {
    gadren::Engine<Simulation> engine("fixture");
    Receiver receiver;
    EXPECT_THROW(engine.stream(1s, receiver), Done);
}

struct BlockedWriter {
    Simulation::Progress &progress;
    Simulation::Sequence received{};
    bool fail = false;

    void write(const Simulation::Part &part) {
        const auto result = Simulation::Batch::try_decode(part.data);
        ASSERT_TRUE(result);
        const auto &batch = result.value;
        EXPECT_EQ(batch.seq, received.value);
        EXPECT_EQ(batch.base, batch.seq - 1);
        EXPECT_EQ(batch.clock,
                  std::chrono::duration_cast<Simulation::Duration>((batch.seq + 1) * 1s).count());
        if (received == Simulation::initial) {
            std::unique_lock lock(progress.lock);
            const auto full = progress.limit.value + 1;
            EXPECT_TRUE(
                progress.changed.wait_for(lock, 2s, [&] { return progress.reads.value >= full; }));
            EXPECT_FALSE(
                progress.changed.wait_for(lock, 50ms, [&] { return progress.reads.value > full; }));
            if (fail) {
                throw Done{};
            }
        }
        ++received.value;
    }
};

TEST(NativeCapture, FullQueueResumeAndFailure) {
    for (const Simulation::Capacity capacity : {Simulation::Capacity{1}, Simulation::Capacity{4}}) {
        for (const bool fail : {true, false}) {
            Simulation::Clock::current = Simulation::Clock::time_point{1s};
            Simulation::Progress progress;
            progress.limit = capacity;
            gadren::Engine<Simulation> engine("fixture", Simulation::Source{&progress});
            BlockedWriter sink{progress, {}, fail};
            if (fail) {
                EXPECT_THROW(engine.stream(1s, sink, capacity), Done);
            } else {
                EXPECT_THROW(engine.stream(1s, sink, capacity), std::runtime_error);
                EXPECT_EQ(sink.received.value, capacity.value + 3);
            }
        }
    }
}
} // namespace
