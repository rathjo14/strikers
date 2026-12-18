// The match report: what happened in a match, play by play, and what each player did, added up
// when it ends. It only reads the game; it rolls no dice and changes nothing.

#include "port/match_report.h"
#include "port/match_challenges.h"
#include "port/match_link.h"

#include "port/benchmark.h"
#include "port/host.h"
#include "port/input.h"
#if defined(PORT_USE_AURORA) && !defined(__SWITCH__)
#include "strikers_version.h"
#include <SDL3/SDL_filesystem.h>
#include <aurora/aurora.h>
namespace aurora { extern AuroraConfig g_config; }
#endif
#include "port/character_roles.h"
#include "port/determinism.h"
#include "port/online.h"
#include "port/lockstep.h"
#include "port/rollback.h"
#include "port/overlay.h"

#include "Game/AI/Fielder.h"
#include "Game/AI/FielderActions.h"
#include "Game/AI/ShotMeter.h"
#include "Game/Ball.h"
#include "Game/Character.h"
#include "Game/DB/StatsTracker.h"
#include "Game/EventDataTypes.h"
#include "Game/Field.h"
#include "Game/FixedUpdateTask.h"
#include "Game/Game.h"
#include "Game/GameInfo.h"
#include "Game/Goalie.h"
#include "Game/Net.h"
#include "Game/Physics/PhysicsNet.h"
#include "Game/Player.h"
#include "Game/Sys/clock.h"
#include "Game/Sys/eventman.h"
#include "Game/Team.h"

#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>

extern float g_fFixedUpdateTick;  // one step of play, in seconds
#include <string.h>

namespace {

const int kFormat = 5;  // goes up whenever the lines change, so a script can tell old logs from new (3: [track] lines, chip= on a shot; 4: e= on plays and tracks; 5: stadium net dimensions)
const int kSides = 2;
const int kSlots = 5;   // the captain, three sidekicks and the goalie, as cTeam::m_pPlayers has them

struct Counts
{
    int shots;
    int firstTime;
    float chanceBefore;    // summed, each out of 100
    float chanceAfter;
    int passes;            // every pass, lobbed ones too
    int lobs;
    int dekes;
    int dekeBoosts;        // dekes that came off and earned the burst of speed
    int triesHit;          // body checks started
    int triesSlide;        // slides started
    int landedHit;         // body checks that floored somebody
    int landedSlide;
    int landedOnBall;      // of those, the ones on the player with the ball
    int knockedDown;       // times floored by one
    int tacklesShrugged;   // this player's tackles that a stronger carrier rode
    int shrugs;            // tackles this player rode
    int tacklesDodged;     // this player's tackles that a more skilful carrier's deke beat
    int dodges;            // tackles this player's deke beat
    int saves;             // a goalie's
    int catches;

    // Measured every frame of play.
    float distance;        // run, in the game's units
    float timeIn[3];       // seconds in the defending, middle and attacking third
    float ballIn[3];       // seconds with the ball in each
    float sumForward;      // position along the pitch, -1 own goal line to 1 theirs, times seconds
    float sumAcross;       // position across it, -1 to 1, times seconds
    float seen;            // seconds measured
    float down;            // seconds on the ground
    float lastX, lastY;
    bool hasLast;
};

Counts s_counts[kSides][kSlots];

// ResetCurrentStats clears team and controller totals on a rematch, but player
// totals span the series. Subtract the kickoff snapshot on a copy for the report.
PlayerStats s_atKickoff[kSides][kSlots];

PlayerStats since_kickoff(int side, int slot)
{
    const StatsTracker* stats = nlSingleton<StatsTracker>::s_pInstance;
    if (!stats)
        return PlayerStats{};
    PlayerStats s = stats->mCurrentPlayerStats[side][slot];
    const PlayerStats& start = s_atKickoff[side][slot];
    s.mNumGoalsFor -= start.mNumGoalsFor;
    s.mNumGoalsOneTimers -= start.mNumGoalsOneTimers;
    s.mNumShootToScoreGoals -= start.mNumShootToScoreGoals;
    s.mNumSTSAttempts -= start.mNumSTSAttempts;
    s.mNumShotsOnGoal -= start.mNumShotsOnGoal;
    s.mNumAssists -= start.mNumAssists;
    s.mNumPassesMade -= start.mNumPassesMade;
    s.mNumPassesReceived -= start.mNumPassesReceived;
    s.mNumPassesIntercepted -= start.mNumPassesIntercepted;
    s.mNumPerfectPasses -= start.mNumPerfectPasses;
    s.mBallPossessionTime -= start.mBallPossessionTime;
    s.mNumSteals -= start.mNumSteals;
    s.mNumHitsMade -= start.mNumHitsMade;
    s.mNumFouls -= start.mNumFouls;
    s.mNumPowerupsUsed -= start.mNumPowerupsUsed;
    s.mNumPowerupsHit -= start.mNumPowerupsHit;
    return s;
}

bool s_inMatch = false;
bool s_reported = false;
int s_matches = 0;
float s_lastClock = -1.0f;
float s_lastTrack = -1.0f;  // the clock at the last [track] line, with s_extra added

// The match clock stops for the slow motion of a perfect pass while the play goes on, slowly. This
// is how much play the clock has not counted so far in the match: e= on a [play] and a [track]
// line, so that t + e is a moment in the play itself and nothing is missing from a recording.
float s_extra = 0.0f;

// Who has the ball, followed frame by frame: the game's own "received" event misses some hand-overs.
const cPlayer* s_holder = NULL;  // the last player to have it
bool s_free = false;             // nobody has it now
float s_freeSince = 0.0f;

// The chance a shot was given, kept from the moment it is worked out to the moment the ball leaves.
struct
{
    const void* shooter;
    float before, after, clock;
    int firstTime;
    int chip;
} s_shot;

int env_int(const char* name, int unset)
{
    const char* value = getenv(name);
    return (value == NULL || *value == '\0') ? unset : atoi(value);
}

// -1 off, otherwise the number of matches before quitting, 0 for no limit.
int limit()
{
    static int s_limit = -2;
    if (s_limit == -2)
    {
        s_limit = env_int("STRIKERS_MATCH_REPORT", -1);
        if (s_limit < -1)
            s_limit = 0;
    }
    return s_limit;
}

// Desktop match history has its own output. Only a finished, closed recording becomes
// visible to the history reader. A rematch starts a fresh file without rotating the game log.
FILE* s_history = NULL;
char s_partial[1280];
char s_complete[1280];
char s_highlightId[80];
matchlab::ChallengeReport s_challenges;

// Rewinding a tick restores the counters and the end of the valid text.
// Later events overwrite speculative text. Only the confirmed prefix reaches disk.
const size_t kMaxOnline = 16 * 1024 * 1024;
char* s_onlineText = NULL;
size_t s_used = 0;
unsigned int s_serial = 0;
int s_humans = 0;
// StatsTracker lives outside the simulation heap. Replaying a predicted hit or pass
// must replace its old contribution instead of counting it twice.
void save_player_stats(void (*append)(const void*, size_t))
{
    const StatsTracker* stats = nlSingleton<StatsTracker>::s_pInstance;
    const bool present = stats && PortSimOnline();
    append(&present, sizeof present);
    if (present)
        append(stats->mCurrentPlayerStats, sizeof stats->mCurrentPlayerStats);
}

size_t restore_player_stats(const unsigned char* bytes)
{
    bool present;
    memcpy(&present, bytes, sizeof present);
    if (!present)
        return sizeof present;
    StatsTracker* stats = nlSingleton<StatsTracker>::s_pInstance;
    if (stats)
        memcpy(stats->mCurrentPlayerStats, bytes + sizeof present, sizeof stats->mCurrentPlayerStats);
    return sizeof present + sizeof stats->mCurrentPlayerStats;
}

const bool s_reportState = (
    PortSimStateHook(save_player_stats, restore_player_stats),
    PortSimState(s_counts, sizeof s_counts), PortSimState(&s_shot, sizeof s_shot),
    PortSimState(&s_lastClock, sizeof s_lastClock), PortSimState(&s_lastTrack, sizeof s_lastTrack),
    PortSimState(&s_extra, sizeof s_extra), PortSimState(&s_holder, sizeof s_holder),
    PortSimState(&s_free, sizeof s_free), PortSimState(&s_freeSince, sizeof s_freeSince),
    PortSimState(&s_challenges.progress, sizeof s_challenges.progress),
    PortSimState(&s_challenges.filmTime, sizeof s_challenges.filmTime),
    PortSimState(&s_used, sizeof s_used), true);

void write_line(const char* fmt, ...)
{
    va_list args;
    va_start(args, fmt);
    if (!s_onlineText)
        vfprintf(s_history ? s_history : stderr, fmt, args);
    else if (s_used < kMaxOnline)
    {
        const size_t left = kMaxOnline - s_used;
        const int n = vsnprintf(s_onlineText + s_used, left, fmt, args);
        s_used += n < 0 || (size_t)n >= left ? left : (size_t)n;
    }
    va_end(args);
}

void start_history()
{
#if defined(PORT_USE_AURORA) && !defined(__SWITCH__)
    const GameInfoManager* info = nlSingleton<GameInfoManager>::s_pInstance;
    const bool online = PortSimOnline() != 0;
    if (!info || !info->IsInFriendlyMode() || info->mIsInStrikers101Mode || (!online && PortOnlineActive())
        || PortBenchEnabled() || PortInputReplayStatus(NULL, NULL, NULL, NULL, NULL)
        || env_int("STRIKERS_MATCH_HISTORY", 1) == 0)
        return;

    const char* roster = PortLabRoster();
    if (online && !strcmp(roster, "off"))
        return;
    const char* user = aurora::g_config.userPath;
    if (!user || !*user)
        return;
    char dir[1100];
    const int len = snprintf(dir, sizeof dir, "%s/match-history", user);
    if (len < 0 || len >= (int)sizeof dir || !SDL_CreateDirectory(dir))
    {
        fprintf(stderr, "[history] Cannot create the match folder.\n");
        return;
    }

    // A desktop close can exit the main loop without destroying cGame.
    static const int registered = atexit(PortMatchReportCancel);
    (void)registered;

    // Neither the clock nor the file ID consumes any of the game's random numbers.
    const long long started = (long long)time(NULL);
    char id[80];
    snprintf(id, sizeof id, "%lld-%llu", started, port_monotonic_ns());
    if (strcmp(roster, "off") != 0)
        snprintf(s_highlightId, sizeof s_highlightId, "%s", id);
    snprintf(s_partial, sizeof s_partial, "%s/%s.part", dir, id);
    snprintf(s_complete, sizeof s_complete, "%s/%s.txt", dir, id);
    s_history = fopen(s_partial, "wbx");
    if (!s_history)
    {
        fprintf(stderr, "[history] Cannot open a new recording.\n");
        return;
    }
    int sides[4] = {-1,-1,-1,-1}, slots[4] = {-1,-1,-1,-1};
    if (online)
    {
        const OnlineState& state = *PortOnlineGetState();
        s_serial = state.matchSerial;
        s_humans = 0;
        for (int slot = 0; slot < 4; ++slot)
        {
            if (state.desc.slotMachine[slot] < 0)
                continue;
            s_humans |= 1 << slot;
            const int local = PortOnlineSlotLocalPort(slot);
            if (local >= 0 && local < 4 && state.desc.slotMachine[slot] == state.self)
            {
                sides[local] = state.desc.padSide[slot];
                slots[local] = slot;
            }
        }
        s_used = 0;
        s_onlineText = (char*)malloc(kMaxOnline);
        if (!s_onlineText || !state.roomId || !s_humans)
        {
            PortMatchReportCancel();
            return;
        }
        fprintf(s_history, "[history] mode=online session=m%08x%08x%016llx slot0=%d slot1=%d slot2=%d slot3=%d ",
                (unsigned)state.roomId, s_serial, (unsigned long long)state.descHash,
                slots[0], slots[1], slots[2], slots[3]);
    }
    else
    {
        fprintf(s_history, "[history] mode=grudge ");
        for (int i = 0; i < 4; ++i)
            sides[i] = info->GetPlayingSide(i);
    }
    s_challenges.online = online;
    for (int port = 0; port < 4; ++port)
        if (s_highlightId[0] && (sides[port] == 0 || sides[port] == 1) && PortLabLinked(port))
            s_challenges.pads[sides[port]] |= 1u << port;
    fprintf(s_history, "id=%s started=%lld build=%s stadium=%d pad0=%d pad1=%d pad2=%d pad3=%d lab=%s\n",
            id, started, STRIKERS_VERSION_STR, (int)info->GetStadium(), sides[0], sides[1], sides[2], sides[3], roster);
#endif
}

void close_history(bool finished)
{
    if (!s_history)
        return;
    if (s_onlineText)
    {
        if (finished && (s_used >= kMaxOnline || fwrite(s_onlineText, 1, s_used, s_history) != s_used))
        {
            fprintf(stderr, "[history] Online recording too large or write failed.\n");
            finished = false;
        }
        free(s_onlineText);
        s_onlineText = NULL;
    }
    const bool error = ferror(s_history) != 0;
    const bool closed = fclose(s_history) == 0;
    s_history = NULL;
    if (!finished)
        remove(s_partial);
    else if (error || !closed || rename(s_partial, s_complete) != 0)
        fprintf(stderr, "[history] Could not save the completed match.\n");
    else
    {
        s_challenges.complete = true;
        fprintf(stderr, "[history] Saved completed match.\n");
    }
    if (!s_challenges.complete)
        s_challenges = {};
}

bool plays()
{
    if (s_history)
        return true;
    static int s_plays = -1;
    if (s_plays < 0)
        s_plays = (limit() >= 0 && env_int("STRIKERS_MATCH_PLAYS", 1) != 0) ? 1 : 0;
    return s_plays != 0;
}

// Whether to log where everybody is (the [track] lines). STRIKERS_MATCH_TRACK=0 leaves them out.
bool tracks()
{
    if (s_history)
        return true;
    static int s_tracks = -1;
    if (s_tracks < 0)
        s_tracks = (plays() && env_int("STRIKERS_MATCH_TRACK", 1) != 0) ? 1 : 0;
    return s_tracks != 0;
}

float overtime_cap()
{
    static float s_cap = -1.0f;
    if (s_cap < 0.0f)
    {
        const char* value = getenv("STRIKERS_MATCH_REPORT_OT");
        s_cap = (value == NULL || *value == '\0') ? 120.0f : (float)atof(value);
        if (s_cap < 0.0f)
            s_cap = 0.0f;
    }
    return s_cap;
}

bool live()
{
    return s_inMatch && !s_reported && g_pGame != NULL && g_pGame->m_pGameClock != NULL && g_pTeams[0] != NULL && g_pTeams[1] != NULL;
}

bool where(const void* player, int* side, int* slot)
{
    if (player != NULL && s_inMatch)
    {
        for (int s = 0; s < kSides; s++)
        {
            if (g_pTeams[s] == NULL)
                continue;
            for (int p = 0; p < kSlots; p++)
            {
                if (g_pTeams[s]->m_pPlayers[p] == player)
                {
                    *side = s;
                    *slot = p;
                    return true;
                }
            }
        }
    }
    *side = -1;
    *slot = -1;
    return false;
}

Counts* counts_of(const void* player)
{
    int side, slot;
    return where(player, &side, &slot) ? &s_counts[side][slot] : NULL;
}

float game_clock()
{
    return g_pGame->m_pGameClock->m_fTimer;
}

// 1 if the side attacks towards +x, -1 towards -x.
float attack_direction(int side)
{
    const cNet* net = g_pTeams[side]->GetOtherNet();
    return (net != NULL && net->m_v3NetLocation.x < 0.0f) ? -1.0f : 1.0f;
}

// One [play] line: the clock, what it was, who did it and where they stood, then whatever else.
// With nobody to name, the place is the ball's.
void play(const char* kind, const void* who, const char* format, ...)
{
    if (!plays() || !live())
        return;

    int side, slot;
    float x, y;
    if (where(who, &side, &slot))
    {
        const cPlayer* player = (const cPlayer*)who;
        x = player->m_v3Position.x;
        y = player->m_v3Position.y;
    }
    else if (g_pBall != NULL)
    {
        x = g_pBall->m_v3Position.x;
        y = g_pBall->m_v3Position.y;
    }
    else
    {
        x = y = 0.0f;
    }

    char extra[192];
    extra[0] = '\0';
    if (format != NULL)
    {
        va_list args;
        va_start(args, format);
        vsnprintf(extra, sizeof extra, format, args);
        va_end(args);
    }
    write_line("[play] t=%.2f e=%.2f k=%s s=%d p=%d x=%.1f y=%.1f%s%s\n", (double)game_clock(), (double)s_extra, kind, side, slot,
            (double)x, (double)y, extra[0] != '\0' ? " " : "", extra);
}

// The names strikers.ini uses for team1 and sidekick1, indexed by eCharacterClass.
const char* class_name(int cc)
{
    static const char* const kNames[NUM_FIELDER_CLASSES] = {
        "birdo", "daisy", "donkeykong", "hammerbro", "koopa", "luigi", "mario", "peach", "toad", "waluigi", "wario", "yoshi", "superteam",
    };
    return (cc >= 0 && cc < NUM_FIELDER_CLASSES) ? kNames[cc] : "goalie";
}

template <typename T>
T* data_as(void* data, u32 id)
{
    return (data != NULL && port_event_data_id((EventData*)data) == id) ? (T*)data : NULL;
}

void follow_ball()
{
    const cPlayer* owner = (g_pBall != NULL) ? g_pBall->m_pOwner : NULL;
    if (owner == NULL)
    {
        if (!s_free)
        {
            s_free = true;
            s_freeSince = game_clock();
        }
        return;
    }
    if (owner != s_holder)
    {
        int fromSide, fromSlot;
        where(s_holder, &fromSide, &fromSlot);
        play("has", owner, "from_s=%d from_p=%d free=%.2f", fromSide, fromSlot, s_free ? (double)(game_clock() - s_freeSince) : 0.0);
        s_holder = owner;
    }
    s_free = false;
}

// Whether `player` has the ball, or had it until a moment ago and nobody has had it since. A tackle
// is worked out before this frame's follow_ball, so a ball knocked loose this frame still counts.
bool on_the_ball(const void* player)
{
    if (player == NULL || g_pBall == NULL)
        return false;
    if (g_pBall->m_pOwner == player)
        return true;
    return g_pBall->m_pOwner == NULL && s_holder == player && (!s_free || game_clock() - s_freeSince < 0.25f);
}

// Three hex digits for a place on the pitch or a height: (v + offset) * 40, so 0.025 of a unit.
int hex3(float v, float offset)
{
    const int n = (int)floor((v + offset) * 40.0f + 0.5f);
    return n < 0 ? 0 : n > 4095 ? 4095 : n;
}

// What a player is doing, as one digit of a [track] line: 0 nothing to draw, 1 on the ground or
// reeling, 2 sliding, 3 body-checking, 4 deking, 5 shooting.
int doing(const cPlayer* player)
{
    if (player->m_eClassType != FIELDER)
        return 0;
    const cFielder* fielder = (const cFielder*)player;
    switch (fielder->m_eActionState)
    {
    case ACTION_SLIDE_ATTACK:
        return 2;
    case ACTION_HIT:
        return 3;
    case ACTION_DEKE:
        return 4;
    case ACTION_SHOT:
    case ACTION_LOOSE_BALL_SHOT:
    case ACTION_ONETIMER:
    case ACTION_LATE_ONETIMER_FROM_VOLLEY:
    case ACTION_SHOOT_TO_SCORE:
        return 5;
    case ACTION_HIT_REACT:
    case ACTION_SLIDE_ATTACK_REACT:
    case ACTION_SLIDE_FAIL_REACT:
    case ACTION_BOMB_REACT:
    case ACTION_SHELL_REACT:
    case ACTION_BANANA_REACT:
    case ACTION_STS_HIT_REACT:
    case ACTION_SQUISH_REACT:
    case ACTION_ELECTROCUTION:
        return 1;
    default:
        return fielder->IsFallenDown(0.0f) ? 1 : 0;
    }
}

// A [track] line ten times a second of play, for the board to play a match back: the clock, who
// has the ball (o: side * 5 + slot, or -), the ball (b: x, y and height) and the ten players in
// that same order (p: x, y and what each is doing). Packed with hex3, because there are over a
// thousand lines a match; a place is offset by 51.2 and a height by nothing.
void track(float clock)
{
    if (!tracks() || g_pBall == NULL)
        return;
    const float moment = clock + s_extra;
    if (moment >= s_lastTrack && moment - s_lastTrack < 0.0995f)
        return;
    s_lastTrack = moment;

    char players[kSides * kSlots * 7 + 1];
    int n = 0;
    for (int side = 0; side < kSides; side++)
    {
        for (int slot = 0; slot < kSlots; slot++)
        {
            const cPlayer* player = g_pTeams[side]->m_pPlayers[slot];
            if (player == NULL)
                n += snprintf(players + n, sizeof players - n, "0000000");
            else
                n += snprintf(players + n, sizeof players - n, "%03x%03x%x", hex3(player->m_v3Position.x, 51.2f),
                              hex3(player->m_v3Position.y, 51.2f), doing(player));
        }
    }

    int side, slot;
    char owner = '-';
    if (where(g_pBall->m_pOwner, &side, &slot))
        owner = (char)('0' + side * kSlots + slot);
    write_line("[track] t=%.2f e=%.2f o=%c b=%03x%03x%03x p=%s\n", (double)clock, (double)s_extra, owner,
            hex3(g_pBall->m_v3Position.x, 51.2f), hex3(g_pBall->m_v3Position.y, 51.2f), hex3(g_pBall->m_v3Position.z, 0.0f), players);
}

// Where everybody is, once a frame of play.
void measure()
{
    const float clock = game_clock();
    const float dt = clock - s_lastClock;
    s_lastClock = clock;
    // Slow motion: the clock stands still and this is one step of play all the same. The recording
    // goes on; what a player's line adds up (time on the ball, distance run) stays by the clock.
    if (g_pGame->IsGameplayOrOvertime() && dt == 0.0f && clock > 0.0f && FixedUpdateTask::mTimeScale < 1.0f)
    {
        s_extra += g_fFixedUpdateTick;
        track(clock);
    }
    if (!g_pGame->IsGameplayOrOvertime() || dt <= 0.0f || dt > 0.25f)
    {
        for (int side = 0; side < kSides; side++)
            for (int slot = 0; slot < kSlots; slot++)
                s_counts[side][slot].hasLast = false;
        return;
    }

    const float goalX = (float)fabs(cField::GetGoalLineX(1u));
    const float sideY = (float)fabs(cField::GetSidelineY(1u));
    if (goalX <= 0.0f || sideY <= 0.0f)
        return;

    track(clock);

    const cPlayer* owner = (g_pBall != NULL) ? g_pBall->m_pOwner : NULL;
    for (int side = 0; side < kSides; side++)
    {
        const float direction = attack_direction(side);
        for (int slot = 0; slot < kSlots; slot++)
        {
            const cPlayer* player = g_pTeams[side]->m_pPlayers[slot];
            if (player == NULL)
                continue;

            Counts& c = s_counts[side][slot];
            const float x = player->m_v3Position.x;
            const float y = player->m_v3Position.y;
            if (c.hasLast)
            {
                const float step = (float)sqrt((x - c.lastX) * (x - c.lastX) + (y - c.lastY) * (y - c.lastY));
                if (step < 3.0f)  // further than that in a frame is being put somewhere, not running
                    c.distance += step;
            }
            c.lastX = x;
            c.lastY = y;
            c.hasLast = true;

            const float forward = direction * x / goalX;
            const int third = forward < -1.0f / 3.0f ? 0 : forward > 1.0f / 3.0f ? 2 : 1;
            c.timeIn[third] += dt;
            if (player == owner)
                c.ballIn[third] += dt;
            c.sumForward += forward * dt;
            c.sumAcross += (y / sideY) * dt;
            c.seen += dt;
            if (player->m_eClassType == FIELDER && ((const cFielder*)player)->IsFallenDown(0.0f))
                c.down += dt;
        }
    }
}

void report(const cGame* game, bool capped)
{
    const float time = game->m_pGameClock->m_fTimer;
    const float duration = game->m_fGameDuration;
    const int score[kSides] = { g_pTeams[0]->m_nScore, g_pTeams[1]->m_nScore };

    const GameInfoManager* info = nlSingleton<GameInfoManager>::s_pInstance;
    int skill = -1, items = -1, superStrikes = -1, bowser = -1;
    if (info != NULL)
    {
        const GameplaySettings& options = info->GetGameplayOptions();
        skill = (int)options.SkillLevel;
        items = options.PowerUps ? 1 : 0;
        superStrikes = options.Shoot2Score ? 1 : 0;
        bowser = info->IsBowserAttackEnabled() ? 1 : 0;
    }

    write_line(
        "[report] match n=%d format=%d time=%.1f duration=%.1f overtime=%d capped=%d score0=%d score1=%d roles=%d skill=%d items=%d"
        " super_strikes=%d bowser=%d goalie0=standard goalie1=standard goal_x=%.2f side_y=%.2f attack0=%d net_width=%.3f net_height=%.3f net_depth=%.3f\n",
        s_matches + 1, kFormat, (double)time, (double)duration, game->mInSuddenDeath ? 1 : 0, capped ? 1 : 0, score[0], score[1],
        PortCharacterRolesEnabled(), skill, items, superStrikes, bowser,
        fabs((double)cField::GetGoalLineX(1u)), fabs((double)cField::GetSidelineY(1u)),
        (int)attack_direction(0), (double)cNet::GetNetWidth(), (double)cNet::GetNetHeight(), (double)PhysicsNet::sfPhysicsNetDepth);

    for (int side = 0; side < kSides; side++)
    {
        for (int slot = 0; slot < kSlots; slot++)
        {
            const cPlayer* player = g_pTeams[side]->m_pPlayers[slot];
            if (player == NULL)
                continue;

            const PlayerStats s = since_kickoff(side, slot);
            const Counts& c = s_counts[side][slot];
            const int cc = (int)player->m_eCharacterClass;
            const double seen = c.seen > 0.0f ? c.seen : 1.0;

            write_line(
                "[report] player side=%d slot=%d class=%s speed=%d shooting=%d passing=%d skill=%d strength=%d"
                " goals=%d goals_first_time=%d goals_super=%d super_attempts=%d shots=%d shots_first_time=%d shots_on_goal=%d"
                " chance_before=%.2f chance=%.2f assists=%d passes=%d passes_all=%d lobs=%d passes_received=%d passes_intercepted=%d"
                " perfect_passes=%d possession=%.1f steals=%d hits=%d dekes=%d deke_boosts=%d tries_hit=%d tries_slide=%d landed_hit=%d landed_slide=%d"
                " landed_on_ball=%d tackles_landed=%d tackles_shrugged=%d knocked_down=%d shrugs=%d tackles_dodged=%d dodges=%d"
                " fouls=%d items_used=%d items_hit=%d"
                " saves=%d catches=%d distance=%.1f t_def=%.1f t_mid=%.1f t_att=%.1f ball_def=%.1f ball_mid=%.1f ball_att=%.1f"
                " avg_forward=%.3f avg_across=%.3f t_down=%.1f\n",
                side, slot, class_name(cc), PortCharacterStat(cc, PORT_STAT_SPEED), PortCharacterStat(cc, PORT_STAT_SHOOTING),
                PortCharacterStat(cc, PORT_STAT_PASSING), PortCharacterStat(cc, PORT_STAT_SKILL), PortCharacterStat(cc, PORT_STAT_STRENGTH),
                (int)s.mNumGoalsFor, (int)s.mNumGoalsOneTimers, (int)s.mNumShootToScoreGoals, (int)s.mNumSTSAttempts, c.shots, c.firstTime,
                (int)s.mNumShotsOnGoal, (double)(c.chanceBefore / 100.0f), (double)(c.chanceAfter / 100.0f), (int)s.mNumAssists,
                (int)s.mNumPassesMade, c.passes, c.lobs, (int)s.mNumPassesReceived, (int)s.mNumPassesIntercepted, (int)s.mNumPerfectPasses,
                (double)s.mBallPossessionTime / 100.0, (int)s.mNumSteals, (int)s.mNumHitsMade, c.dekes, c.dekeBoosts, c.triesHit, c.triesSlide,
                c.landedHit, c.landedSlide, c.landedOnBall, c.landedHit + c.landedSlide, c.tacklesShrugged, c.knockedDown, c.shrugs, c.tacklesDodged, c.dodges,
                (int)s.mNumFouls, (int)s.mNumPowerupsUsed, (int)s.mNumPowerupsHit, c.saves, c.catches, (double)c.distance,
                (double)c.timeIn[0], (double)c.timeIn[1], (double)c.timeIn[2], (double)c.ballIn[0], (double)c.ballIn[1], (double)c.ballIn[2],
                (double)c.sumForward / seen, (double)c.sumAcross / seen, (double)c.down);
        }
    }
    write_line("[report] end n=%d\n", s_matches + 1);
    if (!s_history)
        fflush(stderr);
}

} // namespace

int PortMatchSkipDraw(void)
{
    if (!s_inMatch || s_reported)
        return 0;
    static const char* backend = getenv("STRIKERS_BACKEND");
    static const bool fast = env_int("STRIKERS_MATCH_FAST", 0) == 1 && backend && strcmp(backend, "null") == 0
        && PortBenchWantsDemo() && PortFixedTimestep();
    return fast && !PortOnlineActive();
}

const matchlab::ChallengeReport& PortMatchChallenges() { return s_challenges; }

void PortMatchReportCancel(void)
{
    close_history(false);
    s_inMatch = false;
}

int PortMatchHighlightTime()
{
    if (!g_pGame || !g_pGame->m_pGameClock)
        return -1;
    // The recording writes t and e separately to two decimals. Match its
    // rounding at the edge of a challenge window, even during slow motion.
    return (int)nearbyint((double)game_clock() * 100) + (int)nearbyint((double)s_extra * 100);
}

const char* PortMatchHighlightId()
{
    return s_highlightId;
}

void PortMatchReportBegin(void)
{
    PortMatchReportCancel();
    s_challenges = {};
    s_highlightId[0] = 0;
    if (limit() < 0 && !getenv("STRIKERS_MATCH_REPORT"))
        start_history();
    memset(s_counts, 0, sizeof s_counts);
    memset(&s_shot, 0, sizeof s_shot);
    s_lastClock = -1.0f;
    s_lastTrack = -1.0f;
    s_extra = 0.0f;
    s_holder = NULL;
    s_free = false;
    s_freeSince = 0.0f;
    s_inMatch = s_history || limit() >= 0;
    if (s_inMatch)
    {
        const StatsTracker* stats = nlSingleton<StatsTracker>::s_pInstance;
        if (stats)
            memcpy(s_atKickoff, stats->mCurrentPlayerStats, sizeof s_atKickoff);
        else
            memset(s_atKickoff, 0, sizeof s_atKickoff);
    }
    s_reported = false;
}

void PortMatchReportOnlineEnd(unsigned int tick, unsigned long long hash)
{
    if (!s_onlineText)
        return;
    const OnlineState& state = *PortOnlineGetState();
    bool complete = live() && state.matchSerial == s_serial && !state.desyncCount && !state.desync;
    for (int i = 0; i < 4; ++i)
        if (s_humans & (1 << i))
        {
            const int kind = PortOnlineSlotKind(i);
            if (kind != ONLINE_SLOT_LOCAL && kind != ONLINE_SLOT_REMOTE)
                complete = false;
        }
    if (!complete)
    {
        PortMatchReportCancel();
        return;
    }
    write_line("[confirmed] tick=%u hash=h%016llx\n", tick, hash);
    report(g_pGame, false);
    close_history(true);
    s_reported = true;
    ++s_matches;
}

void PortMatchReportUpdate(void)
{
    if (!live())
        return;

    follow_ball();
    measure();
    if (s_history)
        s_challenges.filmTime = g_pGame->IsGameplayOrOvertime() ? PortMatchHighlightTime() : -1;

    if (s_onlineText)
        return; // The game can still roll back until online_end.
    const bool over = g_pGame->GetGameState() == GS_END_GAME;
    const bool capped = !s_history && !over && g_pGame->m_pGameClock->m_fTimer > g_pGame->m_fGameDuration + overtime_cap();
    if (!over && !capped)
        return;

    report(g_pGame, capped);
    close_history(true);
    s_reported = true;
    s_matches++;
    if (limit() > 0 && s_matches >= limit())
        PortRequestQuit();
}

void PortMatchDemoRules(int* skill, int* seconds, int* items, int* superStrikes, int* bowser)
{
    const int wantSkill = env_int("STRIKERS_DEMO_SKILL", -1);
    if (wantSkill >= 0 && wantSkill <= 4)
        *skill = wantSkill;
    const int wantSeconds = env_int("STRIKERS_DEMO_SECONDS", -1);
    if (wantSeconds > 0)
        *seconds = wantSeconds;
    const int wantItems = env_int("STRIKERS_DEMO_ITEMS", -1);
    if (wantItems >= 0)
        *items = wantItems != 0;
    const int wantSuper = env_int("STRIKERS_DEMO_SUPER_STRIKES", -1);
    if (wantSuper >= 0)
        *superStrikes = wantSuper != 0;
    const int wantBowser = env_int("STRIKERS_DEMO_BOWSER", -1);
    if (wantBowser >= 0)
        *bowser = wantBowser != 0;
}

void PortMatchReportEvent(unsigned long id, void* data)
{
    if (!s_inMatch || !live())
        return;

    switch (id)
    {
    case 0x14:  // the ball leaves a shooter's foot
    {
        ShotAtGoalData* shot = data_as<ShotAtGoalData>(data, 0x14A);
        if (shot == NULL || shot->pShooter == NULL)
            break;
        const cPlayer* shooter = shot->pShooter;
        const bool known = s_shot.shooter == shooter && game_clock() - s_shot.clock < 1.5f;
        float power = -1.0f;
        int super = 0;
        if (shooter->m_eClassType == FIELDER)
        {
            const cFielder* fielder = (const cFielder*)shooter;
            if (fielder->m_pShotMeter != NULL)
                power = fielder->m_pShotMeter->m_fSpeedValue;
            super = fielder->m_eActionState == ACTION_SHOOT_TO_SCORE ? 1 : 0;
        }
        play("shot", shooter, "chance=%.3f chance0=%.3f first=%d power=%.2f super=%d ty=%.1f tz=%.1f chip=%d", known ? s_shot.after / 100.0 : -1.0,
             known ? s_shot.before / 100.0 : -1.0, known ? s_shot.firstTime : 0, (double)power, super, (double)g_pBall->m_v3ShotTarget.y,
             (double)g_pBall->m_v3ShotTarget.z, known ? s_shot.chip : 0);
        s_shot.shooter = NULL;
        break;
    }
    case 0x40:  // a Super Strike is tried
    {
        ShotAtGoalData* shot = data_as<ShotAtGoalData>(data, 0x14A);
        if (shot != NULL && shot->pShooter != NULL)
            play("super", shot->pShooter, NULL);
        break;
    }
    case 0xD:  // somebody gets the ball
    {
        ReceiveBallData* got = data_as<ReceiveBallData>(data, 0x121);
        if (got == NULL || got->pReceiver == NULL)
            break;
        play("got", got->pReceiver, "how=%s",
             got->eResult == RECEIVEBALL_PASS_COMPLETE ? "pass" : got->eResult == RECEIVEBALL_PASS_INTERCEPT ? "intercept" : "loose");
        break;
    }
    case 0x45:  // a pass is marked perfect
    {
        // The event's passer is whoever had the ball before the passer, so it names the receiver:
        // the pass it belongs to is the [play] pass line just before it.
        PassBallData* pass = data_as<PassBallData>(data, 0x131);
        if (pass != NULL && pass->pTarget != NULL)
            play("perfect", pass->pTarget, NULL);
        break;
    }
    case 0xF:   // a goalie stops a shot
    case 0x11:  // a goalie holds the ball
    {
        GoalieSaveData* save = data_as<GoalieSaveData>(data, 0x13C);
        if (save == NULL || save->pGoalie == NULL)
            break;
        if (Counts* c = counts_of(save->pGoalie))
            (id == 0xF ? c->saves : c->catches)++;
        int fromSide, fromSlot;
        where(save->pShooter, &fromSide, &fromSlot);
        play(id == 0xF ? "save" : "catch", save->pGoalie, "from_s=%d from_p=%d bx=%.1f by=%.1f", fromSide, fromSlot,
             (double)g_pBall->m_v3Position.x, (double)g_pBall->m_v3Position.y);
        break;
    }
    case 5:  // a goal
    {
        GoalScoredData* goal = data_as<GoalScoredData>(data, GoalScoredData::ID);
        if (goal == NULL)
            break;
        int scorerSide, scorerSlot, assistSide, assistSlot;
        where(goal->pScorer, &scorerSide, &scorerSlot);
        where(goal->pAssister, &assistSide, &assistSlot);
        if (s_history)
            s_challenges.progress.goal(goal->uTeamIndex, scorerSide, scorerSlot, assistSlot,
                                       goal->uNumGoalsScored, PortMatchHighlightTime(), PortSimTick());
        play("goal", goal->pScorer, "for=%d by_s=%d by_p=%d assist_p=%d type=%d worth=%d ox=%.1f oy=%.1f", (int)goal->uTeamIndex, scorerSide,
             scorerSlot, assistSlot, (int)goal->uGoalType, (int)goal->uNumGoalsScored, (double)goal->v3ShotPosition.x,
             (double)goal->v3ShotPosition.y);
        break;
    }
    case 0x2E:  // the ball hits the goal frame
        play("post", NULL, NULL);
        break;
    case 0x19:  // a slide wins the ball
    {
        PlayerAttackData* attack = data_as<PlayerAttackData>(data, 0x19a);
        if (attack != NULL && attack->pAttacker != NULL)
            play("steal", attack->pAttacker, NULL);
        break;
    }
    case 0x3D:  // a foul: hitting a player who has not got the ball
    {
        PenaltyData* penalty = data_as<PenaltyData>(data, 0x152);
        if (penalty == NULL || penalty->pFouler == NULL)
            break;
        int onSide, onSlot;
        where(penalty->pFoulee, &onSide, &onSlot);
        play("foul", penalty->pFouler, "on_s=%d on_p=%d", onSide, onSlot);
        break;
    }
    default:
        break;
    }
}

void PortMatchReportShot(const void* shooter, float chanceBefore, float chanceAfter, int firstTime, int chip)
{
    Counts* c = counts_of(shooter);
    if (c == NULL)
        return;
    c->shots++;
    c->firstTime += firstTime ? 1 : 0;
    c->chanceBefore += chanceBefore;
    c->chanceAfter += chanceAfter;

    if (live())
    {
        s_shot.shooter = shooter;
        s_shot.before = chanceBefore;
        s_shot.after = chanceAfter;
        s_shot.firstTime = firstTime ? 1 : 0;
        s_shot.chip = chip ? 1 : 0;
        s_shot.clock = game_clock();
    }
}

void PortMatchReportClearance(const void* kicker)
{
    if (s_inMatch)
        play("clear", kicker, NULL);
}

void PortMatchReportPass(const void* passer, const void* target, int lob, int volley)
{
    Counts* c = counts_of(passer);
    if (c == NULL)
        return;
    c->passes++;
    c->lobs += lob ? 1 : 0;

    int toSide, toSlot;
    float tx = 0.0f, ty = 0.0f;
    if (where(target, &toSide, &toSlot))
    {
        tx = ((const cPlayer*)target)->m_v3Position.x;
        ty = ((const cPlayer*)target)->m_v3Position.y;
    }
    play("pass", passer, "to_p=%d tx=%.1f ty=%.1f lob=%d volley=%d", toSlot, (double)tx, (double)ty, lob ? 1 : 0, volley ? 1 : 0);
}

void PortMatchReportTackleTry(const void* tackler, const void* target, int slide)
{
    Counts* c = counts_of(tackler);
    if (c == NULL)
        return;
    (slide ? c->triesSlide : c->triesHit)++;
    int side, slot;
    if (s_history && where(tackler, &side, &slot))
        s_challenges.progress.team[side].attempt(slot, PortMatchHighlightTime(), PortSimTick());

    int onSide, onSlot;
    where(target, &onSide, &onSlot);
    const bool onBall = on_the_ball(target);
    play("try", tackler, "how=%s on_s=%d on_p=%d ball=%d", slide ? "slide" : "hit", onSide, onSlot, onBall ? 1 : 0);
}

void PortMatchReportShrug(const void* tackler, const void* carrier, int dodged)
{
    if (Counts* c = counts_of(tackler))
        (dodged ? c->tacklesDodged : c->tacklesShrugged)++;
    if (Counts* c = counts_of(carrier))
        (dodged ? c->dodges : c->shrugs)++;

    int onSide, onSlot;
    if (where(carrier, &onSide, &onSlot))
        play("shrug", tackler, "on_s=%d on_p=%d how=%s", onSide, onSlot, dodged ? "deke" : "ride");
}

void PortMatchReportKnock(const void* attacker, const void* victim, int slide)
{
    const bool onBall = on_the_ball(victim);

    if (Counts* c = counts_of(attacker))
    {
        (slide ? c->landedSlide : c->landedHit)++;
        c->landedOnBall += onBall ? 1 : 0;
        int side, slot, other, target;
        if (s_history && where(attacker, &side, &slot) && where(victim, &other, &target) && other != side)
        {
            auto& team = s_challenges.progress.team[side];
            ++team.players[slot].tackles;
            team.check(PortSimTick());
        }
    }
    if (Counts* c = counts_of(victim))
        c->knockedDown++;

    int onSide, onSlot;
    if (where(victim, &onSide, &onSlot))
        play("floor", attacker, "how=%s on_s=%d on_p=%d ball=%d vx=%.1f vy=%.1f", slide ? "slide" : "hit", onSide, onSlot, onBall ? 1 : 0,
             (double)((const cPlayer*)victim)->m_v3Position.x, (double)((const cPlayer*)victim)->m_v3Position.y);
}

void PortMatchReportDeke(const void* player)
{
    Counts* c = counts_of(player);
    if (c == NULL)
        return;
    c->dekes++;
    play("deke", player, NULL);
}

void PortMatchReportWindup(const void* player)
{
    if (counts_of(player) == NULL)
        return;
    play("windup", player, NULL);
}

void PortMatchReportDekeBoost(const void* player)
{
    Counts* c = counts_of(player);
    if (c == NULL)
        return;
    c->dekeBoosts++;
    int side, slot;
    if (s_history && where(player, &side, &slot))
    {
        auto& team = s_challenges.progress.team[side];
        ++team.players[slot].boosts;
        team.check(PortSimTick());
    }
    play("boost", player, NULL);
}
