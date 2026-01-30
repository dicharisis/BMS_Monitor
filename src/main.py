"""
BMS Monitor - Main Application Entry Point
Starts the CANopen SDO client thread and the web server.
"""

import argparse
import asyncio
import logging
import signal
import sys
from pathlib import Path

from .data_store import data_store
from .canopen_client import CANopenSDOClient
from .web_server import WebServer

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout),
    ]
)
logger = logging.getLogger(__name__)


class BMSMonitorApp:
    """Main application class that coordinates all components."""

    def __init__(self, config_path: str, host: str = "0.0.0.0", port: int = 8080,
                 simulation_mode: bool = False):
        self.config_path = config_path
        self.host = host
        self.port = port
        self.simulation_mode = simulation_mode

        self.canopen_client = None
        self.web_server = None
        self._shutdown = False

    def setup(self):
        """Initialize all components."""
        logger.info("Setting up BMS Monitor application...")

        # Create CANopen client
        self.canopen_client = CANopenSDOClient(
            config_path=self.config_path,
            store=data_store,
            simulation_mode=self.simulation_mode
        )

        # Create web server
        self.web_server = WebServer(
            store=data_store,
            canopen_client=self.canopen_client,
            host=self.host,
            port=self.port
        )

        logger.info(f"Configuration loaded from: {self.config_path}")
        logger.info(f"Simulation mode: {'enabled' if self.simulation_mode else 'disabled'}")

    def start(self):
        """Start all components."""
        logger.info("Starting BMS Monitor application...")

        # Start CANopen client thread
        self.canopen_client.start()
        logger.info("CANopen SDO client started")

        # Start web server (blocking)
        logger.info(f"Starting web server at http://{self.host}:{self.port}")
        self.web_server.run()

    async def start_async(self):
        """Start all components asynchronously."""
        logger.info("Starting BMS Monitor application (async)...")

        # Start CANopen client thread
        self.canopen_client.start()
        logger.info("CANopen SDO client started")

        # Start web server
        logger.info(f"Starting web server at http://{self.host}:{self.port}")
        await self.web_server.run_async()

    def stop(self):
        """Stop all components gracefully."""
        if self._shutdown:
            return
        self._shutdown = True

        logger.info("Stopping BMS Monitor application...")

        if self.canopen_client:
            self.canopen_client.stop()
            self.canopen_client.join(timeout=5.0)
            logger.info("CANopen client stopped")

        logger.info("BMS Monitor application stopped")


def signal_handler(signum, frame, app):
    """Handle shutdown signals."""
    logger.info(f"Received signal {signum}, shutting down...")
    app.stop()
    sys.exit(0)


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="BMS Monitor - CANopen SDO Client with Web Interface"
    )
    parser.add_argument(
        "-c", "--config",
        type=str,
        default="config/sdo_config.yaml",
        help="Path to YAML configuration file (default: config/sdo_config.yaml)"
    )
    parser.add_argument(
        "-H", "--host",
        type=str,
        default="0.0.0.0",
        help="Web server host (default: 0.0.0.0)"
    )
    parser.add_argument(
        "-p", "--port",
        type=int,
        default=8080,
        help="Web server port (default: 8080)"
    )
    parser.add_argument(
        "-s", "--simulation",
        action="store_true",
        help="Run in simulation mode (no CAN hardware required)"
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Enable verbose logging"
    )

    args = parser.parse_args()

    # Configure logging level
    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    # Resolve config path
    config_path = Path(args.config)
    if not config_path.is_absolute():
        config_path = Path(__file__).parent.parent / config_path

    if not config_path.exists():
        logger.error(f"Configuration file not found: {config_path}")
        sys.exit(1)

    # Create application
    app = BMSMonitorApp(
        config_path=str(config_path),
        host=args.host,
        port=args.port,
        simulation_mode=args.simulation
    )

    # Setup signal handlers
    signal.signal(signal.SIGINT, lambda s, f: signal_handler(s, f, app))
    signal.signal(signal.SIGTERM, lambda s, f: signal_handler(s, f, app))

    try:
        app.setup()
        app.start()
    except KeyboardInterrupt:
        logger.info("Interrupted by user")
    except Exception as e:
        logger.exception(f"Application error: {e}")
    finally:
        app.stop()


if __name__ == "__main__":
    main()
