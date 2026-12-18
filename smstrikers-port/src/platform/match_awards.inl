// Included inside lab in match_link.inl. The presentation reads settled events.
// Its display timers never enter the simulation or the match recording.
struct Award {
    unsigned pads;
    char key[25], title[73];
};

static void badgeIcon(ImDrawList* draw, const char* key, ImVec2 center, float unit, ImU32 color) {
    static const struct { const char* key; unsigned char strokes[160]; } icons[] = {
#include "badge_icons.inl"
    };
    const auto* icon = &icons[0];
    for (const auto& entry : icons)
        if (!std::strcmp(entry.key,key)) { icon = &entry; break; }
    const unsigned char* p = icon->strokes;
    while (*p) {
        const int n = *p++;
        ImVec2 first, last;
        for (int i = 0; i < n; ++i, p += 2) {
            last = ImVec2(center.x + (p[0]-48)*unit/5.f,center.y + (p[1]-48)*unit/5.f);
            if (!i) first = last;
            draw->PathLineTo(last);
        }
        draw->PathStroke(color,0,1.7f*unit);
        draw->AddCircleFilled(first,.85f*unit,color,8);
        draw->AddCircleFilled(last,.85f*unit,color,8);
    }
}

static const Award previews[] = {
    {0,"muda","7 Page Muda"}, {0,"hat","Hat Trick"}, {0,"twice","Lightning Strikes Twice"},
    {0,"blitz","Blink and It's Over"}, {0,"reply","And I Took That Personally"},
    {0,"oops","Wrong Net, Champ"}, {0,"double","Double Agent"}, {0,"evil","Evil Hat Trick"},
    {0,"spades","Ace of Spades"},
    {0,"dime","Dime"}, {0,"gordie","Gordie Who?"}, {0,"combat","Ace Combat"},
    {0,"solo","Fine, I'll Do It Myself"}, {0,"cheesy","Double Cheesy Gordieta Crunch"}
};
static_assert(sizeof previews / sizeof *previews == matchlab::Count, "Missing challenge preview");

struct AwardDisplay {
    char id[80];
    bool shown[2][matchlab::Count];
    Award preview, earned[320];
    int count;
    Uint64 until, finish, nextRead, received;
    unsigned nextFrame;
    const char* status;

    void poll(Uint64 now, unsigned local) {
        if (received || now < nextRead) return;
        nextRead = now + 250;
        char path[1350];
        std::snprintf(path,sizeof path,"%s/awards-%s.txt",folder(),id);
        FILE* file = std::fopen(path,"rb");
        if (!file) return;
        char line[120];
        if (std::fgets(line,sizeof line,file)) {
            if (!std::strcmp(line,"confirmed\n")) {
                status = "No new badges";
                while (count < 320 && std::fgets(line,sizeof line,file)) {
                    Award& item = earned[count];
                    int pad;
                    if (std::sscanf(line,"%1d %24[a-z] %72[^\r\n]",&pad,item.key,item.title)!=3 ||
                        pad < 1 || pad > 4 || !(local & (1u << (pad-1)))) continue;
                    item.pads = 1u << (pad-1);
                    ++count;
                }
            } else if (!std::strcmp(line,"saved\n")) status = "Saved  /  Check badges in Match Lab";
            else if (!std::strcmp(line,"local\n")) status = "Local only  /  Check controller links";
        }
        std::fclose(file);
        if (status) {
            received = now;
            if (std::getenv("STRIKERS_ONLINE_TEST_REEL"))
                std::fprintf(stderr,"[lab] full-time badges %d\n",count);
        }
    }
};

void drawAwards() {
    static AwardDisplay ui = {};
    const auto& report = PortMatchChallenges();
    const unsigned local = report.pads[0] | report.pads[1];
    if (!local) return;
    const char* id = PortMatchHighlightId();
    if (std::strcmp(id,ui.id)) {
        ui = {};
        std::snprintf(ui.id,sizeof ui.id,"%s",id);
    }
    const Uint64 now = SDL_GetTicks();
    const Award* rows = nullptr;
    int count = 0;
    char caption[80];
    if (!report.complete) {
        if (PortOnlinePanelOpen()) return;
        if (report.filmTime > 0 && unsigned(report.filmTime) >= ui.nextFrame) {
            PortFilmFrame(folder(),id,report.filmTime);
            ui.nextFrame = (unsigned(report.filmTime)/4 + 1)*4;
        }
        if (now >= ui.until) {
            const unsigned settled = report.online ? PortOnlineSettledTick() : 0;
            for (int side = 0; side < 2 && now >= ui.until; ++side)
                for (int k = 0; k < matchlab::Count; ++k) {
                    if (ui.shown[side][k] || !report.ready(side,k,settled)) continue;
                    ui.shown[side][k] = true;
                    ui.preview = previews[k];
                    ui.preview.pads = report.pads[side];
                    ui.until = now + 3200;
                    break;
                }
        }
        if (now >= ui.until) return;
        rows = &ui.preview;
        count = 1;
        std::snprintf(caption,sizeof caption,"CHALLENGE MET  /  FINISH TO CONFIRM");
    } else {
        if (!ui.finish) ui.finish = now;
        if (!ui.received && now - ui.finish >= 30000) return;
        ui.poll(now,local);
        if (!ui.received && now - ui.finish > 8500) return;
        const int pages = ui.count ? (ui.count+2)/3 : 1;
        const int page = ui.received ? (int)((now-ui.received)/4500) : 0;
        if (page >= pages) return;
        rows = &ui.earned[page*3];
        count = ui.count - page*3;
        if (count > 3) count = 3;
        if (pages > 1) std::snprintf(caption,sizeof caption,"NEW BADGES  /  %d OF %d",page+1,pages);
        else std::snprintf(caption,sizeof caption,"%s",count ? "NEW BADGES  /  MATCH LAB" : "FULL TIME  /  MATCH LAB");
    }

    const ImVec2 screen = ImGui::GetIO().DisplaySize;
    const float unit = std::fmin(screen.x/800.f,screen.y/540.f);
    if (unit <= 0) return;
    auto point = [&](float x,float y) { return ImVec2((15+x)*unit,(83+y)*unit); };
    ImDrawList* draw = ImGui::GetForegroundDrawList();
    ImFont* font = PortPanelBodyFont();
    const ImU32 ink = IM_COL32(7,22,43,245), white = IM_COL32(249,252,255,255);
    const ImU32 accent = count && report.complete ? IM_COL32(105,247,184,255) : IM_COL32(255,212,83,255);
    const float height = 27.f + (count ? count*28.f : 24.f);
    draw->AddRectFilled(point(0,0),point(273,height),ink,6*unit);
    draw->AddRectFilled(point(0,5),point(3,height-5),accent,unit);
    draw->PushTextureID(font->ContainerAtlas->TexID);
    auto text = [&](float x,float y,float size,float space,ImU32 color,const char* value) {
        float width = font->CalcTextSizeA(size,2000.f,0,value).x;
        if (width > space) size *= space/width;
        draw->AddText(font,size*unit,point(x,y-size*.5f),color,value);
    };
    text(12,13,11,250,accent,caption);
    if (!count) text(12,33,14,250,white,ui.status ? ui.status :
                     now - ui.finish < 4500 ? "Syncing result..." : "Sync pending  /  Check Match Lab later");
    for (int i = 0; i < count; ++i) {
        const float y = 36.f + 28*i;
        const Award& a = rows[i];
        draw->AddCircleFilled(point(22,y),12*unit,accent,32);
        badgeIcon(draw,a.key,point(22,y),unit,ink);
        text(40,y,16,190,white,a.title);
        const char* who = a.pads==1 ? "P1" : a.pads==2 ? "P2" : a.pads==4 ? "P3" : a.pads==8 ? "P4" : "TEAM";
        text(238,y,11,31,accent,who);
    }
    draw->PopTextureID();
}
