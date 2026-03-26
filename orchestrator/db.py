"""
SQLite database layer for the autonomous agent orchestrator.

Design decisions:
- Each public function opens its own connection and closes it on return.
  This avoids shared-state bugs in a multi-threaded daemon and is safe
  because SQLite serializes writers internally.
- PARSE_DECLTYPES is enabled so TIMESTAMP columns are automatically
  converted to/from datetime objects.
- row_factory = sqlite3.Row gives dict-like column access by name.
- claim_task uses an atomic WHERE status='pending' guard so two threads
  cannot claim the same task simultaneously.
"""

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from .models import AgentProcess, AgentStatus, Task, TaskStatus, TaskType

# Module-level path set by init_db(); all other functions read this.
_db_path: str = ""


# ---------------------------------------------------------------------------
# Initialization
# ---------------------------------------------------------------------------


def init_db(db_path: str) -> None:
    """
    Initialize the database, creating tables if they do not exist.

    Also creates the parent directory for db_path if it does not exist,
    and stores db_path in the module-level variable for later use.

    Args:
        db_path: Absolute path to the SQLite database file.
    """
    global _db_path
    _db_path = db_path

    # Ensure the data directory exists before SQLite tries to create the file.
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    schema_file = Path(__file__).parent / "schema.sql"
    schema_sql = schema_file.read_text()

    conn = _get_connection()
    try:
        conn.executescript(schema_sql)
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _get_connection() -> sqlite3.Connection:
    """
    Open and return a new SQLite connection.

    Uses PARSE_DECLTYPES so that TIMESTAMP columns are automatically
    deserialized to datetime objects. Sets row_factory to sqlite3.Row
    for column-name-based access.

    Returns:
        An open sqlite3.Connection. Callers are responsible for closing it.
    """
    conn = sqlite3.connect(
        _db_path,
        detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
    )
    conn.row_factory = sqlite3.Row
    # Enforce foreign-key constraints on every connection.
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _row_to_task(row: sqlite3.Row) -> Task:
    """
    Convert a database row from the tasks table into a Task dataclass.

    Args:
        row: A sqlite3.Row from a SELECT on the tasks table.

    Returns:
        A populated Task instance.
    """
    return Task(
        id=row["id"],
        issue_number=row["issue_number"],
        title=row["title"],
        description=row["description"],
        status=TaskStatus(row["status"]),
        task_type=TaskType(row["task_type"]) if row["task_type"] else TaskType.ACTION,
        repo_owner=row["repo_owner"] or "",
        repo_name=row["repo_name"] or "",
        agent_id=row["agent_id"],
        branch_name=row["branch_name"],
        pr_url=row["pr_url"],
        pr_number=row["pr_number"],
        error=row["error"],
        retry_count=row["retry_count"] or 0,
        created_at=row["created_at"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
    )


def _row_to_agent(row: sqlite3.Row) -> AgentProcess:
    """
    Convert a database row from the agents table into an AgentProcess dataclass.

    Args:
        row: A sqlite3.Row from a SELECT on the agents table.

    Returns:
        A populated AgentProcess instance.
    """
    return AgentProcess(
        id=row["id"],
        task_id=row["task_id"],
        pid=row["pid"],
        status=AgentStatus(row["status"]),
        started_at=row["started_at"],
        last_heartbeat=row["last_heartbeat"],
        log_file=row["log_file"],
    )


# ---------------------------------------------------------------------------
# Task queries
# ---------------------------------------------------------------------------


def get_task_by_issue(issue_number: int, repo_owner: str = "", repo_name: str = "") -> Optional[Task]:
    """
    Retrieve the task associated with a GitHub issue number and repo.

    Args:
        issue_number: The GitHub issue number to look up.
        repo_owner: The GitHub owner/org name (default "" for backward compat).
        repo_name: The GitHub repo name (default "" for backward compat).

    Returns:
        A Task if one exists for this issue+repo, otherwise None.
    """
    conn = _get_connection()
    try:
        cursor = conn.execute(
            "SELECT * FROM tasks WHERE issue_number = ? AND repo_owner = ? AND repo_name = ?",
            (issue_number, repo_owner, repo_name),
        )
        row = cursor.fetchone()
        return _row_to_task(row) if row else None
    finally:
        conn.close()


def get_task(task_id: int) -> Optional[Task]:
    """
    Retrieve a task by its internal primary key.

    Args:
        task_id: The integer primary key of the task row.

    Returns:
        A Task if found, otherwise None.
    """
    conn = _get_connection()
    try:
        cursor = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))
        row = cursor.fetchone()
        return _row_to_task(row) if row else None
    finally:
        conn.close()


def create_task(issue_number: int, title: str, description: str, task_type: str = "action", repo_owner: str = "", repo_name: str = "") -> int:
    """
    Insert a new task row for a GitHub issue.

    Args:
        issue_number: The GitHub issue number (unique per repo).
        title: Issue title used for display and branch naming.
        description: Full issue body / description.
        task_type: Either 'action' (implement changes, open PR) or 'question'
                   (respond in issue only, no code changes).
        repo_owner: The GitHub owner/org name.
        repo_name: The GitHub repo name.

    Returns:
        The integer primary key (id) of the newly created task row.
    """
    conn = _get_connection()
    try:
        cursor = conn.execute(
            """
            INSERT INTO tasks (issue_number, repo_owner, repo_name, title, description, status, task_type, created_at)
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
            """,
            (issue_number, repo_owner, repo_name, title, description, task_type, datetime.utcnow()),
        )
        conn.commit()
        return cursor.lastrowid
    finally:
        conn.close()


def claim_task(task_id: int, agent_id: str) -> bool:
    """
    Atomically claim a pending task for an agent.

    Uses a WHERE status='pending' guard in the UPDATE statement so that
    only one agent can successfully claim any given task, even under
    concurrent access.

    Args:
        task_id: The task to claim.
        agent_id: Identifier of the claiming agent.

    Returns:
        True if the claim succeeded (rowcount == 1), False if the task was
        already claimed by someone else or does not exist.
    """
    conn = _get_connection()
    try:
        cursor = conn.execute(
            """
            UPDATE tasks
               SET status   = 'running',
                   agent_id = ?,
                   started_at = ?
             WHERE id = ?
               AND status = 'pending'
            """,
            (agent_id, datetime.utcnow(), task_id),
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def update_task(task_id: int, **kwargs) -> None:
    """
    Update arbitrary fields on a task row.

    Only keys that correspond to actual columns in the tasks table should
    be passed. Unrecognised keys are silently ignored to be safe.

    Args:
        task_id: The task to update.
        **kwargs: Column-name / value pairs to update.

    Example:
        update_task(42, branch_name="agent/issue-7-fix-login", pr_url="https://...")
    """
    if not kwargs:
        return

    allowed_columns = {
        "status", "task_type", "agent_id", "branch_name", "pr_url", "pr_number",
        "error", "retry_count", "started_at", "completed_at",
    }
    filtered = {k: v for k, v in kwargs.items() if k in allowed_columns}
    if not filtered:
        return

    set_clause = ", ".join(f"{col} = ?" for col in filtered)
    values = list(filtered.values()) + [task_id]

    conn = _get_connection()
    try:
        conn.execute(
            f"UPDATE tasks SET {set_clause} WHERE id = ?",
            values,
        )
        conn.commit()
    finally:
        conn.close()


def mark_task_done(task_id: int, pr_url: str, pr_number: int) -> None:
    """
    Transition a task to DONE and record the resulting pull request.

    Args:
        task_id: The task to mark complete.
        pr_url: Full URL of the opened pull request.
        pr_number: GitHub pull request number.
    """
    conn = _get_connection()
    try:
        conn.execute(
            """
            UPDATE tasks
               SET status       = 'done',
                   pr_url       = ?,
                   pr_number    = ?,
                   completed_at = ?
             WHERE id = ?
            """,
            (pr_url, pr_number, datetime.utcnow(), task_id),
        )
        conn.commit()
    finally:
        conn.close()


def mark_task_failed(task_id: int, error: str) -> None:
    """
    Transition a task to FAILED and record the error message.

    Args:
        task_id: The task that failed.
        error: Human-readable description of what went wrong.
    """
    conn = _get_connection()
    try:
        conn.execute(
            """
            UPDATE tasks
               SET status       = 'failed',
                   error        = ?,
                   completed_at = ?
             WHERE id = ?
            """,
            (error, datetime.utcnow(), task_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_pending_tasks(limit: int = 10) -> List[Task]:
    """
    Return up to `limit` tasks with status='pending', oldest first.

    Args:
        limit: Maximum number of tasks to return.

    Returns:
        A list of Task objects ordered by created_at ascending.
    """
    conn = _get_connection()
    try:
        cursor = conn.execute(
            "SELECT * FROM tasks WHERE status = 'pending' ORDER BY created_at ASC LIMIT ?",
            (limit,),
        )
        return [_row_to_task(row) for row in cursor.fetchall()]
    finally:
        conn.close()


def get_running_tasks() -> List[Task]:
    """
    Return all tasks currently in RUNNING state.

    Returns:
        A list of Task objects with status='running'.
    """
    conn = _get_connection()
    try:
        cursor = conn.execute(
            "SELECT * FROM tasks WHERE status = 'running' ORDER BY started_at ASC"
        )
        return [_row_to_task(row) for row in cursor.fetchall()]
    finally:
        conn.close()


def count_running_agents() -> int:
    """
    Return the number of agents currently in BUSY state.

    Used by the orchestrator to enforce max_concurrent_agents.

    Returns:
        Integer count of running agents.
    """
    conn = _get_connection()
    try:
        cursor = conn.execute(
            "SELECT COUNT(*) FROM agents WHERE status = 'busy'"
        )
        return cursor.fetchone()[0]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Agent queries
# ---------------------------------------------------------------------------


def create_agent(agent_id: str, task_id: int, pid: int, log_file: str) -> None:
    """
    Insert a new agent row when a subprocess is spawned.

    Args:
        agent_id: Unique identifier for this agent run (e.g. a UUID).
        task_id: The task this agent is working on.
        pid: Operating-system process ID of the agent subprocess.
        log_file: Absolute path to the agent's log file.
    """
    conn = _get_connection()
    try:
        now = datetime.utcnow()
        conn.execute(
            """
            INSERT INTO agents (id, task_id, pid, status, started_at, last_heartbeat, log_file)
            VALUES (?, ?, ?, 'busy', ?, ?, ?)
            """,
            (agent_id, task_id, pid, now, now, log_file),
        )
        conn.commit()
    finally:
        conn.close()


def get_agent(agent_id: str) -> Optional[AgentProcess]:
    """
    Retrieve an agent record by its identifier.

    Args:
        agent_id: The agent's unique identifier.

    Returns:
        An AgentProcess if found, otherwise None.
    """
    conn = _get_connection()
    try:
        cursor = conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,))
        row = cursor.fetchone()
        return _row_to_agent(row) if row else None
    finally:
        conn.close()


def mark_agent_dead(agent_id: str) -> None:
    """
    Transition an agent to DEAD status (process has exited or been killed).

    Args:
        agent_id: The agent to mark as dead.
    """
    conn = _get_connection()
    try:
        conn.execute(
            "UPDATE agents SET status = 'dead' WHERE id = ?",
            (agent_id,),
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Event log
# ---------------------------------------------------------------------------


def log_event(
    event_type: str,
    task_id: Optional[int] = None,
    agent_id: Optional[str] = None,
    details: Optional[str] = None,
) -> None:
    """
    Append an event to the immutable audit log.

    This is fire-and-forget; callers do not need to handle the returned value.

    Args:
        event_type: Short string categorising the event (e.g. 'task_created',
                    'agent_spawned', 'pr_opened', 'task_failed').
        task_id: Optional related task primary key.
        agent_id: Optional related agent identifier.
        details: Optional free-form detail string (e.g. JSON payload or error).
    """
    conn = _get_connection()
    try:
        conn.execute(
            """
            INSERT INTO events (timestamp, event_type, task_id, agent_id, details)
            VALUES (?, ?, ?, ?, ?)
            """,
            (datetime.utcnow(), event_type, task_id, agent_id, details),
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Retry helpers
# ---------------------------------------------------------------------------


def increment_retry(task_id: int) -> int:
    """
    Atomically increment the retry counter on a task.

    Args:
        task_id: The task whose retry_count should be incremented.

    Returns:
        The new retry_count value after incrementing.
    """
    conn = _get_connection()
    try:
        conn.execute(
            "UPDATE tasks SET retry_count = retry_count + 1 WHERE id = ?",
            (task_id,),
        )
        conn.commit()
        cursor = conn.execute(
            "SELECT retry_count FROM tasks WHERE id = ?",
            (task_id,),
        )
        row = cursor.fetchone()
        return row["retry_count"] if row else 0
    finally:
        conn.close()


def reset_task_to_pending(task_id: int) -> None:
    """
    Reset a failed task back to PENDING so the orchestrator will pick it up again.

    Clears agent_id, started_at, error, and pr fields while leaving
    retry_count intact (use increment_retry before calling this).

    Args:
        task_id: The task to reset.
    """
    conn = _get_connection()
    try:
        conn.execute(
            """
            UPDATE tasks
               SET status       = 'pending',
                   agent_id     = NULL,
                   branch_name  = NULL,
                   pr_url       = NULL,
                   pr_number    = NULL,
                   error        = NULL,
                   started_at   = NULL,
                   completed_at = NULL
             WHERE id = ?
            """,
            (task_id,),
        )
        conn.commit()
    finally:
        conn.close()
