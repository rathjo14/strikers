// Goalie types. Each is a set of multipliers over what goalie.ini loaded, so a type stays relative
// to the disc's own tuning in every region.

#include "port/goalie_types.h"

#include "port/online.h"

#include "Game/CharacterTweaks.h"

#include <stdlib.h>
#include <string.h>

namespace {

struct GoalieType
{
    const char* name;

    // The chance a regular shot beats the goalie.
    float beaten;

    // Catching, as opposed to deflecting the ball back into play.
    float catchMaxSpeed;      // the hardest shot that is still caught
    float catchEnergy;        // the energy below which nothing is caught
    float catchReach;         // how near a hand has to be to the ball

    // Fatigue.
    float fatigueCost;        // energy each save takes
    float fatigueRecover;     // energy regained per second
    float getupSpeed;         // getting up when tired

    // Coming off the line.
    float pounceRange;        // diving at a ball carrier's feet
    float looseBallRange;     // reacting to a loose ball being shot
    float interceptReach;     // cutting out passes
    float lobStumble;         // stumbling under a chip shot that is going in

    // Super Strikes.
    float strikeStun;         // time stunned by one
    float strikeFatigue;      // energy one takes
    float strikeRushRange;    // how far out a charging striker is rushed
    float strikeRushChance;   // how readily

    // Distribution.
    float kickSpeed;
    float kickFromDistance;   // the distance from which a kick replaces a throw
    float holdTime;           // how long the ball is held
};

// One row per PORT_GOALIE_*, in the enum's order.
const GoalieType kTypes[PORT_GOALIE_TYPE_COUNT] = {
    //             beaten  catch: speed energy reach  fatigue: cost recover getup
    //             off the line: pounce loose intercept stumble
    //             strikes: stun fatigue range chance   kick: speed distance hold
    { "standard",  1.00f,  1.00f, 1.00f, 1.00f,  1.00f, 1.00f, 1.00f,
                   1.00f, 1.00f, 1.00f, 1.00f,
                   1.00f, 1.00f, 1.00f, 1.00f,   1.00f, 1.00f, 1.00f },
    // Holds on to what it stops and is beaten less often, but tires and is slow back to its feet.
    { "wall",      0.85f,  1.30f, 0.80f, 1.15f,  1.40f, 0.75f, 0.80f,
                   1.00f, 1.00f, 1.00f, 1.00f,
                   1.00f, 1.00f, 1.00f, 1.00f,   1.00f, 1.00f, 1.00f },
    // Quick and hard to chip, but parries where the others catch: more rebounds.
    { "acrobat",   0.90f,  0.60f, 1.20f, 0.85f,  0.90f, 1.10f, 1.25f,
                   1.00f, 1.15f, 1.00f, 0.60f,
                   1.00f, 1.00f, 1.00f, 1.00f,   1.00f, 1.00f, 1.00f },
    // Comes out for everything, which leaves it under more lobs.
    { "sweeper",   1.05f,  1.00f, 1.00f, 1.00f,  1.00f, 1.00f, 1.00f,
                   1.60f, 1.30f, 1.40f, 1.60f,
                   1.00f, 1.00f, 1.25f, 1.50f,   1.00f, 1.00f, 1.00f },
    // Shrugs off Super Strikes and never tires, and stays at home.
    { "ironclad",  1.05f,  1.00f, 1.00f, 0.90f,  0.80f, 1.30f, 1.00f,
                   0.60f, 1.00f, 0.70f, 1.00f,
                   0.50f, 0.50f, 1.00f, 1.00f,   1.00f, 1.00f, 1.00f },
    // An ordinary shot-stopper that starts attacks: long, fast, early kicks.
    { "launcher",  1.00f,  1.00f, 1.00f, 1.00f,  1.00f, 1.00f, 1.00f,
                   1.00f, 1.00f, 1.00f, 1.00f,
                   1.00f, 1.00f, 1.00f, 1.00f,   1.25f, 0.70f, 0.60f },
};

int s_active[2] = { PORT_GOALIE_STANDARD, PORT_GOALIE_STANDARD };

// -1 until strikers.ini has been asked.
int s_chosen[2] = { -1, -1 };

const unsigned kLabelMax = 32;
unsigned short s_labels[PORT_GOALIE_TYPE_COUNT][kLabelMax];
bool s_labelsBuilt = false;

bool same_name(const char* a, const char* b)
{
    for (; *a != '\0' && *b != '\0'; a++, b++)
    {
        char ca = *a;
        char cb = *b;
        if (ca >= 'A' && ca <= 'Z')
            ca = (char)(ca - 'A' + 'a');
        if (cb >= 'A' && cb <= 'Z')
            cb = (char)(cb - 'A' + 'a');
        if (ca != cb)
            return false;
    }
    return *a == *b;
}

bool valid(int type) { return type >= 0 && type < PORT_GOALIE_TYPE_COUNT; }

float chance(float value) { return value > 1.0f ? 1.0f : value; }

float larger(float a, float b) { return a >= b ? a : b; }

} // namespace

static int type_from_config(int side)
{
    const char* name = getenv(side == 0 ? "STRIKERS_GOALIE_HOME" : "STRIKERS_GOALIE_AWAY");
    if (name == NULL)
        return PORT_GOALIE_STANDARD;

    for (int i = 0; i < PORT_GOALIE_TYPE_COUNT; i++)
    {
        if (same_name(name, kTypes[i].name))
            return i;
    }
    return PORT_GOALIE_STANDARD;
}

int PortGoalieTypeChosen(int side)
{
    if (PortOnlineActive() || (side != 0 && side != 1))
        return PORT_GOALIE_STANDARD;

    if (s_chosen[side] < 0)
        s_chosen[side] = type_from_config(side);
    return s_chosen[side];
}

void PortGoalieTypeSetChosen(int side, int type)
{
    if (side == 0 || side == 1)
        s_chosen[side] = valid(type) ? type : PORT_GOALIE_STANDARD;
}

int PortGoalieTypeCycle(int side)
{
    const int next = (PortGoalieTypeChosen(side) + 1) % PORT_GOALIE_TYPE_COUNT;
    PortGoalieTypeSetChosen(side, next);
    return PortGoalieTypeChosen(side);
}

const unsigned short* PortGoalieTypeLabel(int type)
{
    if (!s_labelsBuilt)
    {
        // Capitals only: every front-end font has them.
        static const char suffix[] = " GOALIE";
        for (int i = 0; i < PORT_GOALIE_TYPE_COUNT; i++)
        {
            unsigned n = 0;
            for (const char* c = kTypes[i].name; *c != '\0' && n + 1 < kLabelMax; c++)
                s_labels[i][n++] = (unsigned short)((*c >= 'a' && *c <= 'z') ? *c - 'a' + 'A' : *c);
            for (const char* c = suffix; *c != '\0' && n + 1 < kLabelMax; c++)
                s_labels[i][n++] = (unsigned short)*c;
            s_labels[i][n] = 0;
        }
        s_labelsBuilt = true;
    }
    return s_labels[valid(type) ? type : PORT_GOALIE_STANDARD];
}

void PortGoalieTypeSetActive(int side, int type)
{
    if (side == 0 || side == 1)
        s_active[side] = valid(type) ? type : PORT_GOALIE_STANDARD;
}

int PortGoalieTypeActive(int side)
{
    return (side == 0 || side == 1) ? s_active[side] : PORT_GOALIE_STANDARD;
}

const char* PortGoalieTypeName(int type)
{
    return kTypes[valid(type) ? type : PORT_GOALIE_STANDARD].name;
}

float PortGoalieBeatenScale(int side)
{
    return kTypes[PortGoalieTypeActive(side)].beaten;
}

void PortGoalieTypeApply(GoalieTweaks* t, int type)
{
    // The standard type leaves every value bit for bit as loaded.
    if (t == NULL || !valid(type) || type == PORT_GOALIE_STANDARD)
        return;

    const GoalieType& g = kTypes[type];

    t->fCatchSaveMaxSpeed *= g.catchMaxSpeed;
    t->fFatigueCatchThreshold *= g.catchEnergy;
    t->fSaveCatchTolerance *= g.catchReach;

    t->fShotFatigueDefault *= g.fatigueCost;
    t->fShotFatigueStandCatch *= g.fatigueCost;
    t->fShotFatigueDiveCatch *= g.fatigueCost;
    t->fShotFatigueStandDeflect *= g.fatigueCost;
    t->fShotFatigueDiveDeflect *= g.fatigueCost;
    t->fShotFatigueStandPunch *= g.fatigueCost;
    t->fShotFatigueLegSave *= g.fatigueCost;
    t->fFatigueRecoverRate *= g.fatigueRecover;
    t->fGetupSpeedLow = chance(t->fGetupSpeedLow * g.getupSpeed);

    t->fPounceRange *= g.pounceRange;
    t->fLooseBallShotDistance *= g.looseBallRange;
    t->fInterceptSaveTolerance *= g.interceptReach;
    t->fLobShotStumbleChance = chance(t->fLobShotStumbleChance * g.lobStumble);

    t->fGoalieStunTimeMin *= g.strikeStun;
    t->fGoalieStunTimeMax *= g.strikeStun;
    t->fShotFatigueSTSSave *= g.strikeFatigue;
    t->fShotFatigueSTSStun *= g.strikeFatigue;
    t->fSTSAttackMaxDistance *= g.strikeRushRange;
    t->fSTSAttackChancePerFrame = chance(t->fSTSAttackChancePerFrame * g.strikeRushChance);

    t->fKickVelocityMin *= g.kickSpeed;
    t->fKickVelocityMax *= g.kickSpeed;
    t->fKickDistanceMin *= g.kickFromDistance;
    t->fGoalieBallTime *= g.holdTime;

    // GoalieTweaks::Init derives this from the nine costs, so it follows them.
    float most = larger(t->fShotFatigueDefault, t->fShotFatigueStandCatch);
    most = larger(most, t->fShotFatigueDiveCatch);
    most = larger(most, t->fShotFatigueStandDeflect);
    most = larger(most, t->fShotFatigueDiveDeflect);
    most = larger(most, t->fShotFatigueStandPunch);
    most = larger(most, t->fShotFatigueLegSave);
    most = larger(most, t->fShotFatigueSTSSave);
    most = larger(most, t->fShotFatigueSTSStun);
    t->fShotFatigueMax = most;
}
