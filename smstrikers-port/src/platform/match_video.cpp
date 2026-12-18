// The companion creates a private, bounded eight-frame mailbox only when
// encoding is available. The GPU callback never waits for the encoder.
#if defined(PORT_USE_AURORA) && !defined(__SWITCH__)
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstring>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#endif
extern "C" void aurora_match_frame(const char*, unsigned,
    void (*)(const char*,unsigned,const uint8_t*,unsigned,unsigned,unsigned,bool));
namespace {
constexpr unsigned Width = 1280, Height = 720, Stride = 64 + Width*Height*3, Bytes = 8*Stride;
uint8_t* mailbox;

// Held until process exit so late GPU completions cannot write through an unmapped pointer.
uint8_t* openMailbox(const char* folder) {
    char path[1400];
    std::snprintf(path,sizeof path,"%s/film.bin",folder);
#ifdef _WIN32
    HANDLE file = CreateFileA(path,GENERIC_READ|GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE|FILE_SHARE_DELETE,
                              nullptr,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,nullptr);
    if (file == INVALID_HANDLE_VALUE) return nullptr;
    LARGE_INTEGER length;
    HANDLE section = GetFileSizeEx(file,&length) && length.QuadPart == Bytes ?
        CreateFileMappingA(file,nullptr,PAGE_READWRITE,0,Bytes,nullptr) : nullptr;
    CloseHandle(file);
    if (!section) return nullptr;
    auto* data = static_cast<uint8_t*>(MapViewOfFile(section,FILE_MAP_WRITE,0,0,Bytes));
    CloseHandle(section);
    return data;
#else
    int fd = open(path,O_RDWR|O_NOFOLLOW);
    if (fd < 0) return nullptr;
    struct stat st;
    void* data = fstat(fd,&st)==0 && st.st_size==Bytes && S_ISREG(st.st_mode)
        ? mmap(nullptr,Bytes,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0) : MAP_FAILED;
    close(fd);
    return data == MAP_FAILED ? nullptr : static_cast<uint8_t*>(data);
#endif
}

void publish(const char* id, unsigned time, const uint8_t* pixels, unsigned w, unsigned h,
             unsigned pitch, bool bgra) {
    static unsigned cursor = 0;
    uint8_t* slot = mailbox + (cursor%8)*Stride;
    volatile uint8_t& ready = *slot;
    if (ready) return;
    std::snprintf(reinterpret_cast<char*>(slot+1),63,"%s %u",id,time);
    uint8_t* out = slot+64;
    for (unsigned y=0; y<Height; ++y) {
        const uint8_t* row = pixels + (y*h/Height)*pitch;
        for (unsigned x=0; x<Width; ++x) {
            const uint8_t* pixel = row + 4*(x*w/Width);
            *out++ = pixel[bgra ? 2 : 0];
            *out++ = pixel[1];
            *out++ = pixel[bgra ? 0 : 2];
        }
    }
    ++cursor;
    std::atomic_thread_fence(std::memory_order_release);
    ready = 1;
}
}

void PortFilmFrame(const char* folder, const char* id, unsigned time) {
    if (!mailbox) mailbox = openMailbox(folder);
    if (mailbox) aurora_match_frame(id,time,publish);
}
#endif
