// Character roles: each captain and sidekick plays to a strength, as multipliers over what its own
// .ini loaded. On unless strikers.ini sets character_roles = 0.
//
// Local play only: online, every character is as the disc has it, since both machines must run the
// same numbers.

#ifndef PORT_CHARACTER_ROLES_H
#define PORT_CHARACTER_ROLES_H

#ifdef __cplusplus
class FielderTweaks;

// Scales `tweaks` for the fielder class `characterClass` (an eCharacterClass below
// NUM_FIELDER_CLASSES). Does nothing when roles are off or the class has none.
void PortCharacterRoleApply(FielderTweaks* tweaks, int characterClass);

extern "C" {
#endif

// Non-zero when roles apply to a match created now.
int PortCharacterRolesEnabled(void);

// A short name for the class's role, e.g. "cannon"; "" for a class without one.
const char* PortCharacterRoleName(int characterClass);

#ifdef __cplusplus
}
#endif

#endif // PORT_CHARACTER_ROLES_H
