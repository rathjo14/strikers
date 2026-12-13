// Goalie types: a per-team variation on the one goalie the disc ships, chosen in strikers.ini.
//
// Local play only. A room or an online match always gets the standard goalie on both sides, as the
// match description the two machines agree on has no field for a type.
//
// The choice is made on the captain screen, X on the sidekick step, and is not saved.

#ifndef PORT_GOALIE_TYPES_H
#define PORT_GOALIE_TYPES_H

#ifdef __cplusplus
class GoalieTweaks;

// Scales the values goalie.ini loaded into `tweaks` for `type`. The standard type changes nothing.
void PortGoalieTypeApply(GoalieTweaks* tweaks, int type);

extern "C" {
#endif

enum
{
    PORT_GOALIE_STANDARD,
    PORT_GOALIE_WALL,
    PORT_GOALIE_ACROBAT,
    PORT_GOALIE_SWEEPER,
    PORT_GOALIE_IRONCLAD,
    PORT_GOALIE_LAUNCHER,
    PORT_GOALIE_TYPE_COUNT
};

// The type chosen for `side` (0 home, 1 away). It starts as strikers.ini's goalie_home or
// goalie_away, the standard type for an unset or unknown name, and the captain screen changes it
// for the rest of the session. Always the standard type while online.
int PortGoalieTypeChosen(int side);
void PortGoalieTypeSetChosen(int side, int type);

// Steps `side`'s choice to the next type, wrapping, and returns it.
int PortGoalieTypeCycle(int side);

// The captain screen's label for a type, e.g. "WALL GOALIE", as the front end's UTF-16.
const unsigned short* PortGoalieTypeLabel(int type);

// The type `side`'s goalie was created with for the match being played.
void PortGoalieTypeSetActive(int side, int type);
int PortGoalieTypeActive(int side);

// The name strikers.ini uses, e.g. "wall".
const char* PortGoalieTypeName(int type);

// Multiplier on the chance that a regular shot beats `side`'s goalie; 1 for the standard type.
float PortGoalieBeatenScale(int side);

#ifdef __cplusplus
}
#endif

#endif // PORT_GOALIE_TYPES_H
