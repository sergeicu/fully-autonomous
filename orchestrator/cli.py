"""
CLI interface for the autonomous agent orchestrator.

Provides commands: status, list, spawn, stop, logs, quit, restart
"""

import os
import signal as _signal
import sqlite3
import subprocess
import sys
import time

from . import db
from .config import Config


def _orchestrator_pid_file(repo_root: str) -> str:
    """Return the path to the orchestrator PID file."""
    return os.path.join(repo_root, "data", "orchestrator.pid")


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
            print("Usage: python3 -m orchestrator spawn <owner/repo> <issue_number>")
            sys.exit(1)
        if len(args) < 3:
            print("Usage: python3 -m orchestrator spawn <owner/repo> <issue_number>")
            sys.exit(1)
        owner_repo = args[1]
        try:
            issue_number = int(args[2])
        except ValueError:
            print(f"Error: issue_number must be an integer, got: {args[2]}")
            sys.exit(1)
        manual_spawn(owner_repo, issue_number, config)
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
    elif cmd == "quit":
        quit_orchestrator(config)
    elif cmd == "restart":
        restart_orchestrator(config)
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

    # Show watched repos
    repo_names = [f"{r.owner}/{r.repo}" for r in config.github.repos]

    print("ORCHESTRATOR STATUS")
    print("=" * 40)
    print(f"Repositories: {', '.join(repo_names)}")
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
                f" - {task.title} ({task.repo_owner}/{task.repo_name})"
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
        f"{'#':>5} {'Repo':>20} {'Status':>10} {'Retries':>7} {'Title':<30} {'PR':<10}"
    )
    print("-" * 90)
    for t in tasks:
        pr = f"PR#{t['pr_number']}" if t["pr_number"] else ""
        title = (t["title"] or "")[:30]
        repo = f"{t['repo_owner']}/{t['repo_name']}" if t['repo_owner'] else "unknown"
        print(
            f"#{t['issue_number']:>4} {repo:>20} {t['status']:>10}"
            f" {t['retry_count']:>7} {title:<30} {pr:<10}"
        )


def manual_spawn(owner_repo: str, issue_number: int, config: Config):
    """Manually queue an issue for agent processing.

    Args:
        owner_repo: GitHub owner/repo string (e.g. "sergeicu/my-project")
        issue_number: The GitHub issue number
    """
    db.init_db(config.orchestrator.db_path)

    # Parse owner/repo
    parts = owner_repo.split("/")
    if len(parts) != 2:
        print(f"Error: owner/repo must be in 'owner/repo' format, got: {owner_repo}")
        sys.exit(1)
    owner, repo = parts

    # Verify repo is configured
    matching_repos = [r for r in config.github.repos if r.owner == owner and r.repo == repo]
    if not matching_repos:
        print(f"Error: repo {owner_repo} is not configured.")
        print("Configured repos:")
        for r in config.github.repos:
            print(f"  - {r.owner}/{r.repo}")
        sys.exit(1)

    existing = db.get_task_by_issue(issue_number, owner, repo)
    if existing:
        print(
            f"Task for issue #{issue_number} in {owner_repo} already exists"
            f" (status: {existing.status})"
        )
        if existing.status in ("done", "failed"):
            print("Resetting to pending for re-processing...")
            db.reset_task_to_pending(existing.id)
            print("Done. The daemon will pick it up on the next cycle.")
        return

    task_id = db.create_task(
        issue_number, f"Manual spawn #{issue_number}", "",
        repo_owner=owner, repo_name=repo,
    )
    print(
        f"Task created (id={task_id}) for issue #{issue_number} in {owner_repo}."
        " The daemon will pick it up on the next cycle."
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


def quit_orchestrator(config: Config):
    """Send SIGTERM to the orchestrator daemon, wait for graceful shutdown."""
    pid_file = _orchestrator_pid_file(config.orchestrator.repo_root)

    if not os.path.exists(pid_file):
        print("Orchestrator is not running (PID file not found).")
        return

    with open(pid_file) as f:
        pid = int(f.read().strip())

    # Check if actually running
    try:
        os.kill(pid, 0)
    except OSError:
        print(f"Orchestrator is not running (PID $pid not found).")
        os.remove(pid_file)
        return

    print(f"Sending SIGTERM to orchestrator (PID $pid)...")
    os.kill(pid, _signal.SIGTERM)

    # Wait up to 10 seconds for graceful shutdown
    for _ in range(20):
        time.sleep(0.5)
        try:
            os.kill(pid, 0)
        except OSError:
            # Process has exited
            break
    else:
        # Still running after 10 seconds — SIGKILL
        print("Orchestrator did not exit gracefully, sending SIGKILL...")
        try:
            os.kill(pid, _signal.SIGKILL)
            time.sleep(0.5)
        except OSError:
            pass

    # Clean up PID file
    if os.path.exists(pid_file):
        os.remove(pid_file)
    print("Orchestrator stopped.")


def restart_orchestrator(config: Config):
    """Stop the orchestrator if running, then restart it via run.sh."""
    pid_file = _orchestrator_pid_file(config.orchestrator.repo_root)

    # Check if running and stop it
    if os.path.exists(pid_file):
        with open(pid_file) as f:
            pid = int(f.read().strip())
        try:
            os.kill(pid, 0)
            print(f"Stopping orchestrator (PID $pid)...")
            os.kill(pid, _signal.SIGTERM)
            # Wait for graceful shutdown
            for _ in range(20):
                time.sleep(0.5)
                try:
                    os.kill(pid, 0)
                except OSError:
                    break
            else:
                os.kill(pid, _signal.SIGKILL)
                time.sleep(0.5)
        except OSError:
            pass
        if os.path.exists(pid_file):
            os.remove(pid_file)
    else:
        print("Orchestrator not running, starting fresh...")

    # Remove stale PID file if it exists
    if os.path.exists(pid_file):
        os.remove(pid_file)

    # Restart via run.sh (blocks)
    run_sh = os.path.join(config.orchestrator.repo_root, "run.sh")
    print("Restarting orchestrator via run.sh...")
    subprocess.run([run_sh])


def print_help():
    """Print CLI help."""
    print("Usage: python3 -m orchestrator <command> [args]")
    print()
    print("Commands:")
    print("  run                            Start the orchestrator daemon")
    print("  status                         Show orchestrator status")
    print("  list                           List all tasks")
    print("  spawn <owner/repo> <issue#>    Manually queue an issue")
    print("  stop <agent_id>                Kill a running agent")
    print("  logs <agent_id>                Show agent logs")
    print("  quit                           Stop the orchestrator daemon gracefully")
    print("  restart                        Stop and restart the orchestrator daemon")
    print("  help                           Show this help")
