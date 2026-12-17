// Keep this in the Mac-only ObjC target, outside the cross-platform C source glob.
// Some static dependencies import the macOS 12 name even for a Big Sur build.
// Apple defines both kIOMasterPortDefault and kIOMainPortDefault as MACH_PORT_NULL.
// Resolve the constant inside the executable without exporting it to other images.
#include <Availability.h>
#include <mach/port.h>

#if __MAC_OS_X_VERSION_MIN_REQUIRED < 120000
__attribute__((visibility("hidden"))) const mach_port_t kIOMainPortDefault = MACH_PORT_NULL;
#endif
