"""Scanner single-run — designed for Windows Scheduled Task (every 15 min)."""
import asyncio
import scanner

if __name__ == "__main__":
    asyncio.run(scanner.run_once(verbose=True))
