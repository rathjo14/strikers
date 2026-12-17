#pragma once

// Optional desktop companion. The game never sees the controller's upload key.
#if defined(PORT_USE_AURORA) && !defined(__SWITCH__)
extern "C" void PortLabMenuFrame();
#else
static inline void PortLabMenuFrame() {}
#endif
#if (defined(_WIN32) || defined(__APPLE__)) && defined(PORT_USE_AURORA)
extern "C" const char* PortLabFolder();
extern "C" const char* PortLabRoster();
#else
static inline const char* PortLabFolder() { return nullptr; }
static inline const char* PortLabRoster() { return "off"; }
#endif
