#!/usr/bin/env bash
set -euo pipefail

# Resolve the directory this script is in
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Check for GITHUB_TOKEN
if [ -z "${GITHUB_TOKEN:-}" ]; then
    echo "ERROR: GITHUB_TOKEN environment variable is not set."
    echo "Create a GitHub Personal Access Token with 'repo' scope:"
    echo "  https://github.com/settings/tokens"
    echo ""
    echo "Then export it:"
    echo "  export GITHUB_TOKEN=ghp_xxxxxxxxxxxx"
    exit 1
fi

# Create required directories
mkdir -p logs data worktrees

# Check if already running
if [ -f data/orchestrator.pid ]; then
    PID=$(cat data/orchestrator.pid)
    if kill -0 "$PID" 2>/dev/null; then
        echo "Orchestrator is already running (PID $PID)"
        echo "To stop it: kill $PID"
        echo "To view logs: tail -f logs/orchestrator.log"
        exit 1
    else
        echo "Removing stale PID file"
        rm -f data/orchestrator.pid
    fi
fi

echo "Starting orchestrator daemon..."
# Disable any proxy — direct connection to GitHub
nohup env HTTPS_PROXY="" https_proxy="" HTTP_PROXY="" python3 -m orchestrator run >> logs/orchestrator.log 2>&1 &
DAEMON_PID=$!
echo "$DAEMON_PID" > data/orchestrator.pid

# Wait for daemon to start and write its own PID
sleep 1

# Check if daemon is still running
if ! kill -0 "$DAEMON_PID" 2>/dev/null; then
    echo "Daemon failed to start. Check logs/orchestrator.log"
    rm -f data/orchestrator.pid
    exit 1
fi

echo "Orchestrator started (PID $DAEMON_PID)"
echo ""
echo "Commands:"
echo "  View logs:    tail -f logs/orchestrator.log"
echo "  Check status: python3 -m orchestrator status"
echo "  Stop:         python3 -m orchestrator quit"
echo "  Restart:      python3 -m orchestrator restart"
