#include "port/releases.h"
#include <cstdio>

int main() {
    const char* data = R"([
        {"tag_name":"v0.1.0-alpha.10","draft":false,"prerelease":true,"assets":[{"name":"pc","state":"uploaded"}]},
        {"tag_name":"v0.1.0-alpha.9","draft":false,"prerelease":true,"assets":[{"name":"pc","state":"uploaded"}]},
        {"tag_name":"v0.2.0","draft":false,"prerelease":false,"assets":[{"name":"mac","state":"uploaded"}]},
        {"tag_name":"v0.3.0","draft":true,"prerelease":false,"assets":[{"name":"pc","state":"uploaded"}]},
        {"tag_name":"v0.4.0","draft":false,"prerelease":false,"assets":[{"name":"pc","state":"new"}]},
        {"tag_name":"v0.5.0","draft":false,"prerelease":true,"assets":[{"name":"pc","state":"uploaded"}]},
        {"tag_name":"v0.6.0/path","draft":false,"prerelease":false,"assets":[{"name":"pc","state":"uploaded"}]}
    ])";
    auto check=[&](const char* v, const char* platform, const char* expected) {
        auto result=releases::latest(data,strlen(data),v,platform);
        if (result==expected) return true;
        std::fprintf(stderr,"unexpected result for %s %s: %s\n",v,platform,result.c_str());
        return false;
    };
    return !(check("0.1.0-alpha.2","pc","v0.1.0-alpha.10") && check("0.1.0-alpha.10","pc","") &&
             check("0.0.1","pc","") && check("0.2.0-alpha.1","mac","v0.2.0") &&
             check("0.1.0","mac","v0.2.0") && check("0.1.0-4-gabcd","mac","") &&
             releases::latest(data,strlen(data)-1,"0.0.1","mac").empty());
}
