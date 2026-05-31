#!/usr/bin/env python3
"""Main entry point for Bender AI Assistant."""

import asyncio
import argparse
import logging
import sys
from pathlib import Path

project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

from alisa.core.warnings_filter import setup_warning_filters
setup_warning_filters()

from alisa.core.assistant import BenderAssistant
from alisa.core.validator import validate_system, get_system_info
from alisa.reception.greeter import ReceptionGreeter
from alisa.services.scheduler import get_scheduler, schedule_daily_news, schedule_health_check
from alisa.services.web_dashboard import get_web_dashboard

logger = logging.getLogger(__name__)


class BenderOrchestrator:
    """Main orchestrator — voice + reception + web."""

    def __init__(self):
        self.assistant        = BenderAssistant()
        self.reception_greeter = None
        self.scheduler        = get_scheduler()
        self.web_dashboard    = None
        self.web_runner       = None
        self.running_tasks    = []

    async def start_voice_mode(self):
        task = asyncio.create_task(self.assistant.start())
        self.running_tasks.append(task)
        return task

    async def start_reception_mode(self):
        if not self.reception_greeter:
            self.reception_greeter = ReceptionGreeter()
        task = asyncio.create_task(self.reception_greeter.start_reception_mode())
        self.running_tasks.append(task)
        return task

    async def start_web_dashboard(self, port: int = 8080):
        try:
            self.web_dashboard = get_web_dashboard(port=port)
            self.web_runner = await self.web_dashboard.start()
            logger.info(f"Web dashboard: http://localhost:{port}")
            return True
        except Exception as e:
            logger.error(f"Web dashboard failed: {e}")
            return False

    async def start_all_modes(self):
        from alisa.core.config import get_config
        config = get_config()
        tasks = []

        if config.get("scheduler", {}).get("enabled", True):
            await self.scheduler.start()
            schedule_health_check(30)
            schedule_daily_news(8, 0)

        if config.get("web_dashboard", {}).get("enabled", True):
            await self.start_web_dashboard(config.get("web_dashboard", {}).get("port", 8080))

        voice_task = await self.start_voice_mode()
        if voice_task:
            tasks.append(voice_task)

        reception_task = await self.start_reception_mode()
        if reception_task:
            tasks.append(reception_task)

        if not tasks:
            logger.error("No modes could be started")
            return

        try:
            await asyncio.gather(*tasks, return_exceptions=True)
        except Exception as e:
            logger.error(f"Orchestrator error: {e}")
        finally:
            await self.shutdown()

    async def shutdown(self):
        logger.info("Shutting down Bender...")
        if self.scheduler:
            await self.scheduler.stop()
        if self.web_runner:
            await self.web_dashboard.stop(self.web_runner)
        if self.assistant:
            self.assistant.stop()
        if self.reception_greeter:
            self.reception_greeter.stop_reception_mode()
        for task in self.running_tasks:
            if not task.done():
                task.cancel()
        if self.running_tasks:
            await asyncio.gather(*self.running_tasks, return_exceptions=True)
        logger.info("Bender shutdown complete")


async def main():
    parser = argparse.ArgumentParser(description="Bender AI Assistant")
    parser.add_argument(
        "--mode",
        choices=["voice", "reception", "all"],
        default="all",
        help="Mode to run (default: all)"
    )
    parser.add_argument(
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        default="INFO",
    )
    parser.add_argument("--skip-validation", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )

    if not args.skip_validation:
        is_valid, issues = validate_system()
        if not is_valid:
            for issue in issues:
                logger.error(f"  - {issue}")
            logger.warning("Starting anyway...")
        system_info = get_system_info()
        logger.info("System info", extra=system_info)

    orchestrator = BenderOrchestrator()

    try:
        if args.mode == "voice":
            await orchestrator.start_voice_mode()
            await asyncio.gather(*orchestrator.running_tasks)
        elif args.mode == "reception":
            await orchestrator.start_reception_mode()
            await asyncio.gather(*orchestrator.running_tasks)
        else:
            await orchestrator.start_all_modes()
    except KeyboardInterrupt:
        logger.info("Shutdown requested")
    except Exception as e:
        logger.error(f"Unexpected error: {e}")
    finally:
        await orchestrator.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
