// Character roles. A sidekick takes its captain's aggression, deking, passing and shot and pass
// speeds at every kick-off (cTeam's reset), so a sidekick's role is made of what it keeps: how it
// moves, its shooting rating, its size and its items.

#include "port/character_roles.h"

#include "port/online.h"

#include "Game/Character.h"
#include "Game/CharacterTweaks.h"

#include <stdlib.h>
#include <string.h>

namespace {

struct Role
{
    const char* name;

    // Multipliers.
    float run;        // running, with and without the ball
    float turbo;      // sprinting
    float turn;       // how quickly a run changes direction
    float strafe;     // sidestepping
    float withBall;   // further scale on speed while carrying the ball
    float shot;       // shot and chip speed
    float pass;       // top pass speed
    float body;       // collision width
    float shells;     // red and green shells
    float nasty;      // spiny and freeze shells, Bob-ombs
    float big;        // giant items

    // Added to a 0 to 1 rating.
    float aggression;
    float shooting;
    float passing;
    float deking;
};

// Indexed by eCharacterClass.
const Role kRoles[NUM_FIELDER_CLASSES] = {
    //                 run    turbo  turn   strafe ball   shot   pass   body   shells nasty  big     aggr    shoot   pass    deke
    /* BIRDO      */ { "enforcer",
                       1.00f, 1.00f, 0.93f, 1.00f, 1.00f, 1.00f, 1.00f, 1.15f, 1.00f, 1.00f, 1.40f,  0.00f,  0.05f,  0.00f,  0.00f },
    /* DAISY      */ { "counter-attacker",
                       1.00f, 1.07f, 1.00f, 1.00f, 1.00f, 1.00f, 0.93f, 1.00f, 1.00f, 1.00f, 1.00f,  0.00f,  0.00f, -0.05f,  0.00f },
    /* DONKEYKONG */ { "cannon",
                       0.92f, 0.92f, 0.90f, 1.00f, 1.00f, 1.15f, 1.00f, 1.20f, 1.00f, 1.00f, 1.00f,  0.00f,  0.05f,  0.00f,  0.00f },
    /* HAMMERBROS */ { "striker",
                       0.94f, 0.94f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f,  0.00f,  0.15f,  0.00f,  0.00f },
    /* KOOPA      */ { "shell specialist",
                       1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.50f, 1.00f, 1.00f,  0.00f,  0.00f,  0.00f,  0.00f },
    /* LUIGI      */ { "dribbler",
                       1.00f, 1.00f, 1.08f, 1.00f, 1.06f, 0.94f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f,  0.00f,  0.00f,  0.00f,  0.15f },
    /* MARIO      */ { "all-rounder",
                       1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f,  0.00f,  0.00f,  0.00f,  0.00f },
    /* PEACH      */ { "playmaker",
                       1.00f, 1.00f, 1.08f, 1.00f, 1.00f, 0.93f, 1.12f, 0.92f, 1.00f, 1.00f, 1.00f,  0.00f,  0.00f,  0.15f,  0.00f },
    /* TOAD       */ { "runner",
                       1.08f, 1.08f, 1.10f, 1.00f, 1.00f, 1.00f, 1.00f, 0.85f, 1.00f, 1.00f, 1.00f,  0.00f, -0.15f,  0.00f,  0.00f },
    /* WALUIGI    */ { "trickster",
                       1.00f, 1.00f, 1.00f, 1.12f, 1.00f, 0.94f, 1.00f, 1.00f, 1.00f, 1.40f, 1.00f,  0.00f,  0.00f,  0.00f,  0.20f },
    /* WARIO      */ { "bruiser",
                       0.94f, 0.94f, 0.92f, 1.00f, 1.00f, 1.00f, 1.00f, 1.15f, 1.00f, 1.00f, 1.50f,  0.20f,  0.00f,  0.00f,  0.00f },
    /* YOSHI      */ { "sprinter",
                       1.07f, 1.07f, 1.00f, 1.00f, 1.00f, 1.00f, 0.93f, 0.93f, 1.00f, 1.00f, 1.00f,  0.00f,  0.00f, -0.10f,  0.00f },
    // The Super Team is the cup's reward and stays as the disc has it.
    /* MYSTERY    */ { "",
                       1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f, 1.00f,  0.00f,  0.00f,  0.00f,  0.00f },
};

bool has_role(int cc) { return cc >= 0 && cc < NUM_FIELDER_CLASSES && kRoles[cc].name[0] != '\0'; }

float rating(float value)
{
    if (value < 0.0f)
        return 0.0f;
    return value > 1.0f ? 1.0f : value;
}

int scaled(int chance, float scale) { return (int)((float)chance * scale + 0.5f); }

} // namespace

int PortCharacterRolesEnabled(void)
{
    if (PortOnlineActive())
        return 0;
    const char* value = getenv("STRIKERS_CHARACTER_ROLES");
    return value == NULL || strcmp(value, "0") != 0;
}

const char* PortCharacterRoleName(int characterClass)
{
    return has_role(characterClass) ? kRoles[characterClass].name : "";
}

void PortCharacterRoleApply(FielderTweaks* t, int characterClass)
{
    if (t == NULL || !has_role(characterClass) || !PortCharacterRolesEnabled())
        return;

    const Role& r = kRoles[characterClass];

    t->fRunningSpeed *= r.run;
    t->fRunningBackwardsSpeed *= r.run;
    t->fRunningWBSpeed *= r.run * r.withBall;
    t->fRunningTurboSpeed *= r.turbo;
    t->fRunningWBTurboSpeedLevel1 *= r.turbo * r.withBall;
    t->fRunningWBTurboSpeedLevel2 *= r.turbo * r.withBall;
    t->fRunningWBTurboSpeedLevel3 *= r.turbo * r.withBall;

    t->fRunningDirectionSeekSpeed *= r.turn;
    t->fRunningTurboDirectionSeekSpeed *= r.turn;
    t->fRunningWBDirectionSeekSpeed *= r.turn;
    t->fRunningWBTurboDirectionSeekSpeed *= r.turn;
    t->fRunningStrafeDirectionSeekSpeed *= r.turn;
    t->fRunningStrafeSpeed *= r.strafe;

    t->fShotMinSpeed *= r.shot;
    t->fShotMaxSpeed *= r.shot;
    t->fShotChipMinSpeed *= r.shot;
    t->fShotChipMaxSpeed *= r.shot;
    t->fPassGroundSpeedMax *= r.pass;
    t->fPassVolleySpeedMax *= r.pass;

    t->fPhysCapsuleRadius *= r.body;

    t->nChanceForRedShell = scaled(t->nChanceForRedShell, r.shells);
    t->nChanceForGreenShell = scaled(t->nChanceForGreenShell, r.shells);
    t->nChanceForSpinyShell = scaled(t->nChanceForSpinyShell, r.nasty);
    t->nChanceForFreezeShell = scaled(t->nChanceForFreezeShell, r.nasty);
    t->nChanceForBoBomb = scaled(t->nChanceForBoBomb, r.nasty);
    t->fChanceForBig *= r.big;

    t->fAggression = rating(t->fAggression + r.aggression);
    t->fShooting = rating(t->fShooting + r.shooting);
    t->fPassing = rating(t->fPassing + r.passing);
    t->fDekeing = rating(t->fDekeing + r.deking);
}
