// Included by the desktop F5 panel. Only public keys cross the local companion boundary.
namespace codes {
static Wheel input;
static online::KeyPair guest;
static uint32_t ticket;
static double nextRead, deadline;
static char response[180], code[7];
static bool joining, approving, automatic;
static char target[25], friendName[17];

static bool send(const char* op, const char* args = "")
{
    const char* dir = PortLabFolder();
    if (!dir) return false;
    char tmp[1300], dst[1300];
    std::snprintf(tmp,sizeof tmp,"%s/room.tmp",dir);
    std::snprintf(dst,sizeof dst,"%s/room.txt",dir);
    FILE* f = std::fopen(tmp,"wb");
    if (!f) return false;
    std::fprintf(f,"%u %s %s\n",ticket,op,args);
    if (std::fclose(f) != 0) return false;
    return std::rename(tmp,dst) == 0;
}

static void stop()
{
    if (ticket) send("close");
    ticket = 0;
    approving=automatic=false;
    target[0]=friendName[0]=0;
    response[0] = code[0] = 0;
    online::Wipe(&guest,sizeof guest);
}

static void begin(bool host)
{
    if (!online::NetRandom(&ticket,sizeof ticket) || !ticket) {
        ticket = 0;
        SDL_strlcpy(response,"error Could not start a secure request.",sizeof response);
        return;
    }
    deadline = ImGui::GetTime()+300;
    response[0] = 0;
    char args[80] = {};
    if (!host) {
        if (!online::NetRandom(guest.secret,sizeof guest.secret)) {
            stop();
            return;
        }
        online::KeyPairFromSecret(&guest);
        std::snprintf(args,sizeof args,"%.6s ",input.text);
        for (int i=0;i<32;i++)
            std::snprintf(args+7+i*2,3,"%02x",guest.publicKey[i]);
    }
    if (!send(host ? (target[0] ? "invite" : "create") : "request", host ? target : args))
        SDL_strlcpy(response,"error Match Lab is busy. Please try again.",sizeof response);
}

static void poll()
{
    if (!ticket || !PortLabFolder() || ImGui::GetTime()<nextRead) return;
    nextRead = ImGui::GetTime()+.25;
    char path[1300];
    std::snprintf(path,sizeof path,"%s/invite.txt",PortLabFolder());
    if (FILE* f=std::fopen(path,"rb")) {
        unsigned id;
        char line[180];
        if (std::fscanf(f,"%u %179[^\n]",&id,line)==2 && id==ticket &&
            !(approving && !std::strncmp(line,"ask ",4))) {
            SDL_strlcpy(response,line,sizeof response);
            if (!std::strncmp(response,"code ",5))
                SDL_strlcpy(code,response+5,sizeof code);
        }
        std::fclose(f);
    }
    if (ImGui::GetTime()>=deadline)
        SDL_strlcpy(response,approving ? "error Accepted, but no connection arrived. Check hosting or swap hosts."
                                       : "error Invite expired. Create a new room.",sizeof response);
}

static void screen(const OnlineState& st, bool host)
{
    begin_screen("##roomcode",target[0] ? "Match invitation" : host ? "Private room" : "Join by code",friendName,false,host ? 27.f : 22.f);
    bool cancel = back_pressed();
    const char* route = st.publicState==ONLINE_PUBLIC_OPEN ? st.publicAddress :
        st.relayState>=ONLINE_RELAY_READY ? st.relayAddress :
        st.publicState==ONLINE_PUBLIC_FOUND && !st.portConflict && st.publicAddress[0] ? st.publicAddress : nullptr;
    if (!ticket && host && !response[0] && route)
        begin(true);
    poll();
    if (!std::strncmp(response,"error ",6)) {
        ImGui::TextWrapped("%s",response+6);
        if (host) PortOnlineApproveGuest(st.roomId,nullptr);
    } else if (!host && !ticket) {
        muted_text("Enter the six characters from your friend.");
        bool enter = false;
        s_padOwned = s_lastInputPad;
        if (s_lastInputPad) {
            wheel_input(input,"ABCDEFGHJKLMNPQRSTUVWXYZ23456789",6);
            wheel_draw(input,6);
        } else {
            ImGui::SetNextItemWidth(ImGui::GetContentRegionAvail().x);
            enter = ImGui::InputText("##code",input.text,7,ImGuiInputTextFlags_CharsUppercase |
                ImGuiInputTextFlags_CharsNoBlank | ImGuiInputTextFlags_EnterReturnsTrue);
            if (ImGui::IsItemActive()) s_textActive = true;
        }
        if (!cancel && (row("request","Request to join") || enter)) {
            if (std::strlen(input.text)==6 && std::strspn(input.text,"ABCDEFGHJKLMNPQRSTUVWXYZ23456789")==6)
                begin(false);
            else SDL_strlcpy(response,"error Use six letters or digits, excluding I, O, 0 and 1.",sizeof response);
        }
    } else if (!host) {
        if (automatic) muted_text("Invitation accepted. Connecting to your friend...");
        else {
            ImGui::Text("Waiting for approval   %02X%02X%02X",guest.publicKey[0],guest.publicKey[1],guest.publicKey[2]);
            muted_text("Read this verification number to your friend.");
        }
        if (!cancel && !std::strncmp(response,"join ",5)) {
            joining = PortOnlinePrivateJoin(response+5,guest.secret)!=0;
            stop();
            s_idleScreen = SCR_HOME;
        }
    } else if (!ticket) {
        if (st.portConflict)
            ImGui::TextWrapped("Your router already uses UDP %u. Change the host port in Online Settings and create a new room.", (unsigned)st.roomPort);
        else if (st.publicState==ONLINE_PUBLIC_LOOKING)
            muted_text("Checking your router...");
        else if (st.publicState==ONLINE_PUBLIC_SHARED)
            ImGui::TextWrapped("Your network shares its internet address. Try hosting from home Wi-Fi or ask your friend to host.");
        else if (st.publicState==ONLINE_PUBLIC_FAILED)
            ImGui::TextWrapped("Could not find your internet address. Check your connection and reopen the room.");
        else if (st.publicState==ONLINE_PUBLIC_NONE)
            ImGui::TextWrapped("Internet hosting is off. Set online_public to 1 in strikers.ini and restart the game.");
        else
            ImGui::TextWrapped("Unable to open UDP port %u. Check Online Settings or ask your friend to host.",(unsigned)st.roomPort);
    } else {
        if (code[0]) ImGui::Text("Room code     %s",code);
        if (!std::strncmp(response,"ask ",4) && std::strlen(response)>69) {
            uint8_t key[32];
            bool ok = true;
            for (int i=0;i<32;i++) {
                unsigned byte;
                if (std::sscanf(response+4+2*i,"%2x",&byte)!=1) { ok=false; break; }
                key[i]=(uint8_t)byte;
            }
            ImGui::Text("Request from %s",response+69);
            if (ok && !target[0]) ImGui::Text("Confirm together   %02X%02X%02X",key[0],key[1],key[2]);
            if (ok && (target[0] || row("allow","Approve player")) && !cancel) {
                if (route && PortOnlineApproveGuest(st.roomId,key) && send("approve",route)) {
                    approving=true;
                    deadline=ImGui::GetTime()+30;
                    SDL_strlcpy(response,"approved",sizeof response);
                } else {
                    PortOnlineApproveGuest(st.roomId,nullptr);
                    cancel=true;
                }
            }
        } else {
            if (target[0]) {
                ImGui::TextWrapped("%s", approving ? "Accepted. Connecting..." :
                    !std::strncmp(response,"sent ",5) ? "Invitation sent. Waiting for a reply..." : "Sending invitation...");
            } else muted_text(!code[0] ? "Creating code..." :
                !std::strcmp(response,"approved") ? "Approved. Connecting..." : "Share privately. Valid for five minutes.");
        }
    }
    if (host && st.relayState < ONLINE_RELAY_READY && st.publicState==ONLINE_PUBLIC_FOUND && !st.portConflict)
        ImGui::TextWrapped("UDP %u is unconfirmed. Friends on your network can try a local connection. If a remote invite fails, swap hosts.",(unsigned)st.roomPort);
#if defined(_WIN32)
    if (host && st.roomPort && st.relayState < ONLINE_RELAY_READY) {
        bool missing = false;
        if (PortHostingBlock(st.roomPort,&missing))
            ImGui::TextWrapped("Windows Firewall has a block for this game. Run Hosting Setup for UDP %u.",(unsigned)st.roomPort);
        else if (missing)
            ImGui::TextWrapped("No Windows allow rule found for this copy. If joining fails, run Hosting Setup for UDP %u in this folder.",(unsigned)st.roomPort);
    }
#endif
    if (row("cancel",host ? "Close private room" : "Cancel")) cancel=true;
    const Hint hints[] = {{PAD_BUTTON_B,T_HINT_BACK}};
    end_screen(hints,1);
    if (cancel) {
        stop();
        s_idleScreen=SCR_HOME;
        if (host) PortOnlineLeave();
    }
}
}
