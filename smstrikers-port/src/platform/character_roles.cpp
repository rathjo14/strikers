// Character roles: five stats a character, and what each point of one is worth.
//
// Only what a player holding the pad can feel is scaled by much: speeds, turning, acceleration, how
// hard the ball is hit, how often a shot goes in, who stays on their feet. The 0 to 1 ratings follow
// the stats too, but those only steer a fielder the computer is controlling.

#include "port/character_roles.h"

#include "port/match_report.h"
#include "port/online.h"
#include "port/lockstep.h"
#include "port/rollback.h"

#include "Game/Character.h"
#include "Game/CharacterTweaks.h"
#include "NL/nlMath.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

namespace {

struct Role
{
    const char* name;

    // 1 to 5, adding up to 15.
    int stat[PORT_STAT_COUNT];

    // Multipliers on item chances, outside the fifteen points.
    float shells;     // red and green shells
    float nasty;      // spiny and freeze shells, Bob-ombs
    float big;        // giant items
};

// Indexed by eCharacterClass.
const Role kRoles[NUM_FIELDER_CLASSES] = {
    //                                       speed shoot pass skill strength   shells nasty  big
    /* BIRDO      */ { "enforcer",         { 2,    3,    3,   2,    5 },       1.00f, 1.00f, 1.40f },
    /* DAISY      */ { "counter-attacker", { 4,    4,    2,   3,    2 },       1.00f, 1.00f, 1.00f },
    /* DONKEYKONG */ { "cannon",           { 1,    5,    3,   1,    5 },       1.00f, 1.00f, 1.00f },
    /* HAMMERBROS */ { "striker",          { 2,    5,    2,   2,    4 },       1.00f, 1.00f, 1.00f },
    /* KOOPA      */ { "shell specialist", { 3,    3,    3,   3,    3 },       1.50f, 1.00f, 1.00f },
    /* LUIGI      */ { "dribbler",         { 3,    2,    3,   5,    2 },       1.00f, 1.00f, 1.00f },
    /* MARIO      */ { "all-rounder",      { 3,    3,    3,   3,    3 },       1.00f, 1.00f, 1.00f },
    /* PEACH      */ { "playmaker",        { 3,    2,    5,   4,    1 },       1.00f, 1.00f, 1.00f },
    /* TOAD       */ { "runner",           { 5,    2,    3,   4,    1 },       1.00f, 1.00f, 1.00f },
    /* WALUIGI    */ { "trickster",        { 3,    4,    2,   4,    2 },       1.00f, 1.40f, 1.00f },
    /* WARIO      */ { "bruiser",          { 2,    3,    3,   2,    5 },       1.00f, 1.00f, 1.50f },
    /* YOSHI      */ { "sprinter",         { 5,    2,    3,   3,    2 },       1.00f, 1.00f, 1.00f },
    // The Super Team is the cup's reward and stays as the disc has it.
    /* MYSTERY    */ { "",                 { 3,    3,    3,   3,    3 },       1.00f, 1.00f, 1.00f },
};

// What one point of a stat is worth. First guesses, to be tuned by playing.
const float kSpeedStep = 0.06f;            // Speed: every running and sprinting speed
const float kShotSpeedStep = 0.06f;        // Shooting: shot and chip speed
const float kFinishStep = 0.25f;           // Shooting: the chance a shot beats the goalie (0.10 until 2026-12-14)
const float kPassSpeedStep = 0.08f;        // Passing: pass speed
const float kAssistStep = 0.25f;           // Passing: that chance again, for a first-time shot from the pass (0.10 until 2026-12-14)
const float kPerfectStep = 0.06f;          // Passing: off how open a receiver must be for a perfect pass (the disc asks 0.72; 0.04 a point in the third version)
const float kTurnStep = 0.10f;             // Skill: how quickly a run changes direction
const float kAccelStep = 0.10f;            // Skill: acceleration
const float kStrafeStep = 0.06f;           // Skill: sidestep speed
const float kCarryStep = 0.03f;            // Skill: further speed while carrying the ball
const float kDodgeStep = 0.20f;            // Skill: off a tackle's chance during a deke, a point the deker is the more skilful
const float kBurstStep = 0.30f;            // Skill: the length of the burst of speed after a deke that comes off
const float kBurstOddsStep = 0.10f;        // Skill: how often a computer-controlled deker takes that burst (the disc: half the time)
const float kBodyStep = 0.06f;             // Strength: collision width
const float kShrugStep = 0.15f;            // Strength: off a tackle's chance, a point the carrier is stronger
const float kTackleLeast = 0.40f;          // and the least chance a tackle ever has, Strength and Skill together
const float kWindupShrugStep = 0.25f;      // Strength: the same on a carrier winding up a shot, who is planted (fifth version)
const float kWindupTackleLeast = 0.25f;    // and the least chance a tackle has on one
const float kNerveStep = 0.10f;            // Strength: onto how hard pressed the computer must be to deke out of a wind-up
const float kKnockStep = 0.10f;            // Strength: knock-back distance and time down, a point the attacker is stronger
const float kSlideReachStep = 0.08f;       // Skill: a slide's speed, so its length, and how far away the computer starts one
const float kLungeReachStep = 0.10f;       // Strength: the length of a body check's lunge (Skill's in the fourth version)
const float kWindupStep = 0.15f;           // Shooting: off the time a shot takes to charge (the disc: 0.66 seconds for everybody)
const float kHoldStep = 0.15f;             // Shooting: onto how sure the computer must be to let a wound-up shot go early, a point above 3
const float kRangeStep = 0.10f;            // Shooting: how much further from goal a shot is still worth what the disc gives it
const float kTimedDekeStep = 0.25f;        // Skill: how often the computer dekes a tackle that is about to arrive, a point above 3

// The sixth version's five, each of which STRIKERS_ROLE_RULES can leave out for a test (see rule()).
const float kLungeReachStep6 = 0.05f;      // 1. Strength: the lunge's step, halved
const float kFoulRise = 1.5f;              // 2. a player floored without the ball gets up this many times as fast
const float kHammerBroLunge = 1.13f;       // 3. Hammer Bro's own lunge, brought up to the others' (2.63 units on the disc; the rest average 2.97)
const float kTargetStep = 0.10f;           // 4. Shooting: on the computer's rating of a pass, a point the receiver shoots better than the passer
const float kTimedDekeStep6 = 0.40f;       // 5. Skill: the timed deke's step; and a tackler a deke has beaten tumbles

// What the computer does with a character, every stat alike: onto the rating its die on the stat's
// moves is made from (a fifth of that counts), and on the confidence it queues those moves with.
const float kChoiceRatingStep = 0.40f;
const float kChoiceStep = 0.10f;
// A pass that would be perfect: how far its confidence is lifted towards certain, and a point of
// the passer's Passing.
const float kPerfectChoice = 0.50f;
const float kPerfectChoiceStep = 0.10f;

// Added to a 0 to 1 rating a point: aggression from Strength, passing from Passing, deking from
// Skill, shooting from Shooting. A captain's shooting rating is 1 on the disc and a sidekick's 0.
const float kRatingStep = 0.10f;
const float kShootingRatingStep = 0.075f;
// Deking moves further, so that the computer dekes with a skilful character and not with a clumsy
// one: the game gives a rating a fifth of the say in what a computer-controlled fielder does next.
const float kDekingRatingStep = 0.25f;

bool fielder(int cc) { return cc >= 0 && cc < NUM_FIELDER_CLASSES; }

bool has_role(int cc) { return fielder(cc) && kRoles[cc].name[0] != '\0'; }

bool in_effect(int cc) { return has_role(cc) && PortCharacterRolesEnabled(); }

// Points above or below the disc's 3.
float points(int cc, int stat) { return in_effect(cc) ? (float)(kRoles[cc].stat[stat] - 3) : 0.0f; }

float scale(int cc, int stat, float step) { return 1.0f + step * points(cc, stat); }

float rating(float value)
{
    if (value < 0.0f)
        return 0.0f;
    return value > 1.0f ? 1.0f : value;
}

int scaled(int chance, float by) { return (int)((float)chance * by + 0.5f); }

// What the kick-off copy takes from a captain, as the disc gave it to that captain.
struct Loaded
{
    bool have;
    float aggression, deking, passing;
    float shotMin, shotMax, chipMin, chipMax;
    float passGroundMin, passGroundMax, passVolleyMin, passVolleyMax;
};

Loaded s_loaded[NUM_FIELDER_CLASSES];

const unsigned kLabelMax = 16;
const char* const kStatNames[PORT_STAT_COUNT] = { "SPEED", "SHOOTING", "PASSING", "SKILL", "STRENGTH" };
unsigned short s_statLabels[PORT_STAT_COUNT][kLabelMax];
bool s_labelsBuilt = false;
const unsigned short kNoLabel[1] = { 0 };

// One tackle attempt a player: who it was rolled against and how it came out.
struct Attempt
{
    const void* tackler;
    const void* carrier;   // NULL until the attempt is rolled against a carrier
    bool lands;
    const void* timed;     // the carrier asked whether it dekes this attempt; NULL until one is
    bool dodged;           // a deke beat it
    bool tumbled;          // and the tackler has been told to tumble for it
};

const int kAttempts = 16;
Attempt s_attempts[kAttempts];
int s_nextAttempt = 0;
// A corrected input can change which tackles started or consumed a random draw.
const bool s_attemptState = (PortSimState(s_attempts, sizeof s_attempts),
                             PortSimState(&s_nextAttempt, sizeof s_nextAttempt), true);

Attempt& attempt_of(const void* tackler)
{
    for (int i = 0; i < kAttempts; i++)
        if (s_attempts[i].tackler == tackler)
            return s_attempts[i];

    Attempt& a = s_attempts[s_nextAttempt];
    s_nextAttempt = (s_nextAttempt + 1) % kAttempts;
    a.tackler = tackler;
    a.carrier = NULL;
    a.lands = true;
    a.timed = NULL;
    a.dodged = false;
    a.tumbled = false;
    return a;
}

// The first class's stat less the second's, -4 to 4. A goalie counts as 3.
int edge(int stat, int cc, int against) { return PortCharacterStat(cc, stat) - PortCharacterStat(against, stat); }

int strength_edge(int cc, int against) { return edge(PORT_STAT_STRENGTH, cc, against); }

// The sixth version's rules, numbered as in the constants above. STRIKERS_ROLE_RULES is a sum of
// 1, 2, 4, 8 and 16 for rules 1 to 5; unset, all five are on. For trying each alone in the match lab.
bool rule(int n)
{
    if (PortSimOnline() || PortOnlineActive())
        return true;
    static int s_rules = -1;
    if (s_rules < 0)
    {
        const char* text = getenv("STRIKERS_ROLE_RULES");
        s_rules = text != NULL ? atoi(text) & 31 : 31;
    }
    return ((s_rules >> (n - 1)) & 1) != 0;
}

bool logging()
{
    static int s_log = -1;
    if (s_log < 0)
        s_log = getenv("STRIKERS_LOG_ROLES") != NULL;
    return s_log != 0;
}

const char* name_of(int cc)
{
    if (!fielder(cc))
        return "goalie";
    return kRoles[cc].name[0] != '\0' ? kRoles[cc].name : "super team";
}

void log_tweaks(const char* when, int cc, const FielderTweaks* t)
{
    fprintf(stderr,
        "[roles] %s %d %s: run %.2f turbo %.2f ball %.2f/%.2f strafe %.2f turn %.0f accel %.2f shot %.1f-%.1f pass %.1f-%.1f"
        " body %.3f | aggr %.2f shoot %.2f pass %.2f deke %.2f\n",
        when, cc, name_of(cc), (double)t->fRunningSpeed, (double)t->fRunningTurboSpeed, (double)t->fRunningWBSpeed,
        (double)t->fRunningWBTurboSpeedLevel2, (double)t->fRunningStrafeSpeed, (double)t->fRunningDirectionSeekSpeed, (double)t->fRunningAccel,
        (double)t->fShotMinSpeed, (double)t->fShotMaxSpeed, (double)t->fPassGroundSpeedMin, (double)t->fPassGroundSpeedMax,
        (double)t->fPhysCapsuleRadius, (double)t->fAggression, (double)t->fShooting, (double)t->fPassing, (double)t->fDekeing);
}

} // namespace

void PortCharacterRolesBeginMatch(void)
{
    memset(s_attempts, 0, sizeof s_attempts);
    s_nextAttempt = 0;
}

int PortCharacterRolesEnabled(void)
{
    // Selection precedes simulation. Keep the rules fixed through rollback and disconnects.
    if (PortSimOnline() || PortOnlineActive())
        return 1;
    const char* value = getenv("STRIKERS_CHARACTER_ROLES");
    return value == NULL || strcmp(value, "0") != 0;
}

const char* PortCharacterRoleName(int characterClass)
{
    return has_role(characterClass) ? kRoles[characterClass].name : "";
}

int PortCharacterStat(int characterClass, int stat)
{
    if (stat < 0 || stat >= PORT_STAT_COUNT || !in_effect(characterClass))
        return 3;
    return kRoles[characterClass].stat[stat];
}

const unsigned short* PortCharacterStatLabel(int stat)
{
    if (!s_labelsBuilt)
    {
        for (int i = 0; i < PORT_STAT_COUNT; i++)
        {
            unsigned n = 0;
            for (const char* c = kStatNames[i]; *c != '\0' && n + 1 < kLabelMax; c++)
                s_statLabels[i][n++] = (unsigned short)*c;
            s_statLabels[i][n] = 0;
        }
        s_labelsBuilt = true;
    }
    return (stat >= 0 && stat < PORT_STAT_COUNT) ? s_statLabels[stat] : kNoLabel;
}

void PortCharacterRoleApply(FielderTweaks* t, int cc)
{
    if (t == NULL || !fielder(cc))
        return;

    // Before anything is scaled, and for every class: a captain without a role still leads
    // sidekicks.
    Loaded& l = s_loaded[cc];
    l.have = true;
    l.aggression = t->fAggression;
    l.deking = t->fDekeing;
    l.passing = t->fPassing;
    l.shotMin = t->fShotMinSpeed;
    l.shotMax = t->fShotMaxSpeed;
    l.chipMin = t->fShotChipMinSpeed;
    l.chipMax = t->fShotChipMaxSpeed;
    l.passGroundMin = t->fPassGroundSpeedMin;
    l.passGroundMax = t->fPassGroundSpeedMax;
    l.passVolleyMin = t->fPassVolleySpeedMin;
    l.passVolleyMax = t->fPassVolleySpeedMax;

    if (logging())
        log_tweaks("disc", cc, t);

    if (!in_effect(cc))
        return;

    const Role& r = kRoles[cc];

    const float speed = scale(cc, PORT_STAT_SPEED, kSpeedStep);
    const float carry = speed * scale(cc, PORT_STAT_SKILL, kCarryStep);
    t->fRunningSpeed *= speed;
    t->fRunningBackwardsSpeed *= speed;
    t->fRunningTurboSpeed *= speed;
    t->fRunningWBSpeed *= carry;
    t->fRunningWBTurboSpeedLevel1 *= carry;
    t->fRunningWBTurboSpeedLevel2 *= carry;
    t->fRunningWBTurboSpeedLevel3 *= carry;

    const float turn = scale(cc, PORT_STAT_SKILL, kTurnStep);
    t->fRunningDirectionSeekSpeed *= turn;
    t->fRunningTurboDirectionSeekSpeed *= turn;
    t->fRunningWBDirectionSeekSpeed *= turn;
    t->fRunningWBTurboDirectionSeekSpeed *= turn;
    t->fRunningStrafeDirectionSeekSpeed *= turn;

    const float accel = scale(cc, PORT_STAT_SKILL, kAccelStep);
    t->fRunningAccel *= accel;
    t->fRunningTurboAccel *= accel;
    t->fRunningWBAccel *= accel;
    t->fRunningWBTurboAccel *= accel;
    t->fRunningStrafeAccel *= accel;
    t->fRunningStrafeSpeed *= scale(cc, PORT_STAT_SKILL, kStrafeStep);

    const float shot = scale(cc, PORT_STAT_SHOOTING, kShotSpeedStep);
    t->fShotMinSpeed *= shot;
    t->fShotMaxSpeed *= shot;
    t->fShotChipMinSpeed *= shot;
    t->fShotChipMaxSpeed *= shot;

    const float pass = scale(cc, PORT_STAT_PASSING, kPassSpeedStep);
    t->fPassGroundSpeedMin *= pass;
    t->fPassGroundSpeedMax *= pass;
    t->fPassVolleySpeedMin *= pass;
    t->fPassVolleySpeedMax *= pass;

    t->fPhysCapsuleRadius *= scale(cc, PORT_STAT_STRENGTH, kBodyStep);

    t->nChanceForRedShell = scaled(t->nChanceForRedShell, r.shells);
    t->nChanceForGreenShell = scaled(t->nChanceForGreenShell, r.shells);
    t->nChanceForSpinyShell = scaled(t->nChanceForSpinyShell, r.nasty);
    t->nChanceForFreezeShell = scaled(t->nChanceForFreezeShell, r.nasty);
    t->nChanceForBoBomb = scaled(t->nChanceForBoBomb, r.nasty);
    t->fChanceForBig *= r.big;

    t->fAggression = rating(t->fAggression + kRatingStep * points(cc, PORT_STAT_STRENGTH));
    t->fShooting = rating(t->fShooting + kShootingRatingStep * points(cc, PORT_STAT_SHOOTING));
    t->fPassing = rating(t->fPassing + kRatingStep * points(cc, PORT_STAT_PASSING));
    t->fDekeing = rating(t->fDekeing + kDekingRatingStep * points(cc, PORT_STAT_SKILL));

    if (logging())
    {
        log_tweaks("role", cc, t);
        fprintf(stderr, "[roles] role %d %s: wind-up x%.2f, range x%.2f, lunge x%.2f, slide x%.2f of the disc's speed\n", cc, name_of(cc),
                (double)PortCharacterWindupTime(1.0f, cc), (double)PortCharacterShotRange(cc), (double)PortCharacterLungeReach(cc),
                (double)(PortCharacterSlideSpeed(cc) * carry));
    }
}

void PortCharacterRoleKickoff(FielderTweaks* t, int sidekickClass, int captainClass)
{
    if (t == NULL || !in_effect(sidekickClass) || !fielder(captainClass) || !s_loaded[captainClass].have)
        return;

    const Loaded& c = s_loaded[captainClass];

    const float shot = scale(sidekickClass, PORT_STAT_SHOOTING, kShotSpeedStep);
    t->fShotMinSpeed = c.shotMin * shot;
    t->fShotMaxSpeed = c.shotMax * shot;
    t->fShotChipMinSpeed = c.chipMin * shot;
    t->fShotChipMaxSpeed = c.chipMax * shot;

    const float pass = scale(sidekickClass, PORT_STAT_PASSING, kPassSpeedStep);
    t->fPassGroundSpeedMin = c.passGroundMin * pass;
    t->fPassGroundSpeedMax = c.passGroundMax * pass;
    t->fPassVolleySpeedMin = c.passVolleyMin * pass;
    t->fPassVolleySpeedMax = c.passVolleyMax * pass;

    t->fAggression = rating(c.aggression + kRatingStep * points(sidekickClass, PORT_STAT_STRENGTH));
    t->fPassing = rating(c.passing + kRatingStep * points(sidekickClass, PORT_STAT_PASSING));
    t->fDekeing = rating(c.deking + kDekingRatingStep * points(sidekickClass, PORT_STAT_SKILL));

    if (logging())
        log_tweaks("kick-off", sidekickClass, t);
}

float PortCharacterShotSpeedScale(int shooterClass) { return scale(shooterClass, PORT_STAT_SHOOTING, kShotSpeedStep); }

float PortCharacterShotChance(float chance, int shooterClass, int supplierClass)
{
    const float finish = scale(shooterClass, PORT_STAT_SHOOTING, kFinishStep);
    const float assist = scale(supplierClass, PORT_STAT_PASSING, kAssistStep);
    const float scaled = chance * finish * assist;

    if (logging())
        fprintf(stderr, "[roles] shot by %s x%.2f, %s%s x%.2f: %.1f%% -> %.1f%%\n", name_of(shooterClass), (double)finish,
                supplierClass >= 0 ? "first-time from " : "not first-time", supplierClass >= 0 ? name_of(supplierClass) : "", (double)assist,
                (double)chance, (double)scaled);
    return scaled;
}

float PortCharacterKnockScale(int attackerClass, int victimClass)
{
    const float knock = 1.0f + kKnockStep * (float)strength_edge(attackerClass, victimClass);
    if (logging())
        fprintf(stderr, "[roles] %s knocks down %s: x%.2f distance and time\n", name_of(attackerClass), name_of(victimClass), (double)knock);
    return knock;
}

float PortCharacterPerfectPassBar(float bar, int passerClass) { return bar - kPerfectStep * points(passerClass, PORT_STAT_PASSING); }

float PortCharacterDekeBurst(float seconds, int dekerClass) { return seconds * scale(dekerClass, PORT_STAT_SKILL, kBurstStep); }

float PortCharacterDekeBurstMiss(float miss, int dekerClass) { return miss - kBurstOddsStep * points(dekerClass, PORT_STAT_SKILL); }

void PortTackleBegins(const void* tackler)
{
    if (tackler == NULL)
        return;
    Attempt& a = attempt_of(tackler);
    a.carrier = NULL;
    a.timed = NULL;
    a.dodged = false;
    a.tumbled = false;
}

int PortTackleTumbles(const void* tackler)
{
    if (tackler == NULL || !rule(5))
        return 0;
    Attempt& a = attempt_of(tackler);
    if (!a.dodged || a.tumbled)
        return 0;
    a.tumbled = true;
    if (logging())
        fprintf(stderr, "[roles] the tackler tumbles: a deke beat the tackle\n");
    return 1;
}

float PortCharacterFoulRise(int victimClass) { return in_effect(victimClass) && rule(2) ? kFoulRise : 1.0f; }

float PortCharacterPassTarget(int passerClass, int targetClass)
{
    if (!rule(4) || !in_effect(passerClass) || !in_effect(targetClass))
        return 1.0f;
    return 1.0f + kTargetStep * (float)edge(PORT_STAT_SHOOTING, targetClass, passerClass);
}

float PortCharacterChoiceRating(int characterClass, int stat)
{
    return stat >= 0 && stat < PORT_STAT_COUNT ? kChoiceRatingStep * points(characterClass, stat) : 0.0f;
}

float PortCharacterChoiceConfidence(float confidence, int characterClass, int stat)
{
    if (confidence <= 0.0f || stat < 0 || stat >= PORT_STAT_COUNT)
        return confidence;
    // A confidence runs from 0 to 1: leaning never takes one past certain that was not there.
    const float leaned = confidence * scale(characterClass, stat, kChoiceStep);
    return (leaned > 1.0f && confidence <= 1.0f) ? 1.0f : leaned;
}

float PortCharacterPerfectPassChoice(float confidence, int passerClass)
{
    if (!in_effect(passerClass) || confidence <= 0.0f || confidence >= 1.0f)
        return confidence;
    const float lift = rating(kPerfectChoice + kPerfectChoiceStep * points(passerClass, PORT_STAT_PASSING));
    return confidence + (1.0f - confidence) * lift;
}

float PortCharacterPerfectShotChoice(float chance, int receiverClass)
{
    return (in_effect(receiverClass) && chance > 0.0f && chance < 1.0f) ? 1.0f : chance;
}

float PortCharacterSlideReach(int tacklerClass) { return scale(tacklerClass, PORT_STAT_SKILL, kSlideReachStep); }

// On the fielder's own sprint-with-the-ball speed, which Speed and a little of Skill have scaled:
// both are taken out again, so a slide is the disc's with Skill's reach and nothing of Speed.
float PortCharacterSlideSpeed(int tacklerClass)
{
    const float carry = scale(tacklerClass, PORT_STAT_SPEED, kSpeedStep) * scale(tacklerClass, PORT_STAT_SKILL, kCarryStep);
    return PortCharacterSlideReach(tacklerClass) / carry;
}

float PortCharacterLungeReach(int tacklerClass)
{
    const float reach = scale(tacklerClass, PORT_STAT_STRENGTH, rule(1) ? kLungeReachStep6 : kLungeReachStep);
    // Hammer Bro's body-check animation covers less ground than anybody's while it is live.
    return tacklerClass == HAMMERBROS && in_effect(tacklerClass) && rule(3) ? reach * kHammerBroLunge : reach;
}

float PortCharacterWindupTime(float seconds, int shooterClass) { return seconds * scale(shooterClass, PORT_STAT_SHOOTING, -kWindupStep); }

float PortCharacterWindupHold(float bar, int shooterClass)
{
    const float above = points(shooterClass, PORT_STAT_SHOOTING);
    return above > 0.0f ? bar + kHoldStep * above : bar;
}

float PortCharacterWindupNerve(float bar, int shooterClass) { return bar + kNerveStep * points(shooterClass, PORT_STAT_STRENGTH); }

float PortCharacterShotRange(int shooterClass) { return scale(shooterClass, PORT_STAT_SHOOTING, kRangeStep); }

int PortTimedDeke(const void* tackler, const void* carrier, int carrierClass)
{
    if (tackler == NULL || carrier == NULL)
        return 0;
    const float chance = (rule(5) ? kTimedDekeStep6 : kTimedDekeStep) * points(carrierClass, PORT_STAT_SKILL);
    if (chance <= 0.0f)
        return 0;

    Attempt& a = attempt_of(tackler);
    if (a.timed == carrier)
        return 0;
    a.timed = carrier;

    const bool dekes = nlRandomf(1.0f, &nlDefaultSeed) < chance;
    if (logging())
        fprintf(stderr, "[roles] %s sees a tackle coming: %.0f%% to deke it, %s\n", name_of(carrierClass), (double)(100.0f * chance),
                dekes ? "dekes" : "does not");
    return dekes ? 1 : 0;
}

int PortTackleLands(const void* tackler, int tacklerClass, const void* victim, int victimClass, int hasBall, int state)
{
    const bool deking = (state & PORT_TACKLE_DEKING) != 0;
    const bool winding = (state & PORT_TACKLE_WINDING) != 0;
    if (tackler == NULL || victim == NULL)
        return 1;

    // Rolled already in this attempt: that holds to its end. A carrier who rode a slide and then
    // passed is not floored by the same slide a moment later.
    Attempt& a = attempt_of(tackler);
    if (a.carrier == victim)
        return a.lands ? 1 : 0;
    if (!hasBall)
        return 1;

    // The victim's edges, so positive is the carrier being the stronger, or the more skilful.
    int stronger = strength_edge(victimClass, tacklerClass);
    if (stronger < 0)
        stronger = 0;
    int slicker = deking ? edge(PORT_STAT_SKILL, victimClass, tacklerClass) : 0;
    if (slicker < 0)
        slicker = 0;
    if (stronger == 0 && slicker == 0)
        return 1;

    // A carrier winding up a shot is planted: a stronger one is harder still to move.
    const float ride = (winding ? kWindupShrugStep : kShrugStep) * (float)stronger;
    const float dodge = kDodgeStep * (float)slicker;
    const float least = winding ? kWindupTackleLeast : kTackleLeast;
    float chance = 1.0f - ride - dodge;
    if (chance < least)
        chance = least;

    a.carrier = victim;
    a.lands = nlRandomf(1.0f, &nlDefaultSeed) < chance;
    // With both edges the bigger one is given the credit.
    const bool dodged = dodge > ride;
    a.dodged = !a.lands && dodged;
    if (!a.lands)
        PortMatchReportShrug(tackler, victim, dodged ? 1 : 0);

    if (logging())
        fprintf(stderr, "[roles] tackle by %s on %s%s, %d stronger, %d more skilful in a deke: %.0f%% chance, %s\n", name_of(tacklerClass),
                name_of(victimClass), winding ? " winding up" : "", stronger, slicker, (double)(100.0f * chance),
                a.lands ? "lands" : dodged ? "dodged" : "shrugged off");
    return a.lands ? 1 : 0;
}
