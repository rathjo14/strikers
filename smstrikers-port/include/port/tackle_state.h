// What the player a tackle has reached is doing, for PortTackleLands (port/character_roles.h).
#ifndef PORT_TACKLE_STATE_H
#define PORT_TACKLE_STATE_H

#include "Game/AI/Fielder.h"
#include "Game/AI/ShotMeter.h"
#include "port/character_roles.h"

static inline int PortTackleState(const cFielder* pVictim)
{
    int state = 0;
    if (pVictim->m_eActionState == ACTION_DEKE)
        state |= PORT_TACKLE_DEKING;
    // The meter is active from the start of a wind-up to the shot, for a person's player and the computer's alike.
    if (pVictim->m_pBall != NULL && pVictim->m_pShotMeter != NULL && ShotMeter::IsActive(pVictim->m_pShotMeter->m_eShotMeterState))
        state |= PORT_TACKLE_WINDING;
    return state;
}

#endif
