"""
Configuration loader for the autonomous agent orchestrator.

Reads config.yaml, resolves all paths to absolute values, expands ~ in paths,
and pulls the GitHub token from the environment. Returns an immutable Config
frozen dataclass so settings cannot be accidentally mutated at runtime.

Usage:
    from orchestrator.config import load_config
    cfg = load_config("/path/to/config.yaml")
    print(cfg.github.token)
"""

import os
from dataclasses import dataclass
from pathlib import Path

import yaml


# ---------------------------------------------------------------------------
# Sub-config dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RepoConfig:
    """A single GitHub repository that the orchestrator watches."""

    owner: str
    repo: str
    local_path: str  # absolute path to the local git clone


@dataclass(frozen=True)
class GitHubConfig:
    """GitHub API connectivity settings."""

    token: str       # actual token value read from the environment
    api_base: str
    repos: tuple     # tuple of RepoConfig objects (immutable)


@dataclass(frozen=True)
class OrchestratorConfig:
    """Runtime settings for the orchestrator daemon."""

    poll_interval_seconds: int
    max_concurrent_agents: int
    worktree_dir: str   # absolute path
    log_dir: str        # absolute path
    db_path: str        # absolute path
    repo_root: str      # absolute path to the repo root (config file's directory)


@dataclass(frozen=True)
class LabelsConfig:
    """GitHub issue label names used to drive the workflow state machine."""

    trigger: str
    question: str
    processing: str
    done: str
    failed: str


@dataclass(frozen=True)
class AgentConfig:
    """Settings for spawned Claude Code agent subprocesses."""

    branch_prefix: str
    max_retries: int
    timeout_seconds: int
    claude_binary: str      # fully expanded path
    claude_config_dir: str  # fully expanded path
    model: str


@dataclass(frozen=True)
class Config:
    """Top-level immutable configuration object."""

    github: GitHubConfig
    orchestrator: OrchestratorConfig
    labels: LabelsConfig
    agent: AgentConfig


# ---------------------------------------------------------------------------
# Path resolution helpers
# ---------------------------------------------------------------------------


def _resolve_path(raw: str, base_dir: Path) -> str:
    """
    Expand ~ and resolve relative paths against base_dir.

    Args:
        raw: The raw path string from the config file (may start with ~ or ./).
        base_dir: The directory containing config.yaml; used as the root for
                  relative paths.

    Returns:
        An absolute, expanded path string.
    """
    expanded = os.path.expanduser(raw)
    p = Path(expanded)
    if p.is_absolute():
        return str(p.resolve())
    # Relative path: resolve against the config file's directory.
    return str((base_dir / p).resolve())


# ---------------------------------------------------------------------------
# Public loader
# ---------------------------------------------------------------------------


def load_config(config_path: str) -> Config:
    """
    Load and validate configuration from a YAML file.

    Reads config.yaml, resolves relative/~ paths, and reads the GitHub token
    from the environment variable named in github.token_env_var.

    Args:
        config_path: Absolute or relative path to config.yaml.

    Returns:
        A fully populated, immutable Config instance.

    Raises:
        FileNotFoundError: If config_path does not exist.
        KeyError: If a required top-level section is missing from the YAML.
        EnvironmentError: If the GitHub token environment variable is not set.
    """
    config_file = Path(config_path).resolve()
    if not config_file.exists():
        raise FileNotFoundError(f"Config file not found: {config_file}")

    with config_file.open("r") as fh:
        raw = yaml.safe_load(fh)

    # The directory containing config.yaml is treated as the repo root and is
    # the base for all relative path resolution.
    base_dir = config_file.parent

    # --- GitHub ---
    gh_raw = raw["github"]
    token_env_var = gh_raw["token_env_var"]
    token = os.environ.get(token_env_var)
    if not token:
        raise EnvironmentError(
            f"GitHub token environment variable '{token_env_var}' is not set. "
            "Export it before starting the orchestrator: "
            f"  export {token_env_var}=<your-token>"
        )

    # Parse the list of repos (supports both legacy single-repo and new multi-repo)
    repos_raw = gh_raw.get("repos", [])
    if not repos_raw:
        # Backward compatibility: if no repos list, treat owner/repo as single entry
        repos_raw = [{"owner": gh_raw["owner"], "repo": gh_raw["repo"], "local_path": str(base_dir)}]

    repo_configs = tuple(
        RepoConfig(
            owner=r["owner"],
            repo=r["repo"],
            local_path=_resolve_path(r["local_path"], base_dir),
        )
        for r in repos_raw
    )

    github_cfg = GitHubConfig(
        token=token,
        api_base=gh_raw["api_base"],
        repos=repo_configs,
    )

    # --- Orchestrator ---
    orch_raw = raw["orchestrator"]
    orchestrator_cfg = OrchestratorConfig(
        poll_interval_seconds=int(orch_raw["poll_interval_seconds"]),
        max_concurrent_agents=int(orch_raw["max_concurrent_agents"]),
        worktree_dir=_resolve_path(orch_raw["worktree_dir"], base_dir),
        log_dir=_resolve_path(orch_raw["log_dir"], base_dir),
        db_path=_resolve_path(orch_raw["db_path"], base_dir),
        repo_root=str(base_dir),
    )

    # --- Labels ---
    lbl_raw = raw["labels"]
    labels_cfg = LabelsConfig(
        trigger=lbl_raw["trigger"],
        question=lbl_raw["question"],
        processing=lbl_raw["processing"],
        done=lbl_raw["done"],
        failed=lbl_raw["failed"],
    )

    # --- Agent ---
    agent_raw = raw["agent"]
    agent_cfg = AgentConfig(
        branch_prefix=agent_raw["branch_prefix"],
        max_retries=int(agent_raw["max_retries"]),
        timeout_seconds=int(agent_raw["timeout_seconds"]),
        claude_binary=_resolve_path(agent_raw["claude_binary"], base_dir),
        claude_config_dir=_resolve_path(agent_raw["claude_config_dir"], base_dir),
        model=agent_raw["model"],
    )

    return Config(
        github=github_cfg,
        orchestrator=orchestrator_cfg,
        labels=labels_cfg,
        agent=agent_cfg,
    )
