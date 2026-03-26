"""
Entry point for the orchestrator CLI.

Usage:
    python3 -m orchestrator run          Start the daemon
    python3 -m orchestrator status       Show current status
    python3 -m orchestrator list         List all tasks
    python3 -m orchestrator spawn <N>    Manually trigger agent for issue N
    python3 -m orchestrator stop <id>    Kill running agent
    python3 -m orchestrator logs <id>    Show agent logs
    python3 -m orchestrator help         Show help
"""

import os
import sys

# Add the parent directory of the orchestrator package to sys.path
# so that the package can be found when running with python3 -m orchestrator
_parent_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent_dir not in sys.path:
    sys.path.insert(0, _parent_dir)

from orchestrator.cli import handle_cli_command, print_help
from orchestrator.config import load_config
from orchestrator.daemon import Daemon
from orchestrator.logging_setup import setup_logging


def main():
    # Find config.yaml relative to the package location
    config_path = os.path.join(_parent_dir, "config.yaml")

    if not os.path.exists(config_path):
        print(f"Config file not found: {config_path}")
        sys.exit(1)

    # For non-run commands, we still need config but don't need GITHUB_TOKEN
    # for some commands. Try loading, handle gracefully.
    command = sys.argv[1] if len(sys.argv) > 1 else "help"

    if command == "help":
        print_help()
        return

    try:
        config = load_config(config_path)
    except EnvironmentError as e:
        if command == "run":
            print(f"ERROR: {e}")
            sys.exit(1)
        else:
            # For status/list commands, try to load without token
            # by temporarily setting a dummy token
            os.environ.setdefault("GITHUB_TOKEN", "dummy-for-cli-only")
            config = load_config(config_path)

    if command == "run":
        # Setup logging for daemon mode
        setup_logging(config.orchestrator.log_dir)
        daemon = Daemon(config)
        daemon.run()
    else:
        # CLI commands
        handle_cli_command(sys.argv[1:], config)


if __name__ == "__main__":
    main()
