// Character roles: each captain and sidekick has five stats, Speed, Shooting, Passing, Skill and
// Strength, each 1 to 5 and adding up to 15. A 3 is the character as the disc has it; every point
// either side moves what the stat stands for by a fixed step. On unless strikers.ini sets
// character_roles = 0.
//
// Online always uses the full V6 rules, independent of local configuration.

#ifndef PORT_CHARACTER_ROLES_H
#define PORT_CHARACTER_ROLES_H

#ifdef __cplusplus
class FielderTweaks;

// Applies the stats of fielder class `characterClass` (an eCharacterClass below
// NUM_FIELDER_CLASSES) to `tweaks` as its .ini loaded them. Does nothing when roles are off or the
// class has none.
void PortCharacterRoleApply(FielderTweaks* tweaks, int characterClass);

// At every kick-off the game gives a sidekick its captain's shot and pass speeds and ratings, which
// a sidekick's own .ini leaves blank. Called after that, this puts the captain's values back to
// what the disc gave the captain and applies the sidekick's own stats, so a sidekick plays as
// itself whoever leads it. Does nothing when roles are off or the sidekick has none.
void PortCharacterRoleKickoff(FielderTweaks* sidekick, int sidekickClass, int captainClass);

extern "C" {
#endif

enum
{
    PORT_STAT_SPEED,      // running and sprinting, with and without the ball
    PORT_STAT_SHOOTING,   // how hard a shot is hit and how often it beats the goalie
    PORT_STAT_PASSING,    // how fast a pass travels, first-time shots from it, perfect passes
    PORT_STAT_SKILL,      // turning, acceleration, sidestepping, speed with the ball, dekes
    PORT_STAT_STRENGTH,   // shrugging off tackles, knocking players down, body size
    PORT_STAT_COUNT
};

// Non-zero when roles apply to a match created now.
int PortCharacterRolesEnabled(void);

// Clear per-attempt outcomes before kickoff of a fresh match or rematch.
void PortCharacterRolesBeginMatch(void);

// A short name for the class's role, e.g. "cannon"; "" for a class without one.
const char* PortCharacterRoleName(int characterClass);

// A stat of the class, 1 to 5. 3 for a class without a role and whenever roles are off.
int PortCharacterStat(int characterClass, int stat);

// The stat's name, e.g. "SPEED", as the front end's UTF-16.
const unsigned short* PortCharacterStatLabel(int stat);

// How much harder than the disc's the class hits a shot, from Shooting; 1 with roles off. The
// game scatters a shot's aim in proportion to its speed, and cFielder::CalcRegularShot divides
// this out so that Shooting does not also widen or tighten the scatter.
float PortCharacterShotSpeedScale(int shooterClass);

// The chance, 0 to 100, that a regular shot beats the goalie, scaled by the shooter's Shooting and,
// for a first-time shot, by the Passing of the team-mate it came from. `supplierClass` is -1 for
// any other shot.
float PortCharacterShotChance(float chance, int shooterClass, int supplierClass);

// How much further than usual a body check or slide knocks its victim, and how much longer the
// victim stays down: above 1 for a stronger attacker, below for a weaker one.
float PortCharacterKnockScale(int attackerClass, int victimClass);

// A foul's cost with items off (sixth version): a player floored when it has not had the ball for
// half a second, which is what the disc calls a foul, gets up this many times as fast.
float PortCharacterFoulRise(int victimClass);

// The computer feeds its shooter (sixth version): on its rating of a pass to this team-mate, above 1
// when the receiver shoots better than the passer and below when worse.
float PortCharacterPassTarget(int passerClass, int targetClass);

// How open a receiver has to be for a pass to it to be a perfect one: `bar` is the disc's, and each
// point of the passer's Passing lowers it a step, so a better passer finds perfect passes to
// team-mates a worse one would not.
float PortCharacterPerfectPassBar(float bar, int passerClass);

// How long the burst of speed after a deke that comes off lasts: `seconds` is the disc's, scaled by
// the deker's Skill.
float PortCharacterDekeBurst(float seconds, int dekerClass);

// A computer-controlled deker takes that burst unless a roll from 0 to 1 falls under `miss`, the
// disc's half; each point of Skill takes a step off it. (A person takes the burst by pressing turbo.)
float PortCharacterDekeBurstMiss(float miss, int dekerClass);

// A body check or a slide meeting a player. With the ball, a carrier no stronger than the tackler
// is brought down, as on the disc, and each point the carrier is the stronger makes that less
// likely; a carrier in the middle of a deke (PORT_TACKLE_DEKING in `state`) is also less likely to
// go down for each point its Skill is above the tackler's; and a stronger carrier winding up a shot
// (PORT_TACKLE_WINDING) is planted, and harder to move than one on the run.
//
// Contact lasts several frames, so the roll is made once for an attempt and kept: call
// PortTackleBegins when a player starts a body check or a slide, and PortTackleLands at every
// contact, ball or no ball (`hasBall`). A tackle that a carrier rode or dodged stays ridden until
// the attempt is over, also once the ball has gone. `tackler` and `victim` only tell players apart
// and are never followed.
//
// STRIKERS_LOG_ROLES=1 logs every roll, every scaled shot and each character's numbers as a match
// creates it.
#define PORT_TACKLE_DEKING 1
#define PORT_TACKLE_WINDING 2
void PortTackleBegins(const void* tackler);
// After PortTackleLands has said no: non-zero, once an attempt, when it was a deke that beat the
// tackle, and the tackler is to tumble for it (the disc's own failed-slide tumble; sixth version).
int PortTackleTumbles(const void* tackler);
int PortTackleLands(const void* tackler, int tacklerClass, const void* victim, int victimClass, int hasBall, int state);

// What the computer does with a character. A fielder the computer is controlling queues the moves
// that make sense, each with a confidence, tries them best first and takes the first whose die
// passes. Each kind of move belongs to a stat: dekes and slides to Skill, shots to Shooting,
// passes to Passing, body checks and blocks to Strength (slides were Strength's in the fourth
// version).
//
// PortCharacterChoiceRating is added to the 0 to 1 rating that die is made from (the die takes a
// fifth of it). PortCharacterChoiceConfidence scales the confidence a move is queued with, which
// decides the order. On the hardest level nearly every die is loaded already, so the order is what
// makes a character do more of what it is good at. Both are the disc's for a 3 and with roles off.
float PortCharacterChoiceRating(int characterClass, int stat);
float PortCharacterChoiceConfidence(float confidence, int characterClass, int stat);

// A pass that would be a perfect one if played now: the confidence the passer's script queues it
// with is lifted part of the way to certain, further for a better passer.
float PortCharacterPerfectPassChoice(float confidence, int passerClass);

// The die on a first-time shot from a perfect pass: loaded, whoever the receiver is.
float PortCharacterPerfectShotChoice(float chance, int receiverClass);

// Reach. A slide is Skill's: it goes PortCharacterSlideReach times as fast as the disc's, so as
// much further, and the computer starts one from as much further away. PortCharacterSlideSpeed is
// what the fielder's own sprint-with-the-ball speed is multiplied by to get there: that speed has
// Speed in it, and a slide has not (fifth version). A body check is Strength's: its lunge is
// PortCharacterLungeReach times as long, and the computer starts one from as much further away.
float PortCharacterSlideReach(int tacklerClass);
float PortCharacterSlideSpeed(int tacklerClass);
float PortCharacterLungeReach(int tacklerClass);

// Charging a shot, from Shooting (fifth version). The wind-up fills in `seconds` on the disc, the
// same for everybody; a better shooter's fills sooner. A computer-controlled shooter lets a
// wound-up shot go early only when its script's confidence clears `bar`: a good shooter, whose
// full charge is never far off, waits for it. And one under attack dekes out of a wind-up when
// the script's confidence clears another bar, which follows Strength: the strong stand their
// ground.
float PortCharacterWindupTime(float seconds, int shooterClass);
float PortCharacterWindupHold(float bar, int shooterClass);
float PortCharacterWindupNerve(float bar, int shooterClass);

// Range, from Shooting (fifth version): a distance from goal is divided by this before the game
// asks what a shot from there is worth, for the shot's chance and for the computer's own idea of
// where to shoot from.
float PortCharacterShotRange(int shooterClass);

// A timed deke: a carrier the computer is controlling, with Skill above 3, sidesteps a body check
// or a slide that is about to reach it, a quarter of the time a point. Asked when the tackle is
// close; rolled once for the tackler's attempt (see PortTackleBegins). Non-zero: deke now.
int PortTimedDeke(const void* tackler, const void* carrier, int carrierClass);

#ifdef __cplusplus
}
#endif

#endif // PORT_CHARACTER_ROLES_H
