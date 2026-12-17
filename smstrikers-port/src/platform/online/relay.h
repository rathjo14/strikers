// Opt-in two-player UDP relay. Only the configured invitation can fall back.
// Leave discovery, STUN and all unrelated addresses on the original socket.
#pragma once
#include "pipe.h"
#include "seal.h"
#include "wire.h"
#include "monocypher.h"
#include "port/host.h"
#include <ctime>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>

namespace online
{
class RelayPipe final : public NetPipe
{
    // direction/side, pair id, sequence, original game packet, keyed tag
    static constexpr size_t Header = 17, Tag = 16;
    std::unique_ptr<NetPipe> inner;
    NetAddr server{}, direct{};
    uint8_t id[8]{}, key[32]{};
    bool host = false, attempted = false;
    uint64_t counter = 0, first = 0, heartbeat = 0, lastAck = 0, lastData = 0, expires = 0;
    ReplayWindow received;

    static uint64_t now()
    {
        using namespace std::chrono;
        return duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count();
    }

    static bool endpoint(const std::string& s, NetAddr& a)
    {
        char ip[64];
        uint16_t port;
        return AddrSplit(s.c_str(), ip, sizeof ip, &port, 0) && port &&
               AddrParseNumeric(ip, port, &a) && a.family == 4;
    }

    bool configure(const char* cfg, bool hosting)
    {
        host = hosting;
        char* end = nullptr;
        const auto deadline = std::strtoull(cfg, &end, 10);
        const uint64_t current = (uint64_t)std::time(nullptr);
        if (end == cfg || *end != ',' || deadline <= current || deadline - current > 7500)
            return false;
        expires = now() + (deadline - current) * 1000;
        cfg = end + 1;
        const std::string spec(cfg);
        const size_t split = spec.find(',');
        if (split == std::string::npos || !endpoint(spec.substr(0, split), server))
            return false;
        const char* hex = cfg + split + 1;
        if (std::strspn(hex, "0123456789abcdef") != 80)
            return false;
        for (int i = 0; i < 40; ++i)
        {
            unsigned value;
            if (std::sscanf(hex + i * 2, "%2x", &value) != 1)
                return false;
            (i < 8 ? id[i] : key[i - 8]) = (uint8_t)value;
        }
        if (host)
            return hex[80] == 0;
        return hex[80] == ',' && endpoint(hex + 81, direct);
    }

    int forward(const uint8_t* data, size_t size)
    {
        if (size > kMaxDatagram || now() >= expires)
            return -1;
        uint8_t frame[Header + kMaxDatagram + Tag];
        frame[0] = host ? 'H' : 'G';
        std::memcpy(frame + 1, id, sizeof id);
        using namespace std::chrono;
        // Keep increasing across game restarts with the same short-lived pass.
        if (!counter)
            counter = duration_cast<microseconds>(system_clock::now().time_since_epoch()).count();
        Put64(frame + 9, ++counter);
        if (size)
            std::memcpy(frame + Header, data, size);
        crypto_blake2b_keyed(frame + Header + size, Tag, key, sizeof key, frame, Header + size);
        return inner->Send(server, frame, Header + size + Tag);
    }

  public:
    static NetPipe* Wrap(NetPipe* pipe, bool hosting)
    {
        const char* cfg = std::getenv(hosting ? "STRIKERS_RELAY_HOST" : "STRIKERS_RELAY_GUEST");
        if (!pipe)
            return pipe;
        char pass[256]{};
        if (!cfg)
        {
            char dir[1024], path[1100];
            if (port_executable_dir(dir, sizeof dir) != 0)
                return pipe;
            std::snprintf(path, sizeof path, "%s/relay-%s.pass", dir, hosting ? "host" : "guest");
            FILE* f = std::fopen(path, "rb");
            if (!f)
                return pipe;
            if (std::fgets(pass, sizeof pass, f))
                pass[std::strcspn(pass, "\r\n")] = 0;
            std::fclose(f);
            cfg = pass;
        }
        std::unique_ptr<RelayPipe> relay(new RelayPipe);
        const bool configured = relay->configure(cfg, hosting);
        Wipe(pass, sizeof pass);
        if (!configured)
        {
            std::fprintf(stderr, "[online] Invalid or expired relay pass. Only direct joins are available.\n");
            return pipe;
        }
        relay->inner.reset(pipe);
        return relay.release();
    }
    ~RelayPipe() override { Wipe(key, sizeof key); }
    NetPipe* SocketPipe() override { return inner->SocketPipe(); }
    void RelayAddress(char* dst, size_t cap) const override { AddrFormat(server, dst, cap); }
    int RelayState() const override
    {
        const auto t = now();
        if (t >= expires)
            return ONLINE_RELAY_OFF;
        if (lastData && t - lastData < 8000)
            return ONLINE_RELAY_ACTIVE;
        return lastAck && t - lastAck < 8000 ? ONLINE_RELAY_READY : ONLINE_RELAY_WAITING;
    }

    int Send(const NetAddr& to, const uint8_t* data, size_t size) override
    {
        if (AddrEqual(to, server))
        {
            attempted = true;
            return forward(data, size);
        }
        if (!host && size == kHelloSize && data[0] == DG_HELLO && AddrEqual(to, direct))
        {
            const auto t = now();
            if (!first)
                first = t;
            if (t < expires && t - first >= 1600)
            {
                if (!attempted)
                    std::fprintf(stderr, "[online] Direct invite unanswered, trying relay\n");
                attempted = true;
                return forward(data, size);
            }
        }
        return inner->Send(to, data, size);
    }

    int Receive(NetAddr* from, uint8_t* data, size_t cap) override
    {
        const auto t = now();
        if (host && t < expires && (!heartbeat || t - heartbeat >= 2000))
        {
            heartbeat = t;
            forward(nullptr, 0);
        }
        uint8_t frame[Header + kMaxDatagram + Tag + 1];
        int n = inner->Receive(from, frame, sizeof frame);
        if (n <= 0)
            return n;
        size_t size = (size_t)n;
        if (!AddrEqual(*from, server))
        {
            if (size > cap)
                return 0;
            std::memcpy(data, frame, size);
            return n;
        }
        if (t >= expires || (!host && !attempted) || size < Header + Tag || size >= sizeof frame ||
            frame[0] != (host ? 'h' : 'g') || std::memcmp(id, frame + 1, sizeof id))
            return 0;
        size -= Tag;
        uint8_t tag[Tag];
        crypto_blake2b_keyed(tag, Tag, key, sizeof key, frame, size);
        const uint64_t seq = Get64(frame + 9);
        if (crypto_verify16(tag, frame + size) || !received.Fresh(seq))
            return 0;
        received.Accept(seq);
        lastAck = t;
        size -= Header;
        if (!size || size > cap)
            return 0;
        if (!lastData)
            std::fprintf(stderr, "[online] Received game traffic via relay\n");
        lastData = t;
        std::memcpy(data, frame + Header, size);
        return (int)size;
    }
};
} // namespace online
