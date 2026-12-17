#pragma once
#include <cstring>
#include <string>
#include <array>
#include <nlohmann/json.hpp>

namespace releases {
using Version = std::array<int, 4>; // Stable sorts above all alphas of the same version.
static const int stable = 1000000;

inline bool parse(const char* s, Version& v) {
    if (*s == 'v') ++s;
    for (int i=0; i<4; ++i) {
        if (i==3) {
            if (!*s) { v[i]=stable; return true; }
            if (std::strncmp(s,"-alpha.",7)) return false;
            s+=7;
        } else if (i && *s++!='.') return false;
        if (*s<'0' || *s>'9') return false;
        v[i]=0;
        while (*s>='0' && *s<='9') {
            v[i]=10*v[i]+(*s++-'0');
            if (v[i]>=stable) return false;
        }
    }
    return !*s;
}

inline std::string latest(const char* json, size_t length, const char* installed, const char* asset) {
    Version current;
    if (!parse(installed,current) || !length || length>2097152) return {};
    const auto feed = nlohmann::json::parse(json, json+length, nullptr, false);
    if (!feed.is_array()) return {};
    Version best = current;
    std::string tag;
    for (const auto& release: feed) {
        if (!release.is_object() || !release.contains("draft") || release["draft"]!=false ||
            !release.contains("prerelease") || !release["prerelease"].is_boolean() ||
            !release.contains("tag_name") || !release["tag_name"].is_string() ||
            !release.contains("assets") || !release["assets"].is_array()) continue;
        const auto& candidate=release["tag_name"].get_ref<const std::string&>();
        Version v;
        if (candidate.empty() || candidate[0]!='v' || candidate.size()!=std::strlen(candidate.c_str()) ||
            !parse(candidate.c_str(),v) || v<=best || (current[3]==stable && v[3]!=stable) ||
            (v[3]==stable && release["prerelease"]!=false)) continue;
        for (const auto& file: release["assets"]) {
            if (file.contains("name") && file["name"]==asset &&
                file.contains("state") && file["state"]=="uploaded") {
                tag=candidate;
                best=v;
                break;
            }
        }
    }
    return tag;
}
}
