// Advisory only. Never change firewall policy or block a game/network thread on COM.
#if defined(_WIN32)
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <netfw.h>
#include <wrl/client.h>
#include <chrono>
#include <atomic>
#include <cwchar>

namespace
{
using Microsoft::WRL::ComPtr;

bool covers(const wchar_t* list, unsigned port)
{
    if (!list || !*list || !wcscmp(list, L"*"))
        return true;
    while (*list)
    {
        wchar_t* end;
        unsigned long low = wcstoul(list, &end, 10);
        if (end == list)
            return false;
        unsigned long high = low;
        if (*end == L'-')
            high = wcstoul(end + 1, &end, 10);
        if (low <= port && port <= high)
            return true;
        if (*end != L',')
            break;
        list = end + 1;
    }
    return false;
}

bool hasBlock(const wchar_t* exe, unsigned port)
{
    ComPtr<INetFwPolicy2> policy;
    ComPtr<INetFwRules> rules;
    ComPtr<IUnknown> items;
    ComPtr<IEnumVARIANT> iter;
    long active = 0;
    if (FAILED(CoCreateInstance(__uuidof(NetFwPolicy2), nullptr, CLSCTX_INPROC_SERVER,
                                IID_PPV_ARGS(policy.GetAddressOf()))) ||
        FAILED(policy->get_CurrentProfileTypes(&active)) || FAILED(policy->get_Rules(&rules)) ||
        FAILED(rules->get__NewEnum(&items)) || FAILED(items.As(&iter)))
        return false;

    VARIANT item;
    VariantInit(&item);
    while (iter->Next(1, &item, nullptr) == S_OK)
    {
        ComPtr<INetFwRule> rule;
        if (item.vt == VT_DISPATCH && item.pdispVal)
            item.pdispVal->QueryInterface(IID_PPV_ARGS(rule.GetAddressOf()));
        VariantClear(&item);
        VARIANT_BOOL enabled;
        NET_FW_ACTION action;
        NET_FW_RULE_DIRECTION direction;
        long profiles, protocol;
        if (!rule || FAILED(rule->get_Enabled(&enabled)) || !enabled ||
            FAILED(rule->get_Action(&action)) || action != NET_FW_ACTION_BLOCK ||
            FAILED(rule->get_Direction(&direction)) || direction != NET_FW_RULE_DIR_IN ||
            FAILED(rule->get_Profiles(&profiles)) || !(profiles & active) ||
            FAILED(rule->get_Protocol(&protocol)) ||
            (protocol != NET_FW_IP_PROTOCOL_UDP && protocol != NET_FW_IP_PROTOCOL_ANY))
            continue;
        BSTR path = nullptr;
        bool match = SUCCEEDED(rule->get_ApplicationName(&path)) && path && !_wcsicmp(path, exe);
        SysFreeString(path);
        if (!match)
            continue;
        BSTR ports = nullptr;
        match = protocol == NET_FW_IP_PROTOCOL_ANY ||
                (SUCCEEDED(rule->get_LocalPorts(&ports)) && covers(ports, port));
        SysFreeString(ports);
        if (match)
            return true;
    }
    return false;
}
// One outstanding query. The UI owns the port until the worker posts a result.
struct Query {
    unsigned port = 0;
    std::atomic<int> result{0}; // -1 pending, 0 clear or unknown, 1 possible block
};

void CALLBACK checkRules(PTP_CALLBACK_INSTANCE, void* context)
{
    auto& query = *static_cast<Query*>(context);
    wchar_t path[32768];
    DWORD n = GetModuleFileNameW(nullptr, path, 32768);
    bool blocked = false;
    if (n && n < 32768 && SUCCEEDED(CoInitializeEx(nullptr, COINIT_MULTITHREADED)))
    {
        blocked = hasBlock(path, query.port);
        CoUninitialize();
    }
    query.result.store(blocked ? 1 : 0);
}
} // namespace

// Called only on the UI thread. A matching rule can have further address/interface
// restrictions, so present it as a possible cause rather than proof of a dropped packet.
bool PortHostingBlock(unsigned port)
{
    using Clock = std::chrono::steady_clock;
    static Clock::time_point next;
    static Query query;
    static bool blocked = false;
    const int result = query.result.load();
    if (result >= 0)
    {
        blocked = query.port == port && result == 1;
        if (query.port != port || Clock::now() >= next)
        {
            query.port = port;
            next = Clock::now() + std::chrono::seconds(15);
            query.result.store(-1);
            if (!TrySubmitThreadpoolCallback(checkRules, &query, nullptr))
                query.result.store(0);
        }
    }
    return query.port == port && blocked;
}
#endif
