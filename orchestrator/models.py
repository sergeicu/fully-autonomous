"""
Data models for the GitHub Issue-driven autonomous agent orchestrator.

These dataclasses represent the core domain objects: Tasks (work items derived
from GitHub issues) and AgentProcesses (running Claude Code agent subprocesses).
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


class TaskStatus(str, Enum):
    """Lifecycle states for a task derived from a GitHub issue."""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class TaskType(str, Enum):
    """Type of task derived from a GitHub issue label."""

    ACTION = "action"     # agent::ready - implement changes, PR
    QUESTION = "question"  # agent::question - just respond in issue


class AgentStatus(str, Enum):
    """Lifecycle states for a spawned agent subprocess."""

    BUSY = "busy"
    DEAD = "dead"


@dataclass
class Task:
    """
    Represents a unit of work derived from a GitHub issue.

    A task moves through states: PENDING -> RUNNING -> DONE | FAILED.
    On failure it may be retried up to max_retries times, cycling back to PENDING.

    The task_type field distinguishes between ACTION tasks (implement changes,
    open PR) and QUESTION tasks (respond in issue only, no code changes).

    The repo_owner and repo_name fields identify which GitHub repository this
    task belongs to, enabling the orchestrator to watch multiple repos.
    """

    id: int
    issue_number: int
    title: str
    description: str
    status: TaskStatus = TaskStatus.PENDING
    task_type: TaskType = TaskType.ACTION
    repo_owner: str = ""   # GitHub owner/org for this task's repo
    repo_name: str = ""    # GitHub repo name for this task
    agent_id: Optional[str] = None
    branch_name: Optional[str] = None
    pr_url: Optional[str] = None
    pr_number: Optional[int] = None
    error: Optional[str] = None
    retry_count: int = 0
    created_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


@dataclass
class AgentProcess:
    """
    Represents a spawned Claude Code agent subprocess working on a task.

    Tracks the OS-level PID, log file location, and heartbeat timestamp
    so the orchestrator can detect stalled or dead agents.
    """

    id: str
    task_id: int
    pid: int
    status: AgentStatus = AgentStatus.BUSY
    started_at: Optional[datetime] = None
    last_heartbeat: Optional[datetime] = None
    log_file: Optional[str] = None
