#include "port/match_challenges.h"
#define CHECK(expr) do { if (!(expr)) return __LINE__; } while (0)

int main()
{
    using namespace matchlab;
    ChallengeReport report = {};
    report.pads[0] = 1;
    report.online = true;
    auto& progress = report.progress;
    auto& home = progress.team[0];
    for (int i = 0; i < 6; ++i) home.attempt(2, 250*i, i);
    home.attempt(1, 1500, 6);
    CHECK(!report.ready(0,Muda,7));
    const Tracker saved = progress;
    home.attempt(2, 1500, 7);
    CHECK(!report.ready(0,Muda,7) && !report.ready(0,Muda,~0u));
    CHECK(report.ready(0,Muda,8));
    progress = saved; // prediction withdrawn
    home.attempt(2, 1501, 7);
    CHECK(!report.ready(0,Muda,8));
    home.attempt(2, 1750, 8);
    home.attempt(2, 1850, 9);
    CHECK(home.ready[Muda] == 9);
    report.online = false;
    CHECK(report.ready(0,Muda,0));
    progress.goal(1,0,0,-1,1,2000,10);
    progress.goal(0,0,0,1,1,2500,11);
    CHECK(home.ready[Reply] && home.ready[Oops] && !home.ready[Double]);
    const Tracker beforeOwnGoals = progress;
    progress.goal(1,0,1,-1,2,2600,12);
    CHECK(!home.ready[Double] && !home.ready[Evil]);
    progress.goal(1,0,0,-1,1,2700,13);
    CHECK(home.ready[Double] == 14 && home.ready[Evil] == 14 && !progress.team[1].ready[Evil]);
    progress = beforeOwnGoals;
    CHECK(!home.ready[Double] && !home.ready[Evil]);
    CHECK(!report.ready(1,Reply,0));
    progress.goal(0,0,1,0,1,3100,12);
    home.players[0].tackles = 1;
    home.check(13);
    CHECK(home.ready[Gordie] && home.ready[Twice] && !home.ready[Blitz]);
    progress.goal(0,0,0,1,1,3500,14);
    CHECK(home.ready[Blitz] && !home.ready[Hat]);
    for (int i = 0; i < 3; ++i) progress.goal(0,0,0,1,1,5000+i*1200,15+i);
    CHECK(home.ready[Hat] && home.ready[Spades] && !home.ready[Combat]);
    home.players[0].tackles = 5;
    home.check(18);
    CHECK(home.ready[Combat] && !home.ready[Dime]);
    CHECK(!home.ready[Cheesy]);
    home.players[1].tackles = 1;
    home.check(19);
    CHECK(home.ready[Cheesy] == 20);
    progress = {};
    home.players[0].tackles = 2;
    progress.goal(0,0,0,-1,2,100,1);
    progress.goal(0,0,1,0,1,200,2);
    progress.goal(0,0,1,0,1,300,3);
    CHECK(home.ready[Gordie] && !home.ready[Cheesy]);
    progress.goal(0,0,0,-1,1,400,4);
    CHECK(home.ready[Cheesy] == 5);
    return 0;
}
