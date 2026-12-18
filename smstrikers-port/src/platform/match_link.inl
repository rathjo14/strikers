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

// One companion request at a time. A late response belongs to its original
// clip and controller, even if the reel has moved on to another highlight.
struct ReelClip {
    int time;
    bool isSave;
    bool operator==(const ReelClip& other) const {
        return time == other.time && isSave == other.isSave;
    }
};
struct ReelFavorite {
    ReelClip clip;
    int pad;
    Uint64 confirmed;
};
struct ReelState {
    char match[80];
    ReelClip current;
    ReelFavorite pending, saved[12]; // Three retained highlights, four controllers.
    int count;
    bool linked;
    Uint64 ticket, deadline, nextCheck, noteUntil;
    const char* note;

    void message(const char* text) {
        note = text;
        noteUntil = SDL_GetTicks() + 3600;
    }

    Uint64 confirmed(int pad = -1) const {
        for (int i = count - 1; i >= 0; --i)
            if (saved[i].clip == current && (pad < 0 || saved[i].pad == pad))
                return saved[i].confirmed;
        return 0;
    }
};
ReelState reel;
bool reelVisible;
const void* reelLabel;
float labelX, labelY, labelAlpha;

void pollFavorite(Uint64 now)
{
    if (!reel.ticket || now < reel.nextCheck) return;
    reel.nextCheck = now + 100;
    if (folder())
    {
        char path[1300], result[24];
        unsigned long long ticket;
        std::snprintf(path, sizeof path, "%s/favorite-result.txt", folder());
        if (FILE* f = std::fopen(path,"rb"))
        {
            if (std::fscanf(f,"%llu %23s",&ticket,result)==2 && ticket==reel.ticket)
            {
                if (!std::strcmp(result,"saved"))
                {
                    reel.pending.confirmed = now;
                    if (reel.count < 12) reel.saved[reel.count++] = reel.pending;
                    if (!(reel.current == reel.pending.clip)) reel.message("Previous highlight saved.");
                }
                else reel.message(!std::strcmp(result,"guest") ? "Use a controller linked before kickoff."
                                  : "Save failed. Try again or save from Match Lab.");
                reel.ticket = 0;
            }
            std::fclose(f);
        }
    }
    if (reel.ticket && now >= reel.deadline)
    {
        reel.ticket = 0;
        reel.message("Save unconfirmed. Check Match Lab or try again.");
    }
}

void reelHint()
{
    const Uint64 now = SDL_GetTicks();
    pollFavorite(now);
    const bool saving = reel.ticket && reel.current == reel.pending.clip;
    const Uint64 saved = saving ? 0 : reel.confirmed();
    ImDrawList* draw = ImGui::GetForegroundDrawList();
    if (labelAlpha < .5f) return;
    ImFont* font = PortPanelBodyFont();
    const ImVec2 screen = ImGui::GetIO().DisplaySize;
    // The FE timeline slides the description in with the scoreboard. Its origin
    // is at the left of the clip number in the game's 480-unit coordinate space.
    const float unit = std::fmin(screen.x / (480.f*PortTargetAspect()), screen.y / 480.f);
    if (unit <= 0) return;
    const float scale = unit * (480.f / 540.f);
    const float center = screen.x * .5f + (labelX + 286.f)*unit;
    const float y = screen.y * .5f + (4.f - labelY)*unit;
    const ImU32 white = IM_COL32(252,254,255,255), green = IM_COL32(115,244,164,255);
    const ImU32 gold = IM_COL32(255,215,82,255), dim = IM_COL32(177,193,206,255);
    const ImU32 ink = IM_COL32(10,24,40,255), panel = IM_COL32(9,20,37,235);
    const auto point = [&](float x, float dy) { return ImVec2(center+x*scale,y+dy*scale); };
    const auto label = [&](float x, float dy, float size, ImU32 color, const char* text, bool centered) {
        const float width = centered ? font->CalcTextSizeA(size,1000.f,0,text).x : 0;
        draw->PushTextureID(font->ContainerAtlas->TexID);
        draw->AddText(font,size*scale,point(x-width*.5f,dy-size*.5f),color,text);
        draw->PopTextureID();
    };
    const auto button = [&](float x, ImU32 color, const char* key, const char* text) {
        draw->AddCircleFilled(point(x,0),10*scale,color);
        label(x,0,15,ink,key,true);
        label(x+15,0,16,color == dim ? dim : white,text,false);
    };
    button(-178,green,"A","Next");
    button(-111,IM_COL32(255,122,117,255),"B","Back");
    draw->AddRectFilled(point(97,-9),point(140,9),IM_COL32(123,207,255,255),5*scale);
    label(118,0,12,ink,"START",true);
    label(146,0,15,white,"Continue",false);
    if (saving)
    {
        const float angle = (now % 850) * (6.283185f/850);
        draw->PathArcTo(point(-23,0),8*scale,angle,angle+4.8f,24);
        draw->PathStroke(gold,0,3*scale);
        label(-7,0,15,white,"Saving...",false);
    }
    else if (saved)
    {
        const float pulse = now-saved < 450 ? std::sin((now-saved)*3.141593f/450) : 0;
        draw->AddCircleFilled(point(-19,0),(10+3*pulse)*scale,green);
        draw->AddLine(point(-24,0),point(-20,4),ink,2*scale);
        draw->AddLine(point(-20,4),point(-14,-4),ink,2*scale);
        label(-1,0,15+2*pulse,green,"Saved",false);
    }
    else button(-45,reel.linked ? gold : dim,"Y","Save to Match Lab");
    if (now < reel.noteUntil)
    {
        const float half = font->CalcTextSizeA(14,1000.f,0,reel.note).x*.5f + 12;
        draw->AddRectFilled(point(-half,28),point(half,55),panel,8*scale);
        label(0,41,14,white,reel.note,true);
    }
}

#include "match_awards.inl"

void draw()
{
    if (reelVisible) { reelHint(); reelVisible=false; }
    labelAlpha = 0;
    if (helper && SDL_WaitProcess(helper,false,nullptr)) {
        SDL_DestroyProcess(helper);
        helper = nullptr;
        ipc[0]=0;
        unavailable=true;
    }
    if (folder()) drawAwards();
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
extern "C" void PortLabHighlightLabel(const void* label)
{
    lab::reelLabel = label;
}

extern "C" void PortLabHighlightPosition(const void* label, float x, float y, float alpha)
{
    if (label != lab::reelLabel) return;
    lab::labelX = x;
    lab::labelY = y;
    lab::labelAlpha = alpha;
}

extern "C" void PortLabHighlight(const char* id, int time, bool save, int pad)
{
    using namespace lab;
    reelVisible = true;
    if (!id) id = "";
    if (std::strcmp(reel.match,id))
    {
        reel = {};
        std::snprintf(reel.match,sizeof reel.match,"%s",id);
    }
    reel.current = {time,save};
    reel.linked = folder() && *id && time >= 0;
    if (pad < 0 || pad >= 4 || reel.confirmed(pad)) return;
    if (!reel.linked) return reel.message("Link a controller to Match Lab before kickoff.");
    if (reel.ticket)
    {
        if (!(reel.current == reel.pending.clip) || pad != reel.pending.pad)
            reel.message("Another save is in progress. Try again shortly.");
        return;
    }
    const auto ticket = SDL_GetPerformanceCounter();
    char path[1300], tmp[1300];
    std::snprintf(path, sizeof path, "%s/favorite.txt", folder());
    std::snprintf(tmp, sizeof tmp, "%s/favorite.tmp", folder());
    if (FILE* file = std::fopen(tmp,"wb"))
    {
        const int written = std::fprintf(file,"%llu %s %d %d %d\n",(unsigned long long)ticket,id,pad+1,time,save?6:8);
        if (std::fclose(file)==0 && written > 0 && SDL_RenamePath(tmp,path))
        {
            reel.pending = {reel.current,pad,0};
            reel.ticket = ticket;
            reel.noteUntil = 0;
            reel.deadline = SDL_GetTicks() + 20000;
            return;
        }
    }
    reel.message("Unable to send the request to Match Lab.");
}
extern "C" bool PortLabLinked(int port)
{
    return port >= 0 && port < 4 && lab::state.players[port][0] &&
           std::strcmp(lab::state.players[port], "Guest") != 0;
}
extern "C" const char* PortLabRoster()
{
    // Read once at kickoff. A new login later cannot claim an earlier result.
    return lab::folder() && lab::readState() ? lab::state.id : "off";
}
