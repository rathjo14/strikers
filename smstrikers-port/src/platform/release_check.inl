// Included only by the desktop overlay. The game never downloads or runs updates.
namespace updates {
static std::atomic<bool> available(false);
static char latest[48];
static bool visible;
static Uint64 shownAt;
static bool atMenu;

static int SDLCALL check(void*) {
#ifdef _WIN32
    const char* root = SDL_getenv("SystemRoot");
    if (!root || !*root) return 0;
    const std::string curl = std::string(root)+"\\System32\\curl.exe";
    const char* asset = "strikers-windows-x86_64.zip";
#else
    const std::string curl = "/usr/bin/curl";
#if defined(__APPLE__) && defined(__aarch64__)
    const char* asset = "strikers-macos-arm64.tar.gz";
#elif defined(__APPLE__)
    const char* asset = "strikers-macos-x86_64.tar.gz";
#elif defined(__aarch64__)
    const char* asset = "strikers-linux-arm64.tar.gz";
#else
    const char* asset = "strikers-linux-x86_64.tar.gz";
#endif
#endif
    const char* args[] = {curl.c_str(), "-q", "-fsS", "--connect-timeout", "3", "--max-time", "6",
        "--max-filesize", "2097152", "-A", "Strikers-Update-Check",
        "https://api.github.com/repos/rathjo14/strikers/releases?per_page=30", nullptr};
    SDL_Process* process = SDL_CreateProcess(args, true);
    if (!process) return 0;
    size_t size = 0;
    int status = -1;
    char* bytes = static_cast<char*>(SDL_ReadProcess(process, &size, &status));
    SDL_DestroyProcess(process);
    if (bytes && status == 0) {
        const auto tag = releases::latest(bytes, size, STRIKERS_VERSION_STR, asset);
        if (!tag.empty() && tag.size()<sizeof latest) {
            SDL_strlcpy(latest, tag.c_str(), sizeof latest);
            available.store(true);
        }
    }
    SDL_free(bytes);
    return 0;
}

static void start() {
    releases::Version version;
    const char* pref = std::getenv("STRIKERS_CHECK_UPDATES");
    if ((pref && !std::strcmp(pref,"0")) || !std::strcmp(STRIKERS_VERSION_STR,"0.0.0") ||
        !releases::parse(STRIKERS_VERSION_STR,version)) return;
    if (auto* thread = SDL_CreateThread(check,"check-release",nullptr)) SDL_DetachThread(thread);
}

static void draw() {
    visible = atMenu && available.load();
    atMenu = false;
    if (!visible) return;
    if (!shownAt) shownAt = SDL_GetTicks();
    if (SDL_GetTicks()-shownAt > 30000) { available.store(false); visible=false; return; }
    const ImVec2 screen = ImGui::GetIO().DisplaySize;
    ImGui::SetNextWindowPos(ImVec2(screen.x*.5f, screen.y-14), ImGuiCond_Always, ImVec2(.5f,1));
    ImGui::SetNextWindowBgAlpha(.96f);
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(14,10));
    ImGui::Begin("##ReleaseNotice",nullptr,ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoInputs |
        ImGuiWindowFlags_NoSavedSettings | ImGuiWindowFlags_AlwaysAutoResize);
    ImGui::TextColored(ImVec4(.76f,.96f,.42f,1),"Update available   %s",latest);
    ImGui::Text("Installed v%s    U  View release", STRIKERS_VERSION_STR);
    ImGui::End();
    ImGui::PopStyleVar();
}

static void open() {
    if (!visible) return;
    char url[160];
    std::snprintf(url, sizeof url, "https://github.com/rathjo14/strikers/releases/tag/%s", latest);
    if (SDL_OpenURL(url)) { available.store(false); visible=false; }
}
} // namespace updates
