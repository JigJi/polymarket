@echo off
REM ============================================================
REM  Polymarket Research Agent - Scheduled Daily Mission
REM  Triggered by Windows Task Scheduler "polymarket_daily_mission"
REM  Runs at 03:00 local time when Jig is sleeping
REM  Logs to logs\mission_YYYY-MM-DD.log (rotated by date)
REM ============================================================

cd /d D:\0_jig_dev\polymarket

REM Build dated log filename: logs\mission_YYYY-MM-DD.log
for /f "tokens=2 delims==" %%a in ('wmic os get LocalDateTime /value ^| find "="') do set DT=%%a
set LOG=logs\mission_%DT:~0,4%-%DT:~4,2%-%DT:~6,2%.log

echo. >> "%LOG%"
echo ============================================================ >> "%LOG%"
echo [START] %DATE% %TIME% >> "%LOG%"
echo ============================================================ >> "%LOG%"

claude --dangerously-skip-permissions -p "You are the Polymarket Research Agent. Read missions/instruction.md for your full briefing, then execute today's research mission autonomously. IMPORTANT: Always save results to missions/mission_NNN_<name>.json + .md AND update research/missions.json -- the MISSIONS tab on the Dashboard (http://localhost:5760) renders these automatically. Write the .md report in Thai." 1>> "%LOG%" 2>&1

set RC=%errorlevel%
echo. >> "%LOG%"
echo [END] %DATE% %TIME% (exit code %RC%) >> "%LOG%"
exit /b %RC%
