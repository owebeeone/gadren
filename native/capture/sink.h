#pragma once

#include "types.h"
#include <array>
#include <cstdio>

namespace gadren {
template <class Traits> class Output {
    using Buffer = typename Traits::Buffer;
    static constexpr auto payload_tag = 1u;
    static constexpr auto frame_header_bytes = 5u;
    static constexpr auto length_bytes = 4u;

    static void write_all(std::span<const unsigned char> bytes) {
        if (std::fwrite(bytes.data(), 1, bytes.size(), stdout) != bytes.size()) {
            throw std::runtime_error("closed stream");
        }
    }

  public:
    void write(const typename Traits::Part &part) {
        Buffer payload;
        part.to_cbor(payload);
        const auto data = payload.encoded_bytes();
        // TAUT StreamPush contains a single byte-string field.
        Buffer push;
        push.map(1);
        push.uint(payload_tag);
        push.bytes({reinterpret_cast<const char *>(data.data()), data.size()});
        const auto size = push.n + 1;
        if (size > max_frame) {
            throw std::length_error("oversize frame");
        }
        std::array<unsigned char, frame_header_bytes> header{};
        for (unsigned i = 0; i < length_bytes; ++i) {
            header[i] = static_cast<unsigned char>(size >> (i * 8));
        }
        header.back() = push_type;
        write_all(header);
        write_all(std::span(push.d).first(std::min(push.n, sizeof(push.d))));
        if (!push.overflow.empty()) {
            write_all(push.overflow);
        }
        if (std::fflush(stdout) != 0) {
            throw std::runtime_error("closed stream");
        }
    }
};
} // namespace gadren
