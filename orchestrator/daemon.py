"""
Main daemon loop for the autonomous agent orchestrator.

Polls GitHub for issues with the trigger label, spawns agents to work on them,
reaps finished agents, handles success (PR creation) and failure (retry/mark failed),
and detects timed-out agents.
"""

import logging
import signal
import subprocess
import time
from typing import Dict

from . import agent as agent_module
from . import db
from .config import Config, load_config
from .github_api import GitHubAPI, GitHubAPIError
from .logging_setup import setup_logging
from .worktree import create_worktree, remove_worktree, slugify

logger = logging.getLogger(__name__)


class Daemon:
    """The orchestrator daemon that polls GitHub and manages agent lifecycle."""

    def __init__(self, config: Config):
        self.config = config
        self.github = GitHubAPI(
            config.github.owner,
            config.github.repo,
            config.github.token,
            config.github.api_base,
        )
        self.running_agents: Dict[str, subprocess.Popen] = {}
        self.shutdown_requested = False

    def run(self):
        """Main entry point. Initialize, then loop until shutdown."""
        # Initialize database
        db.init_db(self.config.orchestrator.db_path)

        # Setup signal handlers
        signal.signal(signal.SIGTERM, self._handle_shutdown)
        signal.signal(signal.SIGINT, self._handle_shutdown)

        # Verify GitHub token works (warn only — network may be temporarily unavailable)
        try:
            self.github.verify_token()
        except GitHubAPIError as e:
            logger.warning("GitHub token verification failed (will retry on first poll): %s", e)

        # Recover any orphaned tasks from previous run
        self._recover_state()

        logger.info(
            "Orchestrator started. Polling %s/%s every %ds. Max %d concurrent agents.",
            self.config.github.owner,
            self.config.github.repo,
            self.config.orchestrator.poll_interval_seconds,
            self.config.orchestrator.max_concurrent_agents,
        )

        while not self.shutdown_requested:
            try:
                self._poll_cycle()
            except Exception as e:
                logger.error("Error in poll cycle: %s", e, exc_info=True)

            # Interruptible sleep
            self._sleep(self.config.orchestrator.poll_interval_seconds)

        self._graceful_shutdown()

    def _poll_cycle(self):
        """One iteration of the main loop."""
        # 1. Discover new tasks from GitHub
        self._discover_new_tasks()

        # 2. Reap finished agents
        self._reap_finished_agents()

        # 3. Check for timed-out agents
        self._check_agent_timeouts()

        # 4. Spawn agents for pending tasks
        self._spawn_pending_agents()

    def _discover_new_tasks(self):
        """Poll GitHub for issues with trigger label, add new ones to DB."""
        try:
            issues = self.github.get_issues_by_label(self.config.labels.trigger)
        except GitHubAPIError as e:
            logger.warning("Failed to poll GitHub issues: %s", e)
            return

        for issue in issues:
            issue_number = issue["number"]
            existing = db.get_task_by_issue(issue_number)

            if existing is None:
                task_id = db.create_task(
                    issue_number=issue_number,
                    title=issue.get("title", ""),
                    description=issue.get("body", "") or "",
                )
                db.log_event(
                    "task_discovered",
                    task_id=task_id,
                    details=f"Issue #{issue_number}: {issue.get('title', '')}",
                )
                logger.info(
                    "Discovered new task: #%d %s",
                    issue_number,
                    issue.get("title", ""),
                )

    def _spawn_pending_agents(self):
        """Spawn agents for pending tasks, respecting concurrency limit."""
        running_count = len(self.running_agents)
        available_slots = self.config.orchestrator.max_concurrent_agents - running_count
        if available_slots <= 0:
            return

        pending = db.get_pending_tasks(limit=available_slots)
        for task in pending:
            try:
                self._spawn_one_agent(task)
            except Exception as e:
                logger.error(
                    "Failed to spawn agent for #%d: %s",
                    task.issue_number,
                    e,
                    exc_info=True,
                )
                db.mark_task_failed(task.id, str(e))
                try:
                    self.github.update_labels(
                        task.issue_number,
                        add=[self.config.labels.failed],
                        remove=[self.config.labels.trigger],
                    )
                except GitHubAPIError:
                    pass

    def _spawn_one_agent(self, task):
        """Spawn a single agent for a task."""
        # 1. Claim the task atomically
        agent_id_placeholder = f"agent-{task.issue_number}-{int(time.time())}"
        if not db.claim_task(task.id, agent_id_placeholder):
            logger.debug(
                "Could not claim task #%d (already claimed)", task.issue_number
            )
            return

        # 2. Update GitHub labels
        self.github.update_labels(
            task.issue_number,
            add=[self.config.labels.processing],
            remove=[self.config.labels.trigger],
        )

        # 3. Create worktree
        slug = slugify(task.title)
        worktree_path, branch_name = create_worktree(
            repo_root=self.config.orchestrator.repo_root,
            worktree_dir=self.config.orchestrator.worktree_dir,
            issue_number=task.issue_number,
            slug=slug,
            github_token=self.config.github.token,
            github_owner=self.config.github.owner,
            github_repo=self.config.github.repo,
            branch_prefix=self.config.agent.branch_prefix,
        )

        # 4. Spawn the claude agent
        agent_id, proc = agent_module.spawn_agent(
            task=task,
            config=self.config,
            worktree_path=worktree_path,
            branch_name=branch_name,
        )

        # 5. Update DB
        db.update_task(task.id, agent_id=agent_id, branch_name=branch_name)
        log_file = f"{self.config.orchestrator.log_dir}/{agent_id}.log"
        db.create_agent(agent_id, task.id, proc.pid, log_file)
        db.log_event("agent_spawned", task_id=task.id, agent_id=agent_id)

        # 6. Track in memory
        self.running_agents[agent_id] = proc
        logger.info("Spawned %s for issue #%d", agent_id, task.issue_number)

    def _reap_finished_agents(self):
        """Check for completed agent subprocesses and handle their results."""
        finished = agent_module.reap_agents(self.running_agents)
        for agent_id, returncode in finished:
            agent_info = db.get_agent(agent_id)
            if agent_info is None:
                logger.warning("Reaped unknown agent %s", agent_id)
                del self.running_agents[agent_id]
                continue

            task = db.get_task(agent_info.task_id)
            if task is None:
                logger.warning("Agent %s has no associated task", agent_id)
                del self.running_agents[agent_id]
                continue

            if returncode == 0:
                self._handle_agent_success(agent_id, task)
            else:
                self._handle_agent_failure(agent_id, task, returncode)

            # Remove from memory tracking
            del self.running_agents[agent_id]

    def _handle_agent_success(self, agent_id, task):
        """Agent exited 0. Create PR, update labels, clean up worktree."""
        try:
            # Create PR
            pr = self.github.create_pull_request(
                title=f"Agent: {task.title} (Closes #{task.issue_number})",
                body=self._build_pr_body(task),
                head=task.branch_name,
                base="main",
            )

            # Update labels
            self.github.update_labels(
                task.issue_number,
                add=[self.config.labels.done],
                remove=[self.config.labels.processing],
            )

            # Comment on issue
            self.github.add_issue_comment(
                task.issue_number,
                f"Agent completed work. PR #{pr['number']} is ready for review:"
                f" {pr['html_url']}",
            )

            # Update DB
            db.mark_task_done(task.id, pr["html_url"], pr["number"])
            db.mark_agent_dead(agent_id)
            db.log_event(
                "task_completed",
                task_id=task.id,
                agent_id=agent_id,
                details=f"PR #{pr['number']}: {pr['html_url']}",
            )

            logger.info(
                "Task #%d completed. PR: %s", task.issue_number, pr["html_url"]
            )

        except Exception as e:
            # Check if it's the "no commits" case — agent had nothing to do
            no_commits = (
                "no commits between" in str(e).lower()
                or "already exists" in str(e).lower()
            )
            if no_commits:
                logger.info(
                    "Agent for #%d found no new commits — nothing to PR, marking done.",
                    task.issue_number,
                )
                self.github.update_labels(
                    task.issue_number,
                    add=[self.config.labels.done],
                    remove=[self.config.labels.processing],
                )
                self.github.add_issue_comment(
                    task.issue_number,
                    "Agent ran but found no changes needed — repository is already in "
                    "the requested state.",
                )
                db.mark_task_done(task.id, "", None)
                db.mark_agent_dead(agent_id)
                db.log_event(
                    "task_completed",
                    task_id=task.id,
                    agent_id=agent_id,
                    details="No commits — nothing to PR",
                )
            else:
                logger.error(
                    "Post-success handling failed for #%d: %s",
                    task.issue_number,
                    e,
                    exc_info=True,
                )
                db.mark_task_failed(
                    task.id, f"Agent succeeded but PR creation failed: {e}"
                )
                db.mark_agent_dead(agent_id)

        # Clean up worktree (best effort)
        try:
            remove_worktree(
                self.config.orchestrator.repo_root,
                self.config.orchestrator.worktree_dir,
                task.issue_number,
            )
        except Exception as e:
            logger.warning(
                "Worktree cleanup failed for #%d: %s", task.issue_number, e
            )

    def _handle_agent_failure(self, agent_id, task, returncode):
        """Agent exited non-zero. Retry or mark as permanently failed."""
        new_retry = db.increment_retry(task.id)

        if new_retry < self.config.agent.max_retries:
            # Retry
            db.reset_task_to_pending(task.id)
            try:
                self.github.update_labels(
                    task.issue_number,
                    add=[self.config.labels.trigger],
                    remove=[self.config.labels.processing],
                )
            except GitHubAPIError:
                pass
            logger.info(
                "Task #%d failed (exit %d), will retry (%d/%d)",
                task.issue_number,
                returncode,
                new_retry,
                self.config.agent.max_retries,
            )
        else:
            # Permanent failure
            error_msg = (
                f"Agent exited with code {returncode} after {new_retry} retries"
            )
            db.mark_task_failed(task.id, error_msg)
            try:
                self.github.update_labels(
                    task.issue_number,
                    add=[self.config.labels.failed],
                    remove=[self.config.labels.processing],
                )
                self.github.add_issue_comment(
                    task.issue_number,
                    f"Agent failed after {new_retry} attempts. Exit code:"
                    f" {returncode}. Check logs for details.",
                )
            except GitHubAPIError:
                pass
            logger.error(
                "Task #%d permanently failed after %d retries",
                task.issue_number,
                new_retry,
            )

        db.mark_agent_dead(agent_id)
        db.log_event(
            "task_failed",
            task_id=task.id,
            agent_id=agent_id,
            details=f"exit_code={returncode} retry={new_retry}",
        )

        # Clean up worktree (best effort)
        try:
            remove_worktree(
                self.config.orchestrator.repo_root,
                self.config.orchestrator.worktree_dir,
                task.issue_number,
            )
        except Exception:
            pass

    def _check_agent_timeouts(self):
        """Kill agents that have exceeded the timeout."""
        for agent_id, proc in list(self.running_agents.items()):
            agent_info = db.get_agent(agent_id)
            if agent_info is None or agent_info.started_at is None:
                continue

            elapsed = time.time() - agent_info.started_at.timestamp()
            if elapsed > self.config.agent.timeout_seconds:
                logger.warning(
                    "Agent %s timed out after %ds (limit %ds)",
                    agent_id,
                    int(elapsed),
                    self.config.agent.timeout_seconds,
                )
                agent_module.kill_agent(proc.pid)
                # The next reap cycle will handle the exit

    def _recover_state(self):
        """On startup, find tasks marked 'running' with no live process."""
        running_tasks = db.get_running_tasks()
        for task in running_tasks:
            logger.warning(
                "Found orphaned running task #%d (agent %s) from previous run",
                task.issue_number,
                task.agent_id,
            )
            db.mark_task_failed(
                task.id, "Orphaned from previous orchestrator run"
            )
            if task.agent_id:
                db.mark_agent_dead(task.agent_id)
            db.log_event(
                "task_recovered",
                task_id=task.id,
                details="Marked failed on startup recovery",
            )

    def _build_pr_body(self, task):
        """Build the PR body markdown."""
        return (
            f"## Automated PR\n\n"
            f"This PR was created by an autonomous agent for issue"
            f" #{task.issue_number}.\n\n"
            f"### Issue\n"
            f"Closes #{task.issue_number}\n\n"
            f"### Changes\n"
            f"See commits on this branch for details.\n\n"
            f"---\n"
            f"_Generated by orchestrator agent_"
        )

    def _handle_shutdown(self, signum, frame):
        """Signal handler for SIGTERM/SIGINT."""
        logger.info("Shutdown signal received (signal %d)", signum)
        self.shutdown_requested = True

    def _graceful_shutdown(self):
        """Wait for running agents, then exit."""
        if not self.running_agents:
            logger.info("No running agents. Shutting down.")
            return

        logger.info(
            "Waiting for %d running agent(s) to finish...", len(self.running_agents)
        )

        # Give agents 60 seconds to finish
        deadline = time.time() + 60
        while self.running_agents and time.time() < deadline:
            finished = agent_module.reap_agents(self.running_agents)
            for agent_id, returncode in finished:
                logger.info(
                    "Agent %s exited during shutdown (code %d)", agent_id, returncode
                )
                del self.running_agents[agent_id]
            if self.running_agents:
                time.sleep(1)

        # Kill any remaining agents
        for agent_id, proc in self.running_agents.items():
            logger.warning("Force-killing agent %s on shutdown", agent_id)
            agent_module.kill_agent(proc.pid)

        logger.info("Orchestrator shutdown complete.")

    def _sleep(self, seconds):
        """Sleep that can be interrupted by shutdown_requested."""
        for _ in range(seconds * 2):  # Check every 0.5s
            if self.shutdown_requested:
                return
            time.sleep(0.5)
