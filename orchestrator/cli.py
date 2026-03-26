"""
CLI interface for the autonomous agent orchestrator.

Provides commands: status, list, spawn, stop, logs
"""

import os
import signal as _signal
import sqlite3
import sys

from . import db
from .config import Config


def handle_cli_command(args: list, config: Config):
    """Route CLI command to handler."""
    if not args:
        print_help()
        return

    cmd = args[0]
    if cmd == "status":
        show_status(config)
    elif cmd == "list":
        list_tasks(config)
    elif cmd == "spawn":
        if len(args) < 2:
            print("Usage: python3 -m orchestrator spawn <issue_number>")
            sys.exit(1)
        manual_spawn(int(args[1]), config)
    elif cmd == "stop":
        if len(args) < 2:
            print("Usage: python3 -m orchestrator stop <agent_id>")
            sys.exit(1)
        stop_agent(args[1], config)
    elif cmd == "logs":
        if len(args) < 2:
            print("Usage: python3 -m orchestrator logs <agent_id>")
            sys.exit(1)
        show_logs(args[1], config)
    elif cmd == "help":
        print_help()
    else:
        print(f"Unknown command: {cmd}")
        print_help()
        sys.exit(1)


def show_status(config: Config):
    """Display orchestrator status summary."""
    db.init_db(config.orchestrator.db_path)

    running = db.get_running_tasks()

    # Count tasks by status using raw SQL
    conn = sqlite3.connect(config.orchestrator.db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.execute(
        "SELECT status, COUNT(*) as cnt FROM tasks GROUP BY status"
    )
    status_counts = {row["status"]: row["cnt"] for row in cursor.fetchall()}
    conn.close()

    print("ORCHESTRATOR STATUS")
    print("=" * 40)
    print(f"Repository: {config.github.owner}/{config.github.repo}")
    print(f"Poll interval: {config.orchestrator.poll_interval_seconds}s")
    print(f"Max agents: {config.orchestrator.max_concurrent_agents}")
    print()

    print("TASKS")
    print("-" * 40)
    for status, count in sorted(status_counts.items()):
        print(f"  {status:>10}: {count}")
    if not status_counts:
        print("  (no tasks)")
    print()

    if running:
        print("RUNNING AGENTS")
        print("-" * 40)
        for task in running:
            agent = db.get_agent(task.agent_id) if task.agent_id else None
            pid = agent.pid if agent else "?"
            print(
                f"  #{task.issue_number} [{task.agent_id}] PID={pid}"
                f" - {task.title}"
            )
    else:
        print("No running agents.")


def list_tasks(config: Config):
    """List all tasks."""
    db.init_db(config.orchestrator.db_path)

    conn = sqlite3.connect(config.orchestrator.db_path)
    conn.row_factory = sqlite3.Row
    cursor = conn.execute(
        "SELECT * FROM tasks ORDER BY created_at DESC LIMIT 50"
    )
    tasks = cursor.fetchall()
    conn.close()

    if not tasks:
        print("No tasks found.")
        return

    print(
        f"{'#':>5} {'Status':>10} {'Retries':>7} {'Title':<40} {'PR':<10}"
    )
    print("-" * 80)
    for t in tasks:
        pr = f"PR#{t['pr_number']}" if t["pr_number"] else ""
        title = (t["title"] or "")[:40]
        print(
            f"#{t['issue_number']:>4} {t['status']:>10}"
            f" {t['retry_count']:>7} {title:<40} {pr:<10}"
        )


def manual_spawn(issue_number: int, config: Config):
    """Manually queue an issue for agent processing."""
    db.init_db(config.orchestrator.db_path)

    existing = db.get_task_by_issue(issue_number)
    if existing:
        print(
            f"Task for issue #{issue_number} already exists"
            f" (status: {existing.status})"
        )
        if existing.status in ("done", "failed"):
            print("Resetting to pending for re-processing...")
            db.reset_task_to_pending(existing.id)
            print("Done. The daemon will pick it up on the next cycle.")
        return

    task_id = db.create_task(
        issue_number, f"Manual spawn #{issue_number}", ""
    )
    print(
        f"Task created (id={task_id}). The daemon will pick it up on the next"
        " cycle."
    )
    print("Make sure the daemon is running: ./run.sh")


def stop_agent(agent_id: str, config: Config):
    """Kill a running agent."""
    db.init_db(config.orchestrator.db_path)
    agent = db.get_agent(agent_id)
    if agent is None:
        print(f"Agent {agent_id} not found.")
        return

    if agent.status != "busy":
        print(f"Agent {agent_id} is not running (status: {agent.status}).")
        return

    print(f"Killing agent {agent_id} (PID {agent.pid})...")
    try:
        os.killpg(os.getpgid(agent.pid), _signal.SIGTERM)
        print("SIGTERM sent. The daemon will handle cleanup on the next cycle.")
    except ProcessLookupError:
        print(f"Process {agent.pid} not found. Marking as dead.")
        db.mark_agent_dead(agent_id)
    except Exception as e:
        print(f"Error killing agent: {e}")


def show_logs(agent_id: str, config: Config):
    """Display last 50 lines of an agent's log file."""
    db.init_db(config.orchestrator.db_path)
    agent = db.get_agent(agent_id)
    if agent is None:
        print(f"Agent {agent_id} not found.")
        return

    log_file = agent.log_file
    if not log_file or not os.path.exists(log_file):
        print(f"Log file not found: {log_file}")
        return

    print(f"=== Logs for {agent_id} ({log_file}) ===")
    with open(log_file) as f:
        lines = f.readlines()
    # Show last 50 lines
    for line in lines[-50:]:
        print(line, end="")


def print_help():
    """Print CLI help."""
    print("Usage: python3 -m orchestrator <command> [args]")
    print()
    print("Commands:")
    print("  run               Start the orchestrator daemon")
    print("  status            Show orchestrator status")
    print("  list              List all tasks")
    print("  spawn <issue#>    Manually queue an issue")
    print("  stop <agent_id>   Kill a running agent")
    print("  logs <agent_id>   Show agent logs")
    print("  help              Show this help")
