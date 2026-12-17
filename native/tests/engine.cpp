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

    static void sleep_until(Clock::time_point deadline) {
        Clock::current = deadline;
    }

    struct Source {
        void read(gadren::Inventory<Simulation> &frame) {
            const auto tick = frame.batch.seq;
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
} // namespace
