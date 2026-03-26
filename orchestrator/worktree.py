"""
Git worktree lifecycle management for the orchestrator daemon.

Each GitHub issue that the orchestrator picks up gets its own isolated git
worktree so that multiple agents can work in parallel without sharing the
working tree.  All git operations are executed via ``subprocess``.
"""

import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Tuple

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Slug helper
# ---------------------------------------------------------------------------

def slugify(title: str, max_length: int = 30) -> str:
    """Convert an issue title to a branch-safe slug.

    Rules applied in order:
    1. Encode/strip any non-ASCII characters (Unicode normalised to ASCII).
    2. Lowercase the result.
    3. Replace any character that is not ``[a-z0-9]`` with a hyphen.
    4. Collapse consecutive hyphens into a single hyphen.
    5. Strip leading and trailing hyphens.
    6. Truncate to ``max_length`` characters, then strip a trailing hyphen
       that might have been left by the truncation.

    Parameters
    ----------
    title:
        Raw issue title string (may contain Unicode, spaces, symbols).
    max_length:
        Maximum length of the returned slug (default 30).

    Returns
    -------
    str
        A lowercase, hyphen-separated slug safe for use as a git branch
        name suffix.  Returns ``"untitled"`` for empty / whitespace-only
        input.

    Examples
    --------
    >>> slugify("Fix authentication bug in API")
    'fix-authentication-bug-in-api'
    >>> slugify("Add UTF-8 support: résumé handling")
    'add-utf-8-support-resum-handli'
    """
    if not title or not title.strip():
        return "untitled"

    # Encode to ASCII, replacing non-ASCII chars with their closest ASCII
    # equivalent where possible, otherwise dropping them.
    try:
        import unicodedata
        # Normalise to NFD so accents become combining characters, then encode
        # to ASCII ignoring unrepresentable code-points.
        normalised = unicodedata.normalize("NFD", title)
        ascii_bytes = normalised.encode("ascii", errors="ignore")
        slug = ascii_bytes.decode("ascii")
    except Exception:
        # Fallback: strip any non-ASCII byte
        slug = title.encode("ascii", errors="ignore").decode("ascii")

    # Lowercase
    slug = slug.lower()

    # Replace anything that is not alphanumeric or hyphen with a hyphen
    slug = re.sub(r"[^a-z0-9]+", "-", slug)

    # Collapse consecutive hyphens
    slug = re.sub(r"-{2,}", "-", slug)

    # Strip leading / trailing hyphens
    slug = slug.strip("-")

    # Truncate and clean up any trailing hyphen introduced by truncation
    slug = slug[:max_length].rstrip("-")

    # Guard against empty result after all transformations
    return slug or "untitled"


# ---------------------------------------------------------------------------
# Worktree operations
# ---------------------------------------------------------------------------

def create_worktree(
    repo_root: str,
    worktree_dir: str,
    issue_number: int,
    slug: str,
    github_token: str,
    github_owner: str,
    github_repo: str,
    branch_prefix: str = "agent",
) -> Tuple[str, str]:
    """Create a git worktree for a specific issue.

    The new worktree is branched off ``origin/main`` so it always starts from
    a fresh, up-to-date base.  The remote URL is rewritten inside the worktree
    to embed the GitHub token so that ``git push`` from the agent process works
    without interactive authentication.

    Steps performed:
    1. ``mkdir -p {worktree_dir}``
    2. ``git fetch origin main`` (update the local ref)
    3. Compute ``branch_name = "{branch_prefix}/{issue_number}-{slug}"``
    4. Compute ``worktree_path = "{worktree_dir}/issue-{issue_number}"``
    5. Clean up any pre-existing worktree / branch with the same name.
    6. ``git worktree add {worktree_path} -b {branch_name} origin/main``
    7. ``git remote set-url origin https://x-access-token:{token}@github.com/...``
       inside the new worktree.

    Parameters
    ----------
    repo_root:
        Absolute path to the main git repository checkout.
    worktree_dir:
        Directory under which all worktrees for issues are stored.
    issue_number:
        GitHub issue number.
    slug:
        URL-safe slug derived from the issue title (see :func:`slugify`).
    github_token:
        Personal access token or installation token used for push authentication.
        This value is never logged.
    github_owner:
        GitHub repository owner (user or organisation).
    github_repo:
        GitHub repository name.
    branch_prefix:
        Prefix for the new branch name (default ``"agent"``).

    Returns
    -------
    tuple of (str, str)
        ``(worktree_path, branch_name)`` — the filesystem path of the new
        worktree and the git branch name created inside it.

    Raises
    ------
    subprocess.CalledProcessError
        If any git command fails unexpectedly.
    """
    branch_name = f"{branch_prefix}/{issue_number}-{slug}"
    worktree_path = os.path.join(worktree_dir, f"issue-{issue_number}")

    # 1. Ensure the parent directory for all worktrees exists.
    os.makedirs(worktree_dir, exist_ok=True)
    logger.debug("Worktree directory ensured: %s", worktree_dir)

    # 2. Fetch latest main so the new branch starts from the current tip.
    logger.info("Fetching origin/main for repo at %s", repo_root)
    _run_git(["git", "-C", repo_root, "fetch", "origin", "main"])

    # 3. Remove a stale worktree at the same path (e.g. from a previous failed
    #    run) before creating the new one.
    if os.path.exists(worktree_path):
        logger.warning(
            "Worktree path %s already exists; removing before re-creating.",
            worktree_path,
        )
        try:
            _run_git(
                ["git", "-C", repo_root, "worktree", "remove", worktree_path, "--force"]
            )
        except subprocess.CalledProcessError as exc:
            # If git doesn't know about this path, just log and continue.
            logger.warning(
                "Could not remove existing worktree via git (will proceed): %s", exc
            )

    # 4. Delete the branch if it already exists locally (stale from a previous
    #    run).  Swallow the error if the branch does not exist.
    try:
        _run_git(["git", "-C", repo_root, "branch", "-D", branch_name])
        logger.debug("Deleted pre-existing local branch %r", branch_name)
    except subprocess.CalledProcessError:
        # Branch did not exist — this is the normal case.
        pass

    # 5. Create the worktree on a new branch tracking origin/main.
    logger.info(
        "Creating worktree: path=%s branch=%s", worktree_path, branch_name
    )
    _run_git(
        [
            "git",
            "-C",
            repo_root,
            "worktree",
            "add",
            worktree_path,
            "-b",
            branch_name,
            "origin/main",
        ]
    )

    # 6. Embed the token into the remote URL so the agent can push without a
    #    credential helper.  We deliberately do NOT log the token.
    remote_url = (
        f"https://x-access-token:{github_token}"
        f"@github.com/{github_owner}/{github_repo}.git"
    )
    # Log a masked version for debugging
    masked_url = (
        f"https://x-access-token:***@github.com/{github_owner}/{github_repo}.git"
    )
    logger.debug(
        "Setting remote URL in worktree %s to %s", worktree_path, masked_url
    )
    _run_git(
        ["git", "-C", worktree_path, "remote", "set-url", "origin", remote_url]
    )

    logger.info(
        "Worktree ready: path=%s  branch=%s", worktree_path, branch_name
    )
    return worktree_path, branch_name


def remove_worktree(repo_root: str, worktree_dir: str, issue_number: int) -> None:
    """Clean up the worktree created for a specific issue.

    This is a best-effort operation; if the worktree does not exist the
    function logs a warning and returns without raising.

    Steps:
    1. Compute ``worktree_path = "{worktree_dir}/issue-{issue_number}"``.
    2. ``git worktree remove {worktree_path} --force``
    3. ``git worktree prune`` to remove stale administrative files.

    Parameters
    ----------
    repo_root:
        Absolute path to the main git repository checkout.
    worktree_dir:
        Directory under which all issue worktrees are stored.
    issue_number:
        GitHub issue number whose worktree should be removed.
    """
    worktree_path = os.path.join(worktree_dir, f"issue-{issue_number}")

    if not os.path.exists(worktree_path):
        logger.warning(
            "Worktree path %s does not exist; skipping removal.", worktree_path
        )
        # Still attempt prune in case .git/worktrees has stale refs.
        try:
            _run_git(["git", "-C", repo_root, "worktree", "prune"])
        except subprocess.CalledProcessError as exc:
            logger.warning("worktree prune failed (non-fatal): %s", exc)
        return

    logger.info("Removing worktree %s", worktree_path)
    try:
        _run_git(
            ["git", "-C", repo_root, "worktree", "remove", worktree_path, "--force"]
        )
    except subprocess.CalledProcessError as exc:
        logger.warning(
            "git worktree remove failed for %s (non-fatal): %s", worktree_path, exc
        )

    # Prune stale administrative data from .git/worktrees/
    try:
        _run_git(["git", "-C", repo_root, "worktree", "prune"])
        logger.debug("git worktree prune completed for repo at %s", repo_root)
    except subprocess.CalledProcessError as exc:
        logger.warning("git worktree prune failed (non-fatal): %s", exc)


def push_branch(worktree_path: str, branch_name: str) -> None:
    """Push the agent's branch to the ``origin`` remote.

    In normal operation the Claude Code agent is instructed to push itself, but
    this utility is provided so the orchestrator can push as a fallback.

    Parameters
    ----------
    worktree_path:
        Filesystem path of the git worktree.
    branch_name:
        Name of the branch to push (must already exist locally in the worktree).

    Raises
    ------
    subprocess.CalledProcessError
        If the push fails.
    """
    logger.info("Pushing branch %r from worktree %s", branch_name, worktree_path)
    _run_git(
        ["git", "-C", worktree_path, "push", "-u", "origin", branch_name]
    )
    logger.info("Branch %r pushed successfully.", branch_name)


# ---------------------------------------------------------------------------
# Internal subprocess helper
# ---------------------------------------------------------------------------

def _run_git(
    args: list,
    cwd: str = None,
    timeout: int = 120,
) -> subprocess.CompletedProcess:
    """Execute a git command and return the completed process.

    The command is always run with:
    - ``check=True`` — raises ``subprocess.CalledProcessError`` on non-zero exit.
    - ``capture_output=True`` — stdout and stderr are captured.
    - ``text=True`` — decoded as UTF-8 strings.
    - ``timeout=120`` — prevents indefinite hangs on network operations.

    The token is never logged; callers that construct URLs with tokens in them
    should use the masked form for debug messages before calling this function.

    Parameters
    ----------
    args:
        Full command as a list, e.g. ``["git", "-C", "/repo", "fetch", "origin"]``.
    cwd:
        Working directory for the subprocess (``None`` inherits from the current
        process).
    timeout:
        Timeout in seconds (default 120).

    Returns
    -------
    subprocess.CompletedProcess
        The result object with ``stdout``, ``stderr``, and ``returncode``.

    Raises
    ------
    subprocess.CalledProcessError
        If the git command exits with a non-zero status.
    subprocess.TimeoutExpired
        If the command exceeds ``timeout`` seconds.
    """
    # Build a safe version of the command for logging: mask anything that looks
    # like "x-access-token:<secret>@" in the arguments.
    safe_args = [_mask_token(a) for a in args]
    logger.debug("Running: %s", " ".join(safe_args))

    result = subprocess.run(
        args,
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        timeout=timeout,
    )

    if result.stderr:
        logger.warning("git stderr: %s", result.stderr.strip())

    return result


def _mask_token(value: str) -> str:
    """Replace any embedded GitHub token in a URL string with ``***``.

    Handles the ``https://x-access-token:<token>@`` pattern used when setting
    the remote URL.

    Parameters
    ----------
    value:
        A string that might contain a secret token.

    Returns
    -------
    str
        The string with the token portion replaced by ``***``.
    """
    # Pattern: "x-access-token:<anything>@"
    return re.sub(r"(x-access-token:)[^@]+(@)", r"\1***\2", value)
