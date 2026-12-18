// A report of each finished match, for scripts that play many of them and add up what happened.
//
// Desktop Grudge Matches and linked online games save to match-history/ under the user folder.
// Online games finalize after the last confirmed tick. Disconnects discard the recording.
// STRIKERS_MATCH_HISTORY=0 disables this. Only finished games are saved, with no overtime cap.
// Setting STRIKERS_MATCH_REPORT selects script mode instead. Its value is how many matches before the game
// quits by itself, 0 for no limit. Then, on stderr:
//
//   [play] ...     one line for each thing that happened, as it happens: a shot, a pass, the ball
//                  changing hands, a save, a goal, a tackle tried, landed or shrugged off, a deke.
//                  Each has the match clock (t=), who did it and where on the pitch. The clock
//                  stops for the slow motion of a perfect pass while the play goes on: e= is how
//                  much play the clock has not counted so far in the match, so t + e is a moment
//                  in the play itself.
//                  STRIKERS_MATCH_PLAYS=0 leaves these out.
//   [track] ...    ten times a second of play (of t + e): the clock, who has the ball, and where the ball
//                  and the ten players are and what each is doing, packed (see track() in the
//                  .cpp). They are what the board plays a match back from.
//                  STRIKERS_MATCH_TRACK=0 leaves these out.
//   [report] ...   when the match ends: one line for the match, one for each of its ten players,
//                  then "[report] end".
//
// Everything is name=value pairs. Nothing here changes the match: it only reads.
//
// A match still level when the clock runs out goes to sudden death, which can last for ever between
// two computers, so it is reported as a draw once it has run STRIKERS_MATCH_REPORT_OT seconds over,
// 120 unless set.
//
// The demo match (the computer against itself, STRIKERS_BENCHMARK) can be given its own rules:
//   STRIKERS_DEMO_SKILL=0..4          training, rookie, professional, superstar, legend
//   STRIKERS_DEMO_ITEMS=0|1           items
//   STRIKERS_DEMO_SUPER_STRIKES=0|1   Super Strikes
//   STRIKERS_DEMO_BOWSER=0|1          Bowser
//   STRIKERS_DEMO_SECONDS=N           length of the match
// Unset, each is what the disc's demo uses: professional, everything on, two minutes.
//
// tools/match_stats.py plays the matches and reads the lines.

#ifndef PORT_MATCH_REPORT_H
#define PORT_MATCH_REPORT_H

#ifdef __cplusplus
extern "C" {
#endif

// From cGame::BeginGame: a new match, every count back to nothing.
void PortMatchReportBegin(void);
void PortMatchReportCancel(void);
// Called only after lockstep confirms all inputs through the final tick.
void PortMatchReportOnlineEnd(unsigned int tick, unsigned long long hash);

// STRIKERS_MATCH_FAST=1 skips submitting graphics only for a fixed-step, null-backend lab match.
int PortMatchSkipDraw(void);

// From cGame's update, every frame of a match: measures where the players are, and reports the
// match once it is over.
void PortMatchReportUpdate(void);

// From GameInfoManager, as a demo match's rules are set: changes the ones the environment asks for.
void PortMatchDemoRules(int* skill, int* seconds, int* items, int* superStrikes, int* bowser);

// Every event the game sends, from EventManager::DispatchEvents; `data` is its EventData.
void PortMatchReportEvent(unsigned long id, void* data);

// What the game's own events do not say. The pointers only say which player; one that is not in the
// match is ignored.
//
// A regular shot, with the chance out of 100 that it beats the goalie before and after the
// shooter's and supplier's stats, and whether it was chipped (lobbed).
void PortMatchReportShot(const void* shooter, float chanceBefore, float chanceAfter, int firstTime, int chip);
// Any pass leaving the passer's foot, lobbed ones included (the game's own event skips those).
void PortMatchReportPass(const void* passer, const void* target, int lob, int volley);
// Long clearance. Keep it separate from both shots and passing statistics.
void PortMatchReportClearance(const void* kicker);
int PortMatchHighlightTime();
const char* PortMatchHighlightId();
// A body check (slide 0) or slide tackle (slide 1) being started; target may be NULL.
void PortMatchReportTackleTry(const void* tackler, const void* target, int slide);
// A body check or slide on the player with the ball that came to nothing: a stronger carrier
// shrugged it off, or (`dodged`) a more skilful one's deke beat it.
void PortMatchReportShrug(const void* tackler, const void* carrier, int dodged);
// A body check or slide that put `victim` on the ground.
void PortMatchReportKnock(const void* attacker, const void* victim, int slide);
// A deke being started.
void PortMatchReportDeke(const void* player);
// A computer-controlled player starting to wind up a shot ("windup" in the plays, from the fifth
// version), so that a script can count the wind-ups a tackle broke.
void PortMatchReportWindup(const void* player);
// A deke that came off: the short burst of speed the game gives for one. (The game counts it as an
// item used, which is why items_used is not nothing in a match with items off.)
void PortMatchReportDekeBoost(const void* player);

#ifdef __cplusplus
}
#endif

#endif // PORT_MATCH_REPORT_H
