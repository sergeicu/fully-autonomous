"""
Main daemon loop for the autonomous agent orchestrator.

Polls GitHub for issues with the trigger label, spawns agents to work on them,
reaps finished agents, handles success (PR creation) and failure (retry/mark failed),
and detects timed-out agents.
"""

import logging
import os
import signal
import subprocess
import time
from typing import Dict

from . import agent as agent_module
from . import db
from .config import Config, load_config
from .github_api import GitHubAPI, GitHubAPIError
from .logging_setup import setup_logging
from .models import TaskType
from .worktree import create_worktree, remove_worktree, slugify

logger = logging.getLogger(__name__)


class Daemon:
    """The orchestrator daemon that polls GitHub and manages agent lifecycle."""

    def __init__(self, config: Config):
        self.config = config
        # Create a GitHubAPI client for each repo, keyed by "owner/repo"
        self.github_clients: Dict[str, GitHubAPI] = {}
        self.repo_local_paths: Dict[str, str] = {}  # owner/repo -> local_path
        for repo_cfg in config.github.repos:
            key = f"{repo_cfg.owner}/{repo_cfg.repo}"
            self.github_clients[key] = GitHubAPI(
                repo_cfg.owner,
                repo_cfg.repo,
                config.github.token,
                config.github.api_base,
            )
            self.repo_local_paths[key] = repo_cfg.local_path
        self.running_agents: Dict[str, subprocess.Popen] = {}
        self.shutdown_requested = False

    def _get_github(self, repo_owner: str, repo_name: str) -> GitHubAPI:
        """Get the GitHubAPI client for a given repo."""
        key = f"{repo_owner}/{repo_name}"
        return self.github_clients.get(key)

    def _get_local_path(self, repo_owner: str, repo_name: str) -> str:
        """Get the local path for a given repo."""
        key = f"{repo_owner}/{repo_name}"
        return self.repo_local_paths.get(key, self.config.orchestrator.repo_root)

    def run(self):
        """Main entry point. Initialize, then loop until shutdown."""
        # Initialize database
        db.init_db(self.config.orchestrator.db_path)

        # Setup signal handlers
        signal.signal(signal.SIGTERM, self._handle_shutdown)
        signal.signal(signal.SIGINT, self._handle_shutdown)

        # Verify GitHub token works (warn only — network may be temporarily unavailable)
        try:
            first_client = next(iter(self.github_clients.values()))
            first_client.verify_token()
        except GitHubAPIError as e:
            logger.warning("GitHub token verification failed (will retry on first poll): %s", e)

        # Recover any orphaned tasks from previous run
        self._recover_state()

        repo_names = [f"{r.owner}/{r.repo}" for r in self.config.github.repos]
        logger.info(
            "Orchestrator started. Polling %s every %ds. Max %d concurrent agents.",
            ", ".join(repo_names),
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
        """Poll all configured GitHub repos for issues with trigger or question label."""
        for repo_cfg in self.config.github.repos:
            repo_key = f"{repo_cfg.owner}/{repo_cfg.repo}"
            github = self.github_clients[repo_key]

            try:
                ready_issues = github.get_issues_by_label(self.config.labels.trigger)
                question_issues = github.get_issues_by_label(self.config.labels.question)
            except GitHubAPIError as e:
                logger.warning("Failed to poll GitHub repo %s: %s", repo_key, e)
                continue

            # Process agent::ready (action) issues
            for issue in ready_issues:
                issue_number = issue["number"]
                existing = db.get_task_by_issue(issue_number, repo_cfg.owner, repo_cfg.repo)

                if existing is None:
                    task_id = db.create_task(
                        issue_number=issue_number,
                        title=issue.get("title", ""),
                        description=issue.get("body", "") or "",
                        task_type="action",
                        repo_owner=repo_cfg.owner,
                        repo_name=repo_cfg.repo,
                    )
                    db.log_event(
                        "task_discovered",
                        task_id=task_id,
                        details=f"Issue #{issue_number} in {repo_key}: {issue.get('title', '')} [action]",
                    )
                    logger.info(
                        "Discovered new action task: #%d in %s - %s",
                        issue_number,
                        repo_key,
                        issue.get("title", ""),
                    )

            # Process agent::question issues
            for issue in question_issues:
                issue_number = issue["number"]
                existing = db.get_task_by_issue(issue_number, repo_cfg.owner, repo_cfg.repo)

                if existing is None:
                    task_id = db.create_task(
                        issue_number=issue_number,
                        title=issue.get("title", ""),
                        description=issue.get("body", "") or "",
                        task_type="question",
                        repo_owner=repo_cfg.owner,
                        repo_name=repo_cfg.repo,
                    )
                    db.log_event(
                        "task_discovered",
                        task_id=task_id,
                        details=f"Issue #{issue_number} in {repo_key}: {issue.get('title', '')} [question]",
                    )
                    logger.info(
                        "Discovered new question task: #%d in %s - %s",
                        issue_number,
                        repo_key,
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
                if task.task_type == TaskType.QUESTION:
                    self._spawn_question_agent(task)
                else:
                    self._spawn_one_agent(task)
            except Exception as e:
                logger.error(
                    "Failed to spawn agent for #%d in %s/%s: %s",
                    task.issue_number,
                    task.repo_owner,
                    task.repo_name,
                    e,
                    exc_info=True,
                )
                db.mark_task_failed(task.id, str(e))
                try:
                    github = self._get_github(task.repo_owner, task.repo_name)
                    if github is None:
                        continue
                    # Remove appropriate trigger label based on task type
                    if task.task_type == TaskType.QUESTION:
                        remove_label = self.config.labels.question
                    else:
                        remove_label = self.config.labels.trigger
                    github.update_labels(
                        task.issue_number,
                        add=[self.config.labels.failed],
                        remove=[remove_label],
                    )
                except GitHubAPIError:
                    pass

    def _spawn_one_agent(self, task):
        """Spawn a single agent for an action task (implements changes, opens PR)."""
        # 1. Claim the task atomically
        agent_id_placeholder = f"agent-{task.issue_number}-{int(time.time())}"
        if not db.claim_task(task.id, agent_id_placeholder):
            logger.debug(
                "Could not claim task #%d (already claimed)", task.issue_number
            )
            return

        # Get correct GitHub client and local path for this task's repo
        github = self._get_github(task.repo_owner, task.repo_name)
        local_path = self._get_local_path(task.repo_owner, task.repo_name)

        # 2. Update GitHub labels
        github.update_labels(
            task.issue_number,
            add=[self.config.labels.processing],
            remove=[self.config.labels.trigger],
        )

        # 3. Create worktree inside the target repo's local clone
        slug = slugify(task.title)
        worktree_base = os.path.join(local_path, "worktrees")
        worktree_path, branch_name = create_worktree(
            repo_root=local_path,
            worktree_dir=worktree_base,
            issue_number=task.issue_number,
            slug=slug,
            github_token=self.config.github.token,
            github_owner=task.repo_owner,
            github_repo=task.repo_name,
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
        logger.info(
            "Spawned %s for issue #%d in %s/%s",
            agent_id, task.issue_number, task.repo_owner, task.repo_name,
        )

    def _spawn_question_agent(self, task):
        """Spawn a single agent for a question task (respond in issue, no code changes).

        Unlike action tasks, question tasks do NOT create a git worktree or branch.
        The agent runs in the target repo's local clone and is asked to just answer the question.
        """
        # 1. Claim the task atomically
        agent_id_placeholder = f"question-{task.issue_number}-{int(time.time())}"
        if not db.claim_task(task.id, agent_id_placeholder):
            logger.debug(
                "Could not claim task #%d (already claimed)", task.issue_number
            )
            return

        # Get correct GitHub client and local path for this task's repo
        github = self._get_github(task.repo_owner, task.repo_name)
        local_path = self._get_local_path(task.repo_owner, task.repo_name)

        # 2. Update GitHub labels
        github.update_labels(
            task.issue_number,
            add=[self.config.labels.processing],
            remove=[self.config.labels.question],
        )

        # 3. No worktree creation for question tasks - use repo root directly
        worktree_path = local_path
        # Dummy branch name (not used for questions but keeps API consistent)
        branch_name = f"question/{task.issue_number}"

        # 4. Spawn the claude agent (is_question=True)
        agent_id, proc = agent_module.spawn_agent(
            task=task,
            config=self.config,
            worktree_path=worktree_path,
            branch_name=branch_name,
            is_question=True,
        )

        # 5. Update DB
        db.update_task(task.id, agent_id=agent_id, branch_name=None)
        log_file = f"{self.config.orchestrator.log_dir}/{agent_id}.log"
        db.create_agent(agent_id, task.id, proc.pid, log_file)
        db.log_event("agent_spawned", task_id=task.id, agent_id=agent_id)

        # 6. Track in memory
        self.running_agents[agent_id] = proc
        logger.info(
            "Spawned question agent %s for issue #%d in %s/%s",
            agent_id, task.issue_number, task.repo_owner, task.repo_name,
        )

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
        """Agent exited 0. Handle success based on task type.

        For action tasks: Create PR, update labels, clean up worktree.
        For question tasks: Post agent response as comment, mark done.
        """
        if task.task_type == TaskType.QUESTION:
            self._handle_question_success(agent_id, task)
        else:
            self._handle_action_success(agent_id, task)

    def _handle_question_success(self, agent_id, task):
        """Handle successful question task: post agent's response as a comment."""
        # Get the correct GitHub client for this task's repo
        github = self._get_github(task.repo_owner, task.repo_name)

        # Get agent info for log file path
        agent_info = db.get_agent(agent_id)
        log_file = agent_info.log_file if agent_info else None

        # Read the agent's response from the log file
        response_text = ""
        if log_file:
            try:
                with open(log_file, "r") as f:
                    response_text = f.read()
            except Exception as e:
                logger.warning("Could not read agent log file for #%d: %s", task.issue_number, e)

        # Build the response comment
        if response_text.strip():
            comment_body = (
                f"## Answer from AI Assistant\n\n"
                f"{response_text.strip()}\n\n"
                f"---\n"
                f"_This response was generated by an AI agent (question mode)._"
            )
        else:
            comment_body = (
                "_The agent completed but no response content was captured. "
                "Check the agent logs for details._"
            )

        try:
            # Update labels
            github.update_labels(
                task.issue_number,
                add=[self.config.labels.done],
                remove=[self.config.labels.processing],
            )

            # Post response as comment on issue
            github.add_issue_comment(
                task.issue_number,
                comment_body,
            )

            # Update DB
            db.mark_task_done(task.id, "", None)
            db.mark_agent_dead(agent_id)
            db.log_event(
                "task_completed",
                task_id=task.id,
                agent_id=agent_id,
                details="Question answered via issue comment",
            )

            logger.info(
                "Question task #%d answered successfully.", task.issue_number
            )

        except Exception as e:
            logger.error(
                "Post-success handling failed for question #%d: %s",
                task.issue_number,
                e,
                exc_info=True,
            )
            if github:
                github.update_labels(
                    task.issue_number,
                    add=[self.config.labels.failed],
                    remove=[self.config.labels.processing],
                )
                github.add_issue_comment(
                    task.issue_number,
                    f"Agent answered but failed to post response: {e}",
                )
            db.mark_task_failed(
                task.id, f"Question answered but failed to post comment: {e}"
            )
            db.mark_agent_dead(agent_id)

    def _handle_action_success(self, agent_id, task):
        """Handle successful action task: create PR, update labels, clean up worktree."""
        # Get the correct GitHub client and local path for this task's repo
        github = self._get_github(task.repo_owner, task.repo_name)
        local_path = self._get_local_path(task.repo_owner, task.repo_name)

        try:
            # Create PR
            pr = github.create_pull_request(
                title=f"Agent: {task.title} (Closes #{task.issue_number})",
                body=self._build_pr_body(task),
                head=task.branch_name,
                base="main",
            )

            # Update labels
            github.update_labels(
                task.issue_number,
                add=[self.config.labels.done],
                remove=[self.config.labels.processing],
            )

            # Comment on issue
            github.add_issue_comment(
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
                "Task #%d completed in %s/%s. PR: %s",
                task.issue_number, task.repo_owner, task.repo_name, pr["html_url"],
            )

        except Exception as e:
            # Check if it's the "no commits" case — agent had nothing to do
            no_commits = (
                "no commits between" in str(e).lower()
                or "already exists" in str(e).lower()
            )
            if no_commits:
                logger.info(
                    "Agent for #%d in %s/%s found no new commits — nothing to PR, marking done.",
                    task.issue_number, task.repo_owner, task.repo_name,
                )
                github.update_labels(
                    task.issue_number,
                    add=[self.config.labels.done],
                    remove=[self.config.labels.processing],
                )
                github.add_issue_comment(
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
                    "Post-success handling failed for #%d in %s/%s: %s",
                    task.issue_number, task.repo_owner, task.repo_name, e,
                    exc_info=True,
                )
                github.update_labels(
                    task.issue_number,
                    add=[self.config.labels.failed],
                    remove=[self.config.labels.processing],
                )
                github.add_issue_comment(
                    task.issue_number,
                    f"Agent completed but failed to create PR: {e}",
                )
                db.mark_task_failed(
                    task.id, f"Agent succeeded but PR creation failed: {e}"
                )
                db.mark_agent_dead(agent_id)

        # Clean up worktree (best effort) - use the correct local_path for this task
        try:
            worktree_base = os.path.join(local_path, "worktrees")
            remove_worktree(
                local_path,
                worktree_base,
                task.issue_number,
            )
        except Exception as e:
            logger.warning(
                "Worktree cleanup failed for #%d: %s", task.issue_number, e
            )

    def _handle_agent_failure(self, agent_id, task, returncode):
        """Agent exited non-zero. Retry or mark as permanently failed.

        For question tasks, retries use agent::question label.
        For action tasks, retries use agent::ready label.
        Question tasks don't have worktrees to clean up.
        """
        # Get the correct GitHub client and local path for this task's repo
        github = self._get_github(task.repo_owner, task.repo_name)
        local_path = self._get_local_path(task.repo_owner, task.repo_name)

        new_retry = db.increment_retry(task.id)

        # Determine which label to use for retry (question vs action)
        if task.task_type == TaskType.QUESTION:
            retry_label = self.config.labels.question
            failure_label = self.config.labels.question
        else:
            retry_label = self.config.labels.trigger
            failure_label = self.config.labels.trigger

        if new_retry < self.config.agent.max_retries:
            # Retry
            db.reset_task_to_pending(task.id)
            try:
                if github:
                    github.update_labels(
                        task.issue_number,
                        add=[retry_label],
                        remove=[self.config.labels.processing],
                    )
            except GitHubAPIError:
                pass
            logger.info(
                "Task #%d in %s/%s failed (exit %d), will retry (%d/%d)",
                task.issue_number, task.repo_owner, task.repo_name,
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
                if github:
                    github.update_labels(
                        task.issue_number,
                        add=[self.config.labels.failed],
                        remove=[self.config.labels.processing],
                    )
                    github.add_issue_comment(
                        task.issue_number,
                        f"Agent failed after {new_retry} attempts. Exit code:"
                        f" {returncode}. Check logs for details.",
                    )
            except GitHubAPIError:
                pass
            logger.error(
                "Task #%d in %s/%s permanently failed after %d retries",
                task.issue_number, task.repo_owner, task.repo_name, new_retry,
            )

        db.mark_agent_dead(agent_id)
        db.log_event(
            "task_failed",
            task_id=task.id,
            agent_id=agent_id,
            details=f"exit_code={returncode} retry={new_retry}",
        )

        # Clean up worktree for action tasks only (question tasks have no worktree)
        if task.task_type != TaskType.QUESTION:
            try:
                worktree_base = os.path.join(local_path, "worktrees")
                remove_worktree(
                    local_path,
                    worktree_base,
                    task.issue_number,
                )
            except Exception as e:
                logger.warning(
                    "Worktree cleanup failed for #%d: %s", task.issue_number, e
                )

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
