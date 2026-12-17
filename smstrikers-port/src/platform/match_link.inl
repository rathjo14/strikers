// Desktop, included by overlay.cpp. Disk IPC keeps HTTP and Python off the frame loop.
namespace aurora { extern AuroraConfig g_config; }
namespace lab
{
static char ipc[1200];
static SDL_Process* helper;
static bool unavailable;
const char* folder() {
    if (ipc[0]) return ipc;
    const char* dir = std::getenv("STRIKERS_LAB_DIR");
    return dir && *dir ? dir : nullptr;
}

void start() {
    const char* enabled = std::getenv("STRIKERS_MATCH_LAB");
    const char* history = std::getenv("STRIKERS_MATCH_HISTORY");
    if (folder() || (enabled && !std::strcmp(enabled,"0")) || (history && !std::strcmp(history,"0"))) return;
    const char* base = SDL_GetBasePath();
    if (!base) return;
#if defined(__APPLE__) || defined(__linux__)
    const char* temp = std::getenv("TMPDIR");
    if (!temp || !*temp) temp = "/tmp";
    const std::string exe = std::string(base) + "MatchLab/MatchLab";
    const int processId = getpid();
#else
    const char* temp = std::getenv("TEMP");
    if (!base || !temp || !*temp) return;
    std::string exe = std::string(base) + "MatchLab\\MatchLab.exe";
    const int processId = _getpid();
#endif
    if (!SDL_GetPathInfo(exe.c_str(), nullptr)) return;
    char pid[24];
    std::snprintf(pid,sizeof pid,"%d",processId);
    const int n=std::snprintf(ipc,sizeof ipc,"%s/strikers-lab-%s-%llu",temp,pid,
                               (unsigned long long)SDL_GetPerformanceCounter());
    if (n<0 || n>=(int)sizeof ipc) { ipc[0]=0; return; }
    const char* user = aurora::g_config.userPath;
    if (!user || !*user) { ipc[0]=0; return; }
    const char* args[] = {exe.c_str(),"--attach",pid,ipc,"--user-dir",user,nullptr};
    helper = SDL_CreateProcess(args,false);
    if (!helper) { ipc[0]=0; unavailable=true; }
}
bool active, menu, confirm;
bool open = std::getenv("STRIKERS_LAB_SHOW") != nullptr;
int selected = 0;
struct State {
    char id[40], note[128], players[4][32];
    int pending, width;
    char qr[100*100+1];
};
State state = {};
Uint64 seen = 0;

bool readState()
{
    char path[1300];
    std::snprintf(path, sizeof path, "%s/state.txt", folder());
    FILE* f = std::fopen(path, "rb");
    if (!f) return false;
    State s = {};
    bool ok = std::fscanf(f, "%39s\n%127[^\n]\n", s.id, s.note) == 2;
    for (int i = 0; i < 4; i++)
        ok = ok && std::fscanf(f, "%31[^\n]\n", s.players[i]) == 1;
    ok = ok && std::fscanf(f, "%d %d", &s.pending, &s.width) == 2 && s.width >= 0 && s.width < 100;
    if (ok && s.width)
        ok = std::fscanf(f, "%10000s", s.qr) == 1 && std::strlen(s.qr) == (size_t)(s.width*s.width);
    std::fclose(f);
    if (ok) state = s;
    return ok;
}

void key(int code)
{
    if (!active || !folder() || !state.id[0]) return;
    if (code == SDL_SCANCODE_F8) { open = !open; confirm = false; return; }
    if (!open) return;
    if (code == SDL_SCANCODE_F7) { selected = (selected+1)%4; confirm = false; return; }
    if (code != SDL_SCANCODE_F9 && code != SDL_SCANCODE_F10) return;
    const bool linked = std::strcmp(state.players[selected], "Guest") != 0;
    const char* action = "browser";
    if (linked) {
        if (code != SDL_SCANCODE_F9) return;
        if (!confirm) { confirm = true; return; }
        action = "forget";
    } else if (code == SDL_SCANCODE_F9) {
        action = state.pending == selected + 1 ? "cancel" : "pair";
    }
    confirm = false;
    char path[1300];
    std::snprintf(path, sizeof path, "%s/command.txt", folder());
    if (FILE* f = std::fopen(path, "wb")) {
        std::fprintf(f, "%d %s\n", selected+1, action);
        std::fclose(f);
    }
}

void draw()
{
    if (helper && SDL_WaitProcess(helper,false,nullptr)) {
        SDL_DestroyProcess(helper);
        helper = nullptr;
        ipc[0]=0;
        unavailable=true;
    }
    if (PortOnlinePanelOpen()) { open = confirm = menu = active = false; return; }
    if (menu && unavailable) {
        ImGui::SetNextWindowPos(ImVec2(ImGui::GetIO().DisplaySize.x-16,12),ImGuiCond_Always,ImVec2(1,0));
        ImGui::Begin("##LabOffline",nullptr,ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoInputs |
            ImGuiWindowFlags_NoSavedSettings | ImGuiWindowFlags_AlwaysAutoResize);
        ImGui::TextUnformatted("Match Lab unavailable. Playing locally.");
        ImGui::End();
    }
    const bool wasActive = active;
    active = menu && folder();
    menu = false;
    if (!active) {
        if (wasActive) open = confirm = false;
        return;
    }
    const Uint64 now = SDL_GetTicks();
    if (!wasActive || now - seen >= 250) {
        if (readState()) seen = now;
    }
    if (!state.id[0]) return;
    if (!wasActive && std::getenv("STRIKERS_LAB_SHOW"))
        std::fprintf(stderr, "[lab] Drawing panel on %s, QR width %d\n", s_scene, state.width);
    const ImVec2 screen = ImGui::GetIO().DisplaySize;
    const float scale = screen.y < 600 ? 1.0f : 1.25f;
    ImGui::SetNextWindowPos(open ? ImVec2(screen.x*.5f, screen.y*.5f) : ImVec2(screen.x-16, 12),
                            ImGuiCond_Always, open ? ImVec2(.5f,.5f) : ImVec2(1,0));
    ImGui::SetNextWindowBgAlpha(.97f);
    ImGui::PushStyleColor(ImGuiCol_WindowBg, IM_COL32(12,35,30,255));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, ImVec2(16,12));
    ImGui::PushStyleVar(ImGuiStyleVar_WindowRounding, 10.f);
    ImGui::Begin("##MatchLab", nullptr, ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoInputs |
                 ImGuiWindowFlags_NoSavedSettings | ImGuiWindowFlags_AlwaysAutoResize);
    ImGui::SetWindowFontScale(scale);
    const ImVec4 lime(.76f,.96f,.42f,1);
    ImGui::TextColored(lime, "%s", open ? "MATCH LAB     F8  Close" : "F8  Match Lab  /  Sign in");
    if (open) {
        ImGui::Separator();
        ImGui::BeginGroup();
        ImGui::TextUnformatted("F7  Change controller");
        ImGui::Spacing();
        for (int i=0;i<4;i++)
            ImGui::TextColored(i==selected ? lime : ImVec4(.8f,.85f,.83f,1), "%s P%d   %-16s",
                               i==selected ? ">" : " ", i+1, state.players[i]);
        ImGui::Spacing();
        if (std::strcmp(state.players[selected], "Guest") != 0) {
            ImGui::TextUnformatted(confirm ? "F9  Confirm sign out" : "F9  Sign out");
        } else {
            ImGui::TextUnformatted(state.pending == selected+1 ? "F9  Cancel request" : "F9  Show phone QR");
            ImGui::TextUnformatted("F10 Sign in on this PC");
        }
        ImGui::EndGroup();
        if (state.width && state.pending == selected+1) {
            ImGui::SameLine(0,20);
            const int unit = (int)SDL_clamp((screen.y-150)/state.width, 2, 5);
            const ImVec2 pos = ImGui::GetCursorScreenPos();
            const float edge = (float)(state.width*unit);
            ImDrawList* dl = ImGui::GetWindowDrawList();
            dl->AddRectFilled(pos, ImVec2(pos.x+edge,pos.y+edge), IM_COL32_WHITE);
            for (int i=0; i<state.width*state.width; ++i) {
                if (state.qr[i]!='1') continue;
                const float x=pos.x+(i%state.width)*unit, y=pos.y+(i/state.width)*unit;
                dl->AddRectFilled(ImVec2(x,y), ImVec2(x+unit,y+unit), IM_COL32_BLACK);
            }
            ImGui::Dummy(ImVec2(edge,edge));
        }
        ImGui::Separator();
        ImGui::TextUnformatted(state.note);
    } else {
        for (int i=0;i<4;i++)
            if (*state.players[i] && std::strcmp(state.players[i],"Guest") != 0)
                ImGui::Text("P%d  %s", i+1, state.players[i]);
    }
    ImGui::End();
    ImGui::PopStyleVar(2);
    ImGui::PopStyleColor();
}
} // namespace lab

extern "C" bool PortLabOnline()
{
    const char* roster = PortLabRoster();
    if (!std::strcmp(roster,"off")) return false;
    char path[1300], id[40];
    std::snprintf(path,sizeof path,"%s/directory.txt",lab::folder());
    FILE* f=std::fopen(path,"rb");
    if (!f) return false;
    long long issued;
    const auto now=std::time(nullptr);
    const bool ok=std::fscanf(f,"%39s %lld",id,&issued)==2 && !std::strcmp(id,roster)
                  && issued<=now && now-issued<30;
    std::fclose(f);
    return ok;
}

extern "C" const char* PortLabFolder() { return lab::folder(); }
extern "C" const char* PortLabRoster()
{
    // Read once at kickoff. A new login later cannot claim an earlier result.
    return lab::folder() && lab::readState() ? lab::state.id : "off";
}
