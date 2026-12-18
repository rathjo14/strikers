#pragma once

// Optional desktop companion. The game never sees the controller's upload key.
#if defined(PORT_USE_AURORA) && !defined(__SWITCH__)
extern "C" void PortLabMenuFrame();
#else
static inline void PortLabMenuFrame() {}
#endif
#if (defined(_WIN32) || defined(__APPLE__) || (defined(__linux__) && !defined(__SWITCH__))) && defined(PORT_USE_AURORA)
extern "C" bool PortLabOnline();
extern "C" const char* PortLabFolder();
extern "C" const char* PortLabRoster();
extern "C" bool PortLabLinked(int port);
extern "C" void PortLabHighlight(const char* id, int time, bool save, int pad);
extern "C" void PortLabHighlightLabel(const void* label);
extern "C" void PortLabHighlightPosition(const void* label, float x, float y, float alpha);
#else
static inline bool PortLabOnline() { return false; }
static inline const char* PortLabFolder() { return nullptr; }
static inline const char* PortLabRoster() { return "off"; }
static inline bool PortLabLinked(int) { return false; }
static inline void PortLabHighlight(const char*, int, bool, int) {}
static inline void PortLabHighlightLabel(const void*) {}
static inline void PortLabHighlightPosition(const void*, float, float, float) {}
#endif
