// Shared desktop Online Play hub. No credentials enter the renderer.
namespace club {
struct Player { char status[12], id[25], name[17]; };
struct Directory {
    char me[17], invite[7], sender[17];
    Player players[32];
    int count;
};
static Directory list;
static char note[128], bits[10001], dismissed[7];
static bool linked, confirmed, focusInvite, helperReady;
static bool commandFailed;
static int width, pad = 1, pending;
static double nextRead, nextActivity;
static int lastState;
static bool signingOut;

static FILE* file(const char* name, const char* mode)
{
    const char* dir = PortLabFolder();
    if (!dir) return nullptr;
    char path[1300];
    std::snprintf(path,sizeof path,"%s/%s",dir,name);
    return std::fopen(path,mode);
}

static void command(const char* action)
{
    commandFailed=true;
    if (FILE* f=file("command.txt","wb")) {
        const int written=std::fprintf(f,"%d %s\n",pad,action);
        commandFailed=std::fclose(f)!=0 || written<0;
    }
}

static void activity(int state)
{
    if (state==lastState && (!state || ImGui::GetTime()<nextActivity)) return;
    lastState=state;
    nextActivity=ImGui::GetTime()+3;
    if (!state) {
        confirmed=false;
        signingOut=false;
        list={};
    }
    if (FILE* f=file("activity.txt","wb")) {
        std::fputs(state==1 ? "ready" : state==2 ? "lobby" : state==3 ? "playing" : "off",f);
        std::fclose(f);
    }
}

static void refresh()
{
    if (ImGui::GetTime()<nextRead) return;
    nextRead=ImGui::GetTime()+.35;
    list={};
    helperReady=confirmed=linked=false;
    width=pending=0;
    char roster[40]={}, names[4][32]={};
    FILE* f=file("state.txt","rb");
    if (!f) return;
    bool valid=std::fscanf(f,"%39s\n%127[^\n]\n",roster,note)==2;
    for (auto& name:names)
        valid=valid && std::fscanf(f,"%31[^\n]\n",name)==1;
    int w=0;
    valid=valid && std::fscanf(f,"%d %d",&pending,&w)==2 &&
          pending>=0 && pending<=4 && w>=0 && w<100;
    if (valid && w>0)
        valid=std::fscanf(f,"%10000s",bits)==1 && std::strlen(bits)==(size_t)(w*w);
    std::fclose(f);
    if (!valid) return;
    width=w;
    helperReady=true;
    linked=std::strcmp(roster,"off")!=0;
    if (!linked) { signingOut=false; return; }
    for (int i=0;i<4;++i) if (std::strcmp(names[i],"Guest")) { pad=i+1; break; }
    f=file("directory.txt","rb");
    if (!f) return;
    long long issued=0;
    char id[40], line[128];
    const auto now=std::time(nullptr);
    if (std::fgets(line,sizeof line,f) &&
        std::sscanf(line,"%39s %lld %16[^\n]",id,&issued,list.me)==3 &&
        !std::strcmp(id,roster) && now>=issued && now-issued<30) {
        confirmed=true;
        while (list.count<32 && std::fgets(line,sizeof line,f)) {
            auto& p=list.players[list.count];
            if (std::sscanf(line,"%11s %24s %16[^\n]",p.status,p.id,p.name)!=3) continue;
            if (!std::strcmp(p.status,"invite") && std::strlen(p.id)==6) {
                static char lastInvite[7];
                if (std::strcmp(lastInvite,p.id)) {
                    SDL_strlcpy(lastInvite,p.id,sizeof lastInvite);
                    focusInvite=true;
                }
                SDL_strlcpy(list.invite,p.id,sizeof list.invite);
                SDL_strlcpy(list.sender,p.name,sizeof list.sender);
            } else if (std::strlen(p.id)==24) ++list.count;
        }
    }
    std::fclose(f);
}

static const ImVec4 mint(.49f,.97f,.73f,1);
static void banner(const char* title, const char* subtitle, bool live)
{
    const float p=px(), w=ImGui::GetContentRegionAvail().x;
    const ImVec2 a=ImGui::GetCursorScreenPos(), b(a.x+w,a.y+p*4.3f);
    auto* dl=ImGui::GetWindowDrawList();
    const auto accent=live ? mint : kGold;
    dl->AddRectFilledMultiColor(a,b,IM_COL32(18,61,74,255),IM_COL32(12,35,53,255),
                                IM_COL32(10,32,48,255),IM_COL32(15,47,61,255));
    dl->AddRectFilled(a,ImVec2(a.x+p*.19f,b.y),col(accent));
    // Pitch markings on the right, leaving a clear area for the name and status.
    dl->PushClipRect(a,b,true);
    const ImVec2 c(b.x-3.7f*p,a.y+p*2.15f);
    dl->AddCircle(c,p*1.34f,col(accent,.28f),48,p*.08f);
    dl->AddLine(ImVec2(c.x,a.y),ImVec2(c.x,b.y),col(accent,.28f),p*.08f);
    dl->AddCircleFilled(c,p*.16f,col(accent));
    dl->PopClipRect();
    title_at(dl,s_fonts->head,ImVec2(a.x+p,a.y+p*.47f),kText,title,w-p*8);
    title_at(dl,s_fonts->body,ImVec2(a.x+p,a.y+p*2.53f),accent,subtitle,w-p*8);
    ImGui::Dummy(ImVec2(w,p*4.3f));
}

static void login()
{
    banner("Match Lab","SIGN IN TO PLAY ONLINE",false);
    if (!PortLabFolder()) {
        ImGui::TextWrapped("Match Lab is unavailable. Use a full desktop package with Match Lab and match history enabled.");
        return;
    }
    if (!helperReady) {
        ImGui::TextWrapped("Waiting for Match Lab to start. Check for a system prompt behind the game.");
        muted_text("If this continues, close all copies of the game and reopen the full download with the MatchLab folder beside the game.");
        return;
    }
    if (commandFailed)
        ImGui::TextWrapped("Could not send the request to Match Lab. Try again or restart the game.");
    if (linked) {
        ImGui::TextWrapped("Checking your account and loading players. If this takes a while, check your connection.");
        if (row("disconnect",signingOut ? "Confirm sign out" : "Sign out of Match Lab")) {
            if (signingOut) { command("forget"); signingOut=false; }
            else signingOut=true;
        }
        return;
    }
    ImGui::TextWrapped("Use an invited account. Other approved players can see your name and status while you play online.");
    if (pending && width) {
        const int unit=ImMax(1,(int)(ImMin(px()*11,ImGui::GetContentRegionAvail().x)/width));
        const float edge=(float)(unit*width);
        const ImVec2 a=ImGui::GetCursorScreenPos();
        auto* dl=ImGui::GetWindowDrawList();
        dl->AddRectFilled(a,ImVec2(a.x+edge,a.y+edge),IM_COL32_WHITE);
        for (int i=0;i<width*width;i++) if (bits[i]=='1') {
            float x=a.x+(i%width)*unit,y=a.y+(i/width)*unit;
            dl->AddRectFilled(ImVec2(x,y),ImVec2(x+unit,y+unit),IM_COL32_BLACK);
        }
        ImGui::Dummy(ImVec2(edge,edge));
    }
    if (pending) pad=pending;
    if (!pending && row("pad","Controller",nullptr,true,format("P%d",pad))) pad=pad%4+1;
    if (row("browser","Continue in browser",nullptr,true,"GO",true)) command("browser");
    if (row("pair",pending ? "Cancel sign-in" : "Scan a QR code")) command(pending ? "cancel" : "pair");
    muted_text(note);
}

static bool player_row(const Player& player)
{
    const bool ready=!std::strcmp(player.status,"ready");
    const float p=px(),w=ImGui::GetContentRegionAvail().x;
    ImGui::BeginDisabled(!ready);
    bool pressed=ImGui::InvisibleButton(player.id,ImVec2(w,p*2.9f),ImGuiButtonFlags_EnableNav);
    const ImVec2 a=ImGui::GetItemRectMin(),b=ImGui::GetItemRectMax();
    const bool focus=ImGui::IsItemFocused();
    auto* dl=ImGui::GetWindowDrawList();
    dl->AddRectFilled(a,b,col(focus||ImGui::IsItemHovered() ? kButtonHover : kRaised),p*.22f);
    const ImVec2 center(a.x+1.62f*p,a.y+1.45f*p);
    dl->AddCircleFilled(center,p,col(kButtonHover));
    char initial[]={player.name[0],0};
    auto size=text_size(s_fonts->body,initial);
    text_at(dl,s_fonts->body,ImVec2(center.x-size.x/2,center.y-size.y/2),kText,initial);
    dl->AddCircleFilled(ImVec2(center.x+p*.72f,center.y+p*.65f),p*.28f,col(ready?mint:kGold));
    title_at(dl,s_fonts->body,ImVec2(a.x+p*3.35f,a.y+p*.85f),kText,player.name,w-p*14);
    const char* action=ready?"INVITE":!std::strcmp(player.status,"playing")?"IN MATCH":"IN LOBBY";
    size=text_size(s_fonts->body,action);
    text_at(dl,s_fonts->body,ImVec2(b.x-p-size.x,center.y-size.y/2),ready?mint:kGold,action);
    if (focus) focus_ring(a,b);
    ImGui::EndDisabled();
    return ready && pressed;
}

static void home()
{
    banner(list.me,"ONLINE   /   MATCH LAB",true);
    const bool columns=ImGui::GetContentRegionAvail().x>=px()*37 &&
                       ImGui::BeginTable("##hub",2,ImGuiTableFlags_SizingStretchProp);
    if (columns) {
        ImGui::TableSetupColumn("Players",ImGuiTableColumnFlags_WidthStretch,1.4f);
        ImGui::TableSetupColumn("Room",ImGuiTableColumnFlags_WidthStretch,1.f);
        ImGui::TableNextColumn();
    }
    if (*list.invite && std::strcmp(dismissed,list.invite)) {
        section("MATCH INVITATION");
        if (focusInvite) {
            ImGui::SetScrollY(0);
            focusInvite=false;
        }
        if (row("accept",list.sender,"Accept invitation",true,"PLAY",true)) {
            codes::stop();
            codes::automatic=true;
            codes::input=Wheel{};
            wheel_set(codes::input,list.invite,6);
            codes::begin(false);
            s_idleScreen=SCR_CODE;
        }
        if (row("decline","Decline") && codes::send("decline",list.invite))
            SDL_strlcpy(dismissed,list.invite,sizeof dismissed);
    }
    section(format("PLAYERS ONLINE    %d",list.count));
    if (!list.count) {
        muted_text("No other players online yet.");
        ImGui::TextWrapped("Ask a friend to open Online Play. Their name will appear here.");
    }
    for (int i=0;i<list.count;++i) {
        auto& peer=list.players[i];
        if (player_row(peer)) {
            codes::stop();
            SDL_strlcpy(codes::target,peer.id,sizeof codes::target);
            SDL_strlcpy(codes::friendName,peer.name,sizeof codes::friendName);
            if (!PortOnlinePrivateHost()) codes::stop();
        }
    }
    if (columns) ImGui::TableNextColumn();
    section("PRIVATE ROOMS");
    if (row("private","Create room","Get a six-character code")) {
        codes::stop();
        PortOnlinePrivateHost();
    }
    if (row("code","Join by code","Enter the room code")) {
        codes::stop();
        codes::input=Wheel{};
        s_idleScreen=SCR_CODE;
    }
    section("ACCOUNT");
    if (row("settings",text(T_SETTINGS))) s_idleScreen=SCR_SETTINGS;
    if (row("signout",signingOut?"Confirm sign out":"Sign out")) {
        if (signingOut) {
            command("forget");
            confirmed=false;
            signingOut=false;
        } else signingOut=true;
    }
    if (signingOut && row("stay","Stay signed in")) signingOut=false;
    if (columns) ImGui::EndTable();
}
} // namespace club
