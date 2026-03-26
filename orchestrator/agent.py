"""
Claude Code subprocess spawner for the autonomous agent orchestrator.

Handles spawning, monitoring (reaping), and killing agent subprocesses.
Each agent is a Claude Code CLI invocation running in a git worktree.
"""

import logging
import os
import signal
import subprocess
import time
from typing import Dict, List, Tuple

from .config import Config
from .models import Task
from .prompts import build_agent_prompt, build_question_prompt

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Spawn
# ---------------------------------------------------------------------------


def spawn_agent(
    task: Task,
    config: Config,
    worktree_path: str,
    branch_name: str,
    is_question: bool = False,
) -> Tuple[str, subprocess.Popen]:
    """Spawn a Claude Code agent subprocess for a task.

    The agent runs the expanded ``clz`` alias command:

        CHOKIDAR_USEPOLLING=1 CLAUDE_CONFIG_DIR=<config_dir>
        <claude_binary> --dangerously-skip-permissions
        -p --model <model> "$AGENT_PROMPT"

    Because subprocess cannot expand shell aliases, the command is executed
    via ``/bin/bash -c``.  The prompt is delivered through the ``AGENT_PROMPT``
    environment variable to avoid all shell-quoting issues with special
    characters that may appear in issue titles or descriptions.

    The subprocess is started in a new process group (``os.setsid``) so that
    ``kill_agent`` can signal the entire tree, not just the top-level bash
    process.

    Stdout and stderr are both redirected to a per-agent log file located in
    ``config.orchestrator.log_dir``.

    Args:
        task: The Task to work on.
        config: The Config object (provides binary path, config dir, model, log dir).
        worktree_path: Filesystem path to the git worktree where the agent runs.
                      For question tasks, this is the repo root (no worktree created).
        branch_name: The git branch name pre-created in the worktree.
                    For question tasks, this may be a dummy value.
        is_question: If True, the agent is answering a question (no code changes).
                    Uses build_question_prompt instead of build_agent_prompt.

    Returns:
        Tuple of (agent_id, Popen process).
        ``agent_id`` is a string of the form ``"agent-<issue_number>-<unix_ts>"``.
    """
    agent_id = f"agent-{task.issue_number}-{int(time.time())}"
    if is_question:
        agent_id = f"question-{task.issue_number}-{int(time.time())}"

    # Build the natural-language prompt the agent will act on.
    if is_question:
        prompt = build_question_prompt(
            issue_number=task.issue_number,
            title=task.title,
            description=task.description or "",
        )
    else:
        prompt = build_agent_prompt(
            issue_number=task.issue_number,
            title=task.title,
            description=task.description or "",
            branch_name=branch_name,
        )

    # Absolute path to this agent's log file.
    log_file = os.path.join(config.orchestrator.log_dir, f"{agent_id}.log")

    # Build the shell command string.  The prompt is referenced as "$AGENT_PROMPT"
    # so that no quoting of the prompt content is needed in the command string
    # itself — the shell expands it from the environment.
    shell_cmd = (
        f'CHOKIDAR_USEPOLLING=1 '
        f'CLAUDE_CONFIG_DIR={config.agent.claude_config_dir} '
        f'{config.agent.claude_binary} --dangerously-skip-permissions '
        f'-p --model {config.agent.model} "$AGENT_PROMPT"'
    )
    cmd = ["/bin/bash", "-c", shell_cmd]

    # Inherit the current process environment, then layer in overrides.
    env = os.environ.copy()
    env["AGENT_PROMPT"] = prompt
    # Suppress any interactive TTY prompts that tools might show.
    env["CI"] = "true"

    logger.info(
        "Spawning agent %s for issue #%d in %s",
        agent_id,
        task.issue_number,
        worktree_path,
    )
    # Log the command without the prompt content to keep logs readable.
    logger.debug("Agent command: %s", cmd[:2] + ["<prompt via $AGENT_PROMPT>"])
    logger.debug("Agent log file: %s", log_file)

    # Ensure the log directory exists before opening the file.
    os.makedirs(os.path.dirname(log_file), exist_ok=True)

    # Both stdout and stderr go to the same log file so tail -f is easy.
    log_fh = open(log_file, "w")  # noqa: WPS515 — intentionally left open for Popen

    proc = subprocess.Popen(
        cmd,
        cwd=worktree_path,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        env=env,
        # os.setsid creates a new process group, letting kill_agent send
        # signals to the bash process and all children it spawns.
        preexec_fn=os.setsid,
    )

    logger.info(
        "Agent %s spawned (PID %d) for issue #%d",
        agent_id,
        proc.pid,
        task.issue_number,
    )

    return agent_id, proc


# ---------------------------------------------------------------------------
# Reap (non-blocking poll)
# ---------------------------------------------------------------------------


def reap_agents(
    running_agents: Dict[str, subprocess.Popen],
) -> List[Tuple[str, int]]:
    """Non-blocking check for finished agent subprocesses.

    Calls ``poll()`` on each tracked process.  Processes that are still
    running return ``None`` from ``poll()`` and are left untouched.

    The caller is responsible for removing finished processes from
    ``running_agents`` after inspecting the returned list.

    Args:
        running_agents: Dict mapping agent_id -> Popen process.

    Returns:
        List of ``(agent_id, return_code)`` tuples for agents that have
        finished.  The dict is NOT mutated here — caller handles removal.
    """
    finished: List[Tuple[str, int]] = []

    for agent_id, proc in running_agents.items():
        returncode = proc.poll()
        if returncode is not None:
            logger.info(
                "Agent %s exited with code %d",
                agent_id,
                returncode,
            )
            finished.append((agent_id, returncode))

    return finished


# ---------------------------------------------------------------------------
# Kill (graceful then forceful)
# ---------------------------------------------------------------------------


def kill_agent(pid: int) -> None:
    """Kill an agent process group with a SIGTERM / SIGKILL two-step.

    Sends SIGTERM to the entire process group identified by ``pid``.  If the
    process has not exited after 10 seconds (polled every 500 ms), escalates
    to SIGKILL.

    ``ProcessLookupError`` is silently swallowed at each step because the
    process may have exited between the signal and the follow-up check.

    Args:
        pid: The process ID of the root agent process (i.e. the bash shell
             started by :func:`spawn_agent`).
    """
    # --- SIGTERM ---
    try:
        pgid = os.getpgid(pid)
        logger.info(
            "Sending SIGTERM to agent process group %d (PID %d)", pgid, pid
        )
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        logger.debug("Agent PID %d already gone before SIGTERM", pid)
        return

    # Wait up to 10 seconds (20 × 0.5 s) for graceful shutdown.
    for _ in range(20):
        time.sleep(0.5)
        try:
            # Signal 0 tests process existence without sending a real signal.
            os.kill(pid, 0)
        except ProcessLookupError:
            logger.debug("Agent PID %d terminated gracefully", pid)
            return

    # --- SIGKILL ---
    try:
        pgid = os.getpgid(pid)
        logger.warning(
            "Agent PID %d did not terminate after SIGTERM; sending SIGKILL", pid
        )
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        # Exited in the window between the last poll and the SIGKILL attempt.
        logger.debug("Agent PID %d terminated between SIGTERM poll and SIGKILL", pid)
