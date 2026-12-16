#pragma once

// Optional desktop companion. The game never sees the controller's upload key.
#if defined(_WIN32) && defined(PORT_USE_AURORA)
extern "C" void PortLabMenuFrame();
extern "C" const char* PortLabRoster();
#else
static inline void PortLabMenuFrame() {}
static inline const char* PortLabRoster() { return "off"; }
#endif
