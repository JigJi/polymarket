@echo off
REM ============================================================
REM  Polymarket Research Agent - Daily Mission
REM  Launches Claude as autonomous research agent
REM ============================================================
cd /d D:\0_jig_dev\polymarket
claude --dangerously-skip-permissions -p "You are the Polymarket Research Agent. Read missions/instruction.md for your full briefing, then execute today's research mission autonomously. IMPORTANT: Always save results to missions/mission_NNN_<name>.json + .md AND update research/missions.json -- the MISSIONS tab on the Dashboard (http://localhost:5760) renders these automatically. Write the .md report in Thai."
exit /b %errorlevel%
