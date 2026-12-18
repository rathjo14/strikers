#pragma once

// In-memory previews only. A finished Match Lab report decides actual unlocks,
// including career milestones and conditions that can still be lost at full time.
namespace matchlab {
enum Challenge { Muda, Hat, Twice, Blitz, Reply, Oops, Double, Evil, Spades, Dime, Gordie, Combat, Solo, Cheesy, Count };

struct Tracker {
    struct Player {
        int attempts[7], tries, goals, scoringPlays, assists, tackles, boosts;
        int ownGoals;
    };
    struct Team {
        Player players[5];
        int points, times[2], scores, conceded, ownGoals;
        bool canReply;
        unsigned ready[Count]; // first tick AFTER the event, zero when absent

        void mark(Challenge key, unsigned tick) {
            if (!ready[key]) ready[key] = tick + 1;
        }
        void check(unsigned tick) {
            int sets = 0;
            for (int i = 0; i < 5; ++i) {
                const Player& p = players[i];
                if (p.goals >= 3) mark(Hat, tick);
                if (p.goals && p.assists && p.tackles) mark(Gordie, tick);
                for (int n = 1; n <= 2; ++n)
                    if (p.scoringPlays >= n && p.assists >= n && p.tackles >= n) ++sets;
                if (p.goals >= 5 && p.tackles >= 5) mark(Combat, tick);
                if (i < 4 && p.goals >= 2 && p.assists >= 2 && p.boosts >= 2) mark(Solo, tick);
            }
            if (sets >= 2) mark(Cheesy, tick);
            if (players[0].goals >= 5) mark(Spades, tick);
        }
        void attempt(int slot, int time, unsigned tick) {
            if (slot < 0 || slot >= 4) return;
            Player& p = players[slot];
            p.attempts[p.tries++ % 7] = time;
            const int span = time - p.attempts[p.tries % 7];
            if (p.tries >= 7 && span >= 0 && span <= 1500) mark(Muda, tick);
        }
    } team[2];

    void goal(int side, int scorer, int slot, int assist, int worth, int time, unsigned tick) {
        if ((side != 0 && side != 1) || (worth != 1 && worth != 2)) return;
        Team& us = team[side];
        Team& them = team[1-side];
        us.points += worth;
        if (us.points >= 10) us.mark(Dime, tick);
        if (us.canReply && time >= us.conceded && time - us.conceded <= 500) us.mark(Reply, tick);
        us.canReply = false;
        them.canReply = true;
        them.conceded = time;
        if (us.scores && time - us.times[0] <= 1000) us.mark(Twice, tick);
        if (us.scores >= 2 && time - us.times[1] <= 1000) us.mark(Blitz, tick);
        us.times[1] = us.times[0];
        us.times[0] = time;
        ++us.scores;
        if (slot < 0 || slot >= 5) return;
        if (scorer == side) {
            us.players[slot].goals += worth;
            ++us.players[slot].scoringPlays;
            if (assist >= 0 && assist < 5 && assist != slot) ++us.players[assist].assists;
            us.check(tick);
        } else if (scorer == 1-side) {
            them.mark(Oops, tick);
            if (++them.players[slot].ownGoals == 2) them.mark(Double, tick);
            if (++them.ownGoals == 3) them.mark(Evil, tick);
        }
    }
};

struct ChallengeReport {
    Tracker progress;
    unsigned pads[2];
    bool online, complete;
    int filmTime;
    bool ready(int side, int key, unsigned settled) const {
        const unsigned tick = progress.team[side].ready[key];
        return pads[side] && tick && (!online || (settled != ~0u && tick <= settled));
    }
};
}

const matchlab::ChallengeReport& PortMatchChallenges();
