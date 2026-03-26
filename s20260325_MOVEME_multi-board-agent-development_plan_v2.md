# Multi-Board Agent Development System - Implementation Plan v2

## Document Status

This is the **GitHub-adapted implementation plan** replacing the original GitLab-focused plan. All decisions documented here were made collaboratively during the planning session on 2025-03-25.

---

## 1. Decisions Made

### 1.1 Platform: GitHub (not GitLab)

**Decision**: Build for GitHub instead of GitLab.

**Rationale**: The repo (`sergeicu/fully-autonomous`) is hosted on GitHub. The original PRD targeted GitLab, but the user wants GitHub as the primary platform.

**Impact**: All API calls use GitHub REST API. PRs instead of MRs. GitHub label system. GitHub PAT for auth.

### 1.2 Trigger Mechanism: Polling (not Webhooks, not GitHub Actions)

**Decision**: Daemon polls GitHub Issues API every 60 seconds from the local server.

**Alternatives considered**:
- GitHub Actions + Webhooks — would run on GitHub's runners, not the local server
- Self-hosted GitHub Actions runner — more complexity to set up
- Webhook → local server — requires internet-facing server or tunnel (ngrok/smee.io)

**Rationale**: Polling is the simplest approach. No internet exposure needed. Server is behind NAT/firewall. 60s latency is acceptable. Well within GitHub's 5,000 requests/hour rate limit (~60 req/hr for polling).

**Future**: Can change to 5-minute intervals once stable. Can add webhooks later for sub-second response.

### 1.3 Runtime: Local Server (lab-share)

**Decision**: Daemon runs on the lab-share server at `/lab-share/Rad-Afacan-e2/Public/serge/code/llm/experiments/yolo_llm/experiments/s20260325_MOVEME_multi-board-agent-development/`.

**Constraint**: Shared lab server — no systemd access. Daemon runs via `nohup`/`tmux`.

### 1.4 AI Coding Tool: Claude Code via `clz` alias

**Decision**: The agent subprocess uses the `clz` alias, which expands to:
```bash
CHOKIDAR_USEPOLLING=1 CLAUDE_CONFIG_DIR=~/.claude-minimax ~/.local/bin/claude --dangerously-skip-permissions
```

**Key details**:
- This is Claude Code integrated with the MiniMax model
- Config directory is `~/.claude-minimax` (separate from default Claude config)
- `--dangerously-skip-permissions` is already included in the alias
- Since subprocess can't use shell aliases, the expanded command is used directly
- The `-p` (print/non-interactive) flag is added by the orchestrator

**Invocation in subprocess**:
```python
cmd = [
    "/bin/bash", "-c",
    f'CHOKIDAR_USEPOLLING=1 CLAUDE_CONFIG_DIR=~/.claude-minimax '
    f'~/.local/bin/claude --dangerously-skip-permissions '
    f'-p --model sonnet "$PROMPT"'
]
env = {"PROMPT": prompt_text, ...}
```

### 1.5 Git Strategy: Worktrees

**Decision**: Each issue gets its own git worktree for isolation.

**Rationale**: Allows multiple agents to work in parallel without conflicts. Each worktree is a full working copy at its own branch.

**Workflow**:
1. `git fetch origin main`
2. `git worktree add worktrees/issue-{N} -b agent/{N}-{slug} origin/main`
3. Agent works in `worktrees/issue-{N}/`
4. After PR creation, worktree is cleaned up

### 1.6 Repo Role: Self-Contained

**Decision**: This repo (`sergeicu/fully-autonomous`) is BOTH the orchestrator code AND the target repo the agent works on.

**Impact**: The orchestrator code lives in `orchestrator/` subdirectory. Agents work on the entire repo but are instructed (via CLAUDE.md) to not modify `orchestrator/` unless the issue specifically asks for it.

### 1.7 Poll Interval: 60 Seconds

**Decision**: Start with 60-second polling interval.

**Rationale**: Fast enough for development/testing. Well within rate limits. Can increase to 5 minutes for production use.

### 1.8 Concurrency: 3 Agents Max

**Decision**: Up to 3 concurrent agent subprocesses.

**Rationale**: Matches the original PRD. Reasonable for a single server. Each worktree consumes disk space and the agent consumes CPU/memory.

### 1.9 GitHub API: Python `requests` (no `gh` CLI)

**Decision**: Use Python `requests` library to call GitHub REST API directly.

**Rationale**: `gh` CLI is not installed on the server. Using `requests` gives full control over error handling and retry logic. No additional dependencies needed (`requests` is already available).

### 1.10 State Persistence: SQLite

**Decision**: SQLite database for tracking tasks, agents, and events.

**Rationale**: Simple, file-based, no server needed. Stdlib `sqlite3` module. Survives restarts. Single-writer is fine for 3 concurrent agents (orchestrator is the only writer).

### 1.11 Agent Responsibility Boundary

**Decision**: The agent ONLY writes code, commits, and pushes. The orchestrator handles ALL GitHub API interactions (PR creation, label updates, comments).

**Rationale**: Keeps the agent focused on coding. Reduces error surface. The agent doesn't need GitHub token access for API calls — only for git push (via remote URL with embedded token).

### 1.12 Label System

**Decision**: Use GitHub labels as the trigger and state tracking mechanism.

| Label | Purpose | Set By |
|-------|---------|--------|
| `agent::ready` | Triggers the orchestrator to queue the issue | Human |
| `agent::processing` | Indicates agent is working on it | Orchestrator |
| `agent::done` | Work complete, PR opened | Orchestrator |
| `agent::failed` | Agent failed after all retries | Orchestrator |

**Trigger**: Adding `agent::ready` label to an open issue is the ONLY trigger. Creating an issue alone does NOT trigger the agent.

---

## 2. System Architecture

```
┌──────────────────────────────────────────────────────────┐
│                    ORCHESTRATOR DAEMON                       │
│                    (Python, single process)                  │
│                                                            │
│  ┌───────────────┐  ┌───────────────┐  ┌───────────────┐ │
│  │ GitHub Poller  │  │  Task Queue   │  │  Agent Pool   │ │
│  │ (60s loop)     │  │  (SQLite)     │  │  (subprocess) │ │
│  │                │  │               │  │               │ │
│  │ GET /issues    │  │ pending[]     │  │ max: 3        │ │
│  │ ?labels=       │  │ running[]     │  │ spawn()       │ │
│  │ agent::ready   │  │ done[]        │  │ reap()        │ │
│  └───────┬────────┘  └───────┬───────┘  └───────┬───────┘ │
│          │                   │                   │         │
│          └───────────────────┼───────────────────┘         │
│                              │                             │
│                   ┌──────────▼──────────┐                  │
│                   │      SQLite         │                  │
│                   │    (data/state.db)  │                  │
│                   └─────────────────────┘                  │
└──────────────────────────────────────────────────────────┘
         │                              │
         │ GitHub REST API              │ git push (via worktree)
         ▼                              ▼
┌─────────────────────────────────────────────┐
│           github.com/sergeicu/              │
│              fully-autonomous               │
│                                             │
│  Issues ◄── poll for agent::ready           │
│  Labels ◄── update processing/done/failed   │
│  PRs    ◄── create after agent completes    │
│  Branches ◄── agent pushes via worktree     │
└─────────────────────────────────────────────┘
```

---

## 3. Directory Structure

```
(repo root)/
├── config.yaml                  # Orchestrator configuration
├── CLAUDE.md                    # Project conventions for agents
├── .gitignore                   # Ignore logs/, data/, worktrees/
├── run.sh                       # nohup daemon launcher
├── setup_labels.sh              # One-time: create GitHub labels via API
├── orchestrator/                # All orchestrator source code
│   ├── __init__.py
│   ├── __main__.py              # Entry point: python3 -m orchestrator
│   ├── config.py                # Config loading and validation
│   ├── models.py                # Dataclasses: Task, AgentProcess, TaskStatus
│   ├── schema.sql               # SQLite schema
│   ├── db.py                    # SQLite CRUD layer
│   ├── github_api.py            # GitHub REST API client
│   ├── worktree.py              # Git worktree lifecycle
│   ├── prompts.py               # Agent prompt templates
│   ├── agent.py                 # Claude Code subprocess spawner
│   ├── daemon.py                # Main polling loop
│   ├── cli.py                   # CLI commands (status, list, stop, logs)
│   └── logging_setup.py         # Rotating file + console logging
├── logs/                        # (gitignored) daemon + agent logs
├── data/                        # (gitignored) state.db, orchestrator.pid
└── worktrees/                   # (gitignored) agent working directories
```

---

## 4. Database Schema

```sql
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_number INTEGER NOT NULL UNIQUE,
    title TEXT,
    description TEXT,
    status TEXT DEFAULT 'pending',      -- pending, running, done, failed
    agent_id TEXT,
    branch_name TEXT,
    pr_url TEXT,
    pr_number INTEGER,
    error TEXT,
    retry_count INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    started_at TIMESTAMP,
    completed_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,                -- agent-{issue_number}-{timestamp}
    task_id INTEGER,
    pid INTEGER,
    status TEXT DEFAULT 'busy',         -- busy, dead
    started_at TIMESTAMP,
    last_heartbeat TIMESTAMP,
    log_file TEXT,
    FOREIGN KEY (task_id) REFERENCES tasks(id)
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    event_type TEXT NOT NULL,
    task_id INTEGER,
    agent_id TEXT,
    details TEXT
);

CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_issue ON tasks(issue_number);
```

No `projects` table — this is a single-repo system.

---

## 5. Configuration File

```yaml
github:
  owner: "sergeicu"
  repo: "fully-autonomous"
  token_env_var: "GITHUB_TOKEN"
  api_base: "https://api.github.com"

orchestrator:
  poll_interval_seconds: 60
  max_concurrent_agents: 3
  worktree_dir: "./worktrees"
  log_dir: "./logs"
  db_path: "./data/state.db"

labels:
  trigger: "agent::ready"
  processing: "agent::processing"
  done: "agent::done"
  failed: "agent::failed"

agent:
  branch_prefix: "agent"
  max_retries: 2
  timeout_seconds: 1800            # 30 minute hard timeout per agent
  claude_binary: "~/.local/bin/claude"
  claude_config_dir: "~/.claude-minimax"
  model: "sonnet"
```

---

## 6. Workflow: Issue Lifecycle

```
Human creates issue + adds "agent::ready" label
        │
        ▼
Orchestrator polls GitHub (every 60s)
        │
        ▼
Issue detected ──► Task created in SQLite (status: pending)
        │
        ▼
Agent slot available? ──► No ──► Wait for next cycle
        │
        Yes
        ▼
Claim task (atomic DB update)
        │
        ▼
Update labels: remove "agent::ready", add "agent::processing"
        │
        ▼
Create git worktree: worktrees/issue-{N} on branch agent/{N}-{slug}
        │
        ▼
Spawn claude subprocess in worktree directory
        │
        ▼
Agent reads CLAUDE.md, implements changes, commits, pushes
        │
        ▼
Agent exits ──► Exit code 0?
        │                │
        No               Yes
        │                │
        ▼                ▼
Retry < max? ──► Yes ──► Reset to pending, add "agent::ready"
        │                │
        No               Create PR via GitHub API
        │                │
        ▼                ▼
Mark "agent::failed"    Add "agent::done" label
Post failure comment    Post success comment with PR link
        │                │
        ▼                ▼
Clean up worktree       Clean up worktree
```

---

## 7. Implementation Order

### Phase 1: Parallel (3 agents)

| Agent | Task | Files |
|-------|------|-------|
| **A** | Config + models + database layer | `orchestrator/__init__.py`, `orchestrator/models.py`, `orchestrator/config.py`, `config.yaml`, `orchestrator/schema.sql`, `orchestrator/db.py` |
| **B** | GitHub API client + worktree management | `orchestrator/github_api.py`, `orchestrator/worktree.py` |
| **C** | Scaffolding + logging | `.gitignore`, `CLAUDE.md`, `run.sh`, `setup_labels.sh`, `orchestrator/logging_setup.py` |

### Phase 2: Sequential (depends on Phase 1)

1. **Agent spawner**: `orchestrator/prompts.py`, `orchestrator/agent.py`
2. **Main daemon loop**: `orchestrator/daemon.py`
3. **CLI + entry point**: `orchestrator/cli.py`, `orchestrator/__main__.py`

---

## 8. GitHub Setup (User Actions Required)

### 8.1 Create Personal Access Token

1. Go to https://github.com/settings/tokens
2. Generate new token (classic)
3. Select scope: `repo` (full control of private repositories)
4. Copy the token

### 8.2 Export Token

```bash
export GITHUB_TOKEN=ghp_xxxxxxxxxxxxxxxxxxxx
# Add to ~/.bashrc for persistence
echo 'export GITHUB_TOKEN=ghp_xxxxxxxxxxxxxxxxxxxx' >> ~/.bashrc
```

### 8.3 Create Labels (via setup script)

```bash
./setup_labels.sh
```

This creates the 4 required labels on the repo via GitHub API.

### 8.4 Start Daemon

```bash
./run.sh
```

### 8.5 Test

1. Create an issue on `sergeicu/fully-autonomous`
2. Add the `agent::ready` label
3. Watch `logs/orchestrator.log` — should detect within 60s
4. Agent spawns, works, pushes, PR opens

---

## 9. Agent Prompt Template

The agent receives this prompt (adapted per issue):

```
You are an autonomous coding agent working on GitHub issue #{issue_number}: "{title}"

Issue description:
---
{description}
---

You are working in a git worktree. The branch '{branch_name}' has already been created for you.

Your job:
1. Read CLAUDE.md in this directory for project conventions.
2. Implement the changes described in the issue.
3. If tests exist, run them.
4. Stage all your changes with `git add`.
5. Commit with a descriptive message referencing the issue: "Fix #{issue_number}: <summary>"
6. Push your branch: `git push -u origin {branch_name}`

IMPORTANT RULES:
- Do NOT create a pull request. The orchestrator will do that.
- Do NOT modify labels or interact with GitHub API.
- Do NOT force push.
- Do NOT push to main.
- Only work on files relevant to the issue.
- If you cannot complete the task, commit what you have with a "WIP:" prefix and push anyway.
```

---

## 10. Error Handling

### Retry Policy
- On agent failure (non-zero exit): retry up to 2 times
- On retry: reset labels to `agent::ready`, reset task status to `pending`
- After max retries: set `agent::failed` label, comment on issue

### Timeout
- Hard timeout: 30 minutes per agent
- After timeout: SIGTERM, wait 10s, SIGKILL
- Treated as failure (follows retry logic)

### Crash Recovery
- On daemon restart: find tasks marked 'running' with no live process → mark failed
- Reconcile with GitHub label state

### Git Authentication
- Worktree remote URL set to `https://x-access-token:{token}@github.com/{owner}/{repo}.git`
- Ensures agent's `git push` works without `gh auth` or SSH keys

---

## 11. Differences from Original GitLab PRD

| Aspect | Original PRD (GitLab) | This Plan (GitHub) |
|--------|----------------------|-------------------|
| Platform | GitLab | GitHub |
| API | GitLab REST API | GitHub REST API |
| PR type | Merge Request | Pull Request |
| CLI tool | `glab` | Python `requests` |
| AI tool | `claude` (default) | `clz` alias (MiniMax model) |
| Scope | Multi-project (up to 10) | Single repo |
| Projects table | Yes | No |
| Deployment | systemd service | nohup/tmux |
| Webhook | Phase 4 | Not planned |
| Docker agents | Phase 2 | Not planned |

---

## 12. Dependencies

**Python stdlib only** (plus `requests` and `pyyaml` already installed):
- `sqlite3` — database
- `subprocess` — agent process management
- `logging` + `logging.handlers` — log rotation
- `signal` — graceful shutdown
- `time`, `os`, `pathlib` — basics

**Already available on server**:
- Python 3.10.12
- `requests` 2.25.1
- `pyyaml` 5.4.1
- `claude` CLI v2.0.33 at `~/.local/bin/claude`

**No additional packages to install.**

---

## 13. Security Notes

- GitHub token stored as env var only, never in config files
- Config file references env var name (`token_env_var: GITHUB_TOKEN`)
- Agent logs may contain sensitive info — `logs/` is gitignored
- Worktree remote URLs contain the token — `worktrees/` is gitignored
- Agent restricted via prompt instructions (no force push, no main branch)
- Human reviews ALL PRs before merge
- Phase 1: trusted repo only (no untrusted input)
