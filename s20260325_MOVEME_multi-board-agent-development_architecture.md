# Multi-Board Agent Development System - Architecture

## Overview

This document specifies the detailed technical architecture for a multi-board AI agent orchestration system that monitors GitLab boards and spawns agents to execute tasks.

**Starting Point:** Single GitLab instance, label-based Kanban (not Board API), polling for state changes.

---

## 1. Core Architecture Decision: Labels Over Board API

### Why Labels, Not GitLab Board API

Research revealed a critical limitation: **GitLab's Board API does not support moving cards between lists programmatically.** The API only allows CRUD operations on board lists themselves, not card movement.

Therefore, this architecture uses **labels as the source of truth** for Kanban state:

| Column | Label |
|--------|-------|
| Backlog | `status::backlog` |
| To Do | `status::todo` |
| In Progress | `status::in-progress` |
| Review | `status::review` |
| Done | `status::done` |
| Blocked | `status::blocked` |

Agent triggers use scoped labels: `agent::ready`, `agent::processing`, `agent::done`, `agent::failed`

### Webhook vs Polling Decision

**Start with polling.** GitLab has no board-specific webhook events. Using issue webhooks + polling provides:
- 60-second detection latency (acceptable for non-real-time tasks)
- No webhook server infrastructure needed
- Works behind NAT/firewall
- Simple to debug

Graduate to webhooks only if you need sub-30-second response times.

---

## 2. System Components

```
┌─────────────────────────────────────────────────────────────────────┐
│                        ORCHESTRATOR AGENT                            │
│                        (Single Process)                              │
│                                                                     │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐    │
│  │  Board Poller   │  │   Task Queue    │  │   Agent Pool    │    │
│  │  (60s loop)     │  │  (pending[])    │  │  (subprocess)   │    │
│  │                 │  │                 │  │                 │    │
│  │  - GET issues   │  │  - in_queue     │  │  - max: 3       │    │
│  │  - filter by    │  │  - running      │  │  - spawn        │    │
│  │    label        │  │  - completed    │  │  - reap         │    │
│  │  - diff state   │  │                 │  │  - logs         │    │
│  └────────┬────────┘  └────────┬────────┘  └────────┬────────┘    │
│           │                    │                    │              │
│           └────────────────────┼────────────────────┘              │
│                               │                                    │
│                    ┌──────────▼──────────┐                        │
│                    │      SQLite         │                        │
│                    │    State DB         │                        │
│                    └─────────────────────┘                        │
└─────────────────────────────────────────────────────────────────────┘
```

### Component Responsibilities

**Board Poller:**
- Runs every 60 seconds
- Calls GitLab API: `GET /projects/:id/issues?labels=agent::ready`
- Compares with previous state
- Adds new tasks to queue
- Updates state DB

**Task Queue:**
- In-memory list of pending tasks
- FIFO processing
- Tracks: issue_iid, project_id, title, triggered_at

**Agent Pool:**
- Manages subprocess lifecycle
- Maximum 3 concurrent agents (configurable)
- Reaps completed/failed processes
- Streams logs to file

**SQLite State DB:**
- Persistent state across restarts
- Tables: tasks, agents, events

---

## 3. Database Schema

```sql
-- Projects being monitored
CREATE TABLE projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,                    -- Human-readable name
    gitlab_project_id TEXT NOT NULL,       -- GitLab project ID
    gitlab_url TEXT NOT NULL,              -- https://gitlab.example.com
    token_env_var TEXT NOT NULL,           -- Environment variable holding token
    board_config TEXT,                      -- JSON: column to label mapping
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_polled_at TIMESTAMP,
    UNIQUE(gitlab_project_id, gitlab_url)
);

-- Individual tasks/issues
CREATE TABLE tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    issue_iid INTEGER NOT NULL,             -- GitLab issue IID (local to project)
    issue_global_id TEXT,                   -- For display: "project!issue_iid"
    title TEXT,
    description TEXT,
    status TEXT DEFAULT 'pending',         -- pending, queued, running, done, failed, blocked
    agent_id TEXT,                          -- Which agent is handling
    branch_name TEXT,
    pr_url TEXT,
    error TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    queued_at TIMESTAMP,
    started_at TIMESTAMP,
    completed_at TIMESTAMP,
    FOREIGN KEY (project_id) REFERENCES projects(id),
    UNIQUE(project_id, issue_iid)
);

-- Agent processes
CREATE TABLE agents (
    id TEXT PRIMARY KEY,                   -- agent-12345 (pid-based)
    task_id INTEGER,
    status TEXT DEFAULT 'idle',             -- idle, busy, error, dead
    started_at TIMESTAMP,
    last_heartbeat TIMESTAMP,
    log_file TEXT,
    FOREIGN KEY (task_id) REFERENCES tasks(id)
);

-- Event log for auditing
CREATE TABLE events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    event_type TEXT NOT NULL,              -- task_created, agent_spawned, task_completed, etc.
    task_id INTEGER,
    agent_id TEXT,
    details TEXT,                           -- JSON payload
    FOREIGN KEY (task_id) REFERENCES tasks(id)
);

-- Indexes
CREATE INDEX idx_tasks_status ON tasks(status);
CREATE INDEX idx_tasks_project ON tasks(project_id);
CREATE INDEX idx_agents_status ON agents(status);
```

---

## 4. Configuration File Format

```yaml
# ~/orchestrator/config.yaml

orchestrator:
  poll_interval_seconds: 60
  max_concurrent_agents: 3
  log_dir: ~/orchestrator/logs
  state_db: ~/orchestrator/state.db

gitlab:
  url: https://gitlab.example.com  # Only for self-hosted; omit for gitlab.com
  # Token loaded from environment variable
  token_env_var: GITLAB_TOKEN

projects:
  - name: "my-project"
    gitlab_project_id: "12345"
    labels:
      trigger: "agent::ready"
      in_progress: "agent::processing"
      done: "agent::done"
      failed: "agent::failed"
    column_labels:  # Maps board columns to labels
      backlog: "status::backlog"
      todo: "status::todo"
      in_progress: "status::in-progress"
      review: "status::review"
      done: "status::done"

  - name: "another-project"
    gitlab_project_id: "67890"
    # Uses defaults for labels

# Agent defaults (can override per-project)
agent:
  branch_prefix: "agent"
  max_task_age_hours: 24
  retry_attempts: 2
```

---

## 5. How Boards Are Added

### Manual Configuration (Required)

**Answer to "Do I need to add boards manually?": YES**

There is no auto-discovery. Each project must be explicitly configured:

1. User creates project in GitLab (via UI or API)
2. User adds project entry to `config.yaml`
3. User creates required labels in GitLab project
4. User restarts or sends SIGHUP to orchestrator
5. Orchestrator begins polling that project

**Rationale:** This is intentional simplicity. Auto-discovery would require:
- Access to all projects (permission sprawl)
- Complex filtering rules
- Unpredictable behavior

### Adding a New Project Steps

```bash
# 1. Edit config.yaml
vim ~/orchestrator/config.yaml
# Add project entry under projects:

# 2. Create labels in GitLab (do once per project)
glab label create --name "agent::ready" --color "#5843AD" --description "Ready for agent"
glab label create --name "agent::processing" --color "#22863A" --description "Agent is working"
glab label create --name "status::backlog" --color "#FET492" --description "Backlog"
glab label create --name "status::todo" --color "#FCFD8D" --description "To Do"
glab label create --name "status::in-progress" --color "#FB8532" --description "In Progress"
glab label create --name "status::review" --color "#B31942" --description "Review"
glab label create --name "status::done" --color "#2E8B57" --description "Done"

# 3. Reload orchestrator
kill -HUP $(cat ~/orchestrator.pid)
```

---

## 6. How Repos Are Created

### Do You Need to Create Repos Manually?

**Answer: YES, repos must exist before the orchestrator can monitor them.**

The orchestrator does NOT create GitLab projects. You must create them via:
- GitLab web UI
- GitLab API: `POST /projects`

```bash
# Example: Create project via GitLab API
curl --request POST \
  --header "PRIVATE-TOKEN: $GITLAB_TOKEN" \
  --data "name=my-new-project" \
  --data "visibility=private" \
  "https://gitlab.example.com/api/v4/projects"
```

The orchestrator only:
- Reads issues from existing projects
- Creates branches within existing projects
- Opens merge requests within existing projects
- Cannot create new GitLab projects

---

## 7. Card Movement Workflow

### Who Moves Items? Human vs Agent

**Critical Decision: Humans move cards to trigger, Agent moves them to track.**

| Action | Who | How |
|--------|-----|-----|
| Move to "To Do" / Add `agent::ready` | Human | User adds label or moves card |
| Detect new task | Orchestrator | Polls and finds `agent::ready` label |
| Claim task | Orchestrator | Changes label to `agent::processing` |
| Do work, open MR | Sub-agent | Creates branch, commits, opens MR |
| Move to "Review" | Sub-agent | Adds `status::review` label |
| Move to "Done" | Human | After reviewing/merging |

### Orchestrator Never Moves Cards

The orchestrator does NOT move cards between board columns. It only changes **labels**. This is because:
1. GitLab Board API does not support card movement
2. Labels are the source of truth for state
3. Humans control workflow status; agent controls task execution

### Trigger Detection Logic

```
Every 60 seconds:
1. For each project in config:
   a. GET /projects/:id/issues?labels=agent::ready
   b. For each issue returned:
      - If not in tasks DB with status != 'done':
        - Add to queue with status='pending'
        - Log event: task_created
```

### Agent Claim Logic

```
On dequeuing task:
1. Update task status to 'queued'
2. PUT /projects/:id/issues/:issue_iid
   - remove_labels: "agent::ready"
   - add_labels: "agent::processing"
3. Create feature branch: agent/{issue_iid}-{slug}
4. Spawn subprocess (claude-code-agent)
5. Update task status to 'running', agent_id=X
```

---

## 8. Issue Tags That Trigger Agent

### Required Labels

| Label | Meaning | Who Sets |
|-------|---------|----------|
| `agent::ready` | Task queued for agent | Human |
| `agent::processing` | Agent is working | Orchestrator |
| `agent::done` | Work complete | Orchestrator |
| `agent::failed` | Agent encountered error | Orchestrator |
| `agent::blocked` | Agent is blocked | Orchestrator |

### Optional Workflow Labels

| Label | Meaning |
|-------|---------|
| `status::backlog` | Backlog column |
| `status::todo` | To Do column |
| `status::in-progress` | In Progress column |
| `status::review` | Review column |
| `status::done` | Done column |
| `priority::high` | Handle first |
| `priority::low` | Handle later |

### What Triggers the Agent

**The `agent::ready` label is the trigger.** Nothing else.

- Adding `agent::ready` → Orchestrator queues task
- Moving card to "In Progress" column → Does NOT trigger (unless combined with label)
- Creating issue → Does NOT trigger (needs `agent::ready`)

---

## 9. Sub-Agent Execution

### How Sub-Agents Are Spawned

**Local subprocess, not containerized (Phase 1).**

```python
import subprocess
import os

def spawn_agent(task, project_path, claude_md_path):
    """Spawn a Claude Code agent subprocess."""
    agent_id = f"agent-{os.getpid()}"

    env = os.environ.copy()
    env['TASK_ISSUE_IID'] = str(task.issue_iid)
    env['TASK_PROJECT_ID'] = str(task.project_id)
    env['TASK_TITLE'] = task.title
    env['AGENT_ID'] = agent_id

    # Pass relevant tokens
    env['GITLAB_TOKEN'] = os.environ['GITLAB_TOKEN']

    log_file = f"logs/agent-{agent_id}.log"

    proc = subprocess.Popen(
        ['claude', '--print', f"""You are working on issue #{task.issue_iid}: {task.title}

Project context is in {claude_md_path}.
 CLAUDE.md in that directory for project conventions.

Your task:
1. Create a branch: agent/{task.issue_iid}-{{short-description}}
2. Implement the changes described in the issue
3. Run tests if available
4. Open a Merge Request
5. Update issue labels to status::review and agent::done

If you encounter problems, set label agent::failed and describe the issue."""],
        env=env,
        cwd=project_path,
        stdout=open(log_file, 'w'),
        stderr=subprocess.STDOUT
    )

    return agent_id, proc
```

### Sub-Agent Responsibilities

1. **Read CLAUDE.md** for project context
2. **Read issue description** for task requirements
3. **Create feature branch**: `agent/{issue_iid}-{slug}`
4. **Implement solution**
5. **Run tests** if available
6. **Commit and push**
7. **Open MR** with description linking issue
8. **Update labels**: `add_labels=status::review,agent::done`
9. **Report success/failure**

### Sub-Agent Limitations

- Runs on same machine as orchestrator
- Shares filesystem
- Inherits orchestrator's environment variables
- No network isolation
- No compute quotas (Phase 2 would add Docker)

---

## 10. Communication Interfaces

### CLI Chat Interface

```bash
# Start orchestrator CLI
./orchestrator.sh chat

# Example session:
> orchestrator status
ACTIVE PROJECTS (1)
├─ my-project (GitLab #12345) [In Progress: 1]

TASKS IN PROGRESS
├─ #42: Fix auth null pointer [agent-54321] 45min

REcent completions (today)
└─ #39: Setup CI/CD pipeline [merged] 2h ago

> orchestrator start 42
Issue #42 is already running (agent-54321)

> orchestrator list my-project
#42 [in-progress] Fix auth null pointer
#43 [todo] Add user dashboard
#44 [backlog] Refactor API

> orchestrator ask "what is agent-54321 working on?"
Agent-54321 is processing issue #42: "Fix auth null pointer"
Last heartbeat: 2 minutes ago
Current step: Writing unit tests for auth middleware

> orchestrator block 42 "Waiting for design spec from @designer"
Marked issue #42 as blocked
Added comment: "Blocked: Waiting for design spec from @designer"

> orchestrator done 42
Issue #42 marked as done
Branch agent/42-fix-auth merged
```

### Available Commands

| Command | Description |
|---------|-------------|
| `status` | Show all projects and current task status |
| `list [project]` | List tasks for project (or all) |
| `start <issue>` | Manually trigger agent for issue |
| `pause <task>` | Stop work on task |
| `block <task> <reason>` | Mark task as blocked |
| `done <task>` | Mark task complete |
| `ask <question>` | Query orchestrator about any project |
| `spawn <project> <issue-iid>` | Launch new sub-agent |
| `sync` | Force refresh board status |
| `logs <agent-id>` | Tail agent logs |
| `stop <agent-id>` | Kill running agent |
| `reload` | Reload configuration |

---

## 11. Webhook Receiver (Optional Enhancement)

### Webhook Endpoint

```python
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel
from typing import Optional

app = FastAPI()

class GitLabIssuePayload(BaseModel):
    object_kind: str
    object_attributes: dict
    project: dict
    changes: Optional[dict] = None

@app.post("/webhook")
async def handle_webhook(
    x_gitlab_token: Optional[str] = Header(None),
    x_gitlab_event: Optional[str] = Header(None)
):
    # Verify token
    if x_gitlab_token != os.environ['WEBHOOK_SECRET']:
        raise HTTPException(status_code=401)

    if x_gitlab_event == "Issue Hook":
        payload = await request.json()
        action = payload['object_attributes']['action']
        labels = [l['title'] for l in payload.get('labels', [])]

        if 'agent::ready' in labels and action in ['open', 'update']:
            # Fast-track: add to queue immediately
            queue.fast_track(payload['object_attributes']['iid'])

    return {"status": "received"}
```

### Trigger: `agent::ready` Label Detection

The webhook only speeds up detection of `agent::ready` label additions. The main polling loop remains the source of truth.

---

## 12. File Structure

```
~/orchestrator/
├── config.yaml              # Main configuration
├── state.db                 # SQLite database
├── orchestrator.py          # Main orchestrator process
├── agent_worker.py          # Sub-agent worker script
├── webhook_server.py       # Optional webhook receiver
├── logs/                    # Agent execution logs
│   ├── orchestrator.log
│   └── agent-12345.log
├── agents/                  # Sub-agent Claude.md files
│   └── default.md          # Default agent instructions
└── work/                    # Working directory for clones
    ├── project-a/
    └── project-b/
```

### CLAUDE.md Per-Project

Each monitored project should have a `CLAUDE.md` in its root:

```markdown
# Project: My Project

## Overview
Brief description of what this project does.

## Tech Stack
- Language/framework versions
- Key dependencies

## Conventions
- Branch from: main
- PR to: main
- Test command: npm test
- Linting: npm run lint

## Current Phase
What is being worked on currently.

## Notes
Any project-specific instructions for agents.
```

---

## 13. Security Model

### Token Scoping

| Token Type | Use Case | Required Scopes |
|------------|----------|-----------------|
| GitLab Personal Access Token | Orchestrator reads/writes issues, creates branches, opens MRs | `api`, `write_repository` |
| GitLab Deploy Token | Read-only access for cloning | `read_repository` |

### Agent Permissions

- **Can read:** All repos the token can access
- **Can write:** Only to branches it creates
- **Cannot:** Force push, delete branches, push to main
- **Cannot:** Access secrets outside env vars passed to it

### Guardrails

1. **Branch naming enforced**: Must start with `agent/`
2. **No force push**: `git push --force-with-lease` is banned
3. **Main branch protection**: MR must pass CI before merge
4. **Env var isolation**: Agent only gets explicitly passed env vars

### Secrets Management

- Tokens stored as environment variables (not in config file)
- `config.yaml` references env var names, not values
- Agents receive only project-specific tokens (future enhancement)

---

## 14. Failure Handling

### Agent Failure Detection

```python
# In main loop
while True:
    for agent_id, agent_info in agents.items():
        proc = agent_info['process']
        if proc.poll() is not None:
            # Agent exited
            returncode = proc.returncode
            if returncode == 0:
                mark_task_done(agent_info['task_id'])
            else:
                mark_task_failed(agent_info['task_id'])
                increment_retry(agent_info['task_id'])
            reaper(agent_id)
```

### Retry Logic

```
On failure:
1. Increment retry_count on task
2. If retry_count < max_retries (default: 2):
   - Reset labels to agent::ready
   - Re-queue task
3. If retry_count >= max_retries:
   - Set labels to agent::failed
   - Log event
   - Notify (future: send notification)
```

### Zombie Agent Handling

If agent process dies but orchestrator doesn't detect:
- Heartbeat: Agent updates `last_heartbeat` every 5 minutes
- If `now - last_heartbeat > 15 minutes`: Mark as dead
- Manual cleanup: `orchestrator stop <agent-id>`

---

## 15. Scaling Considerations

### Phase 1 Limits

- Single GitLab instance
- Up to 10 projects
- Up to 3 concurrent agents
- SQLite database

### When to Scale

| Metric | Phase 1 Limit | Action |
|--------|--------------|--------|
| Projects | 10 | Add database, extract poller |
| Concurrent agents | 3 | Increase `max_concurrent_agents` |
| Poll latency | 60s | Add webhook receiver |
| API rate limits | 2000/hr (GitLab) | Implement request throttling |

### Future Architecture (Phase 3+)

```
                    ┌──────────────────┐
                    │   Redis          │
                    │   Task Queue     │
                    └────────┬─────────┘
         ┌────────────────────┼────────────────────┐
         │                    │                    │
┌────────▼────────┐  ┌────────▼────────┐  ┌────────▼────────┐
│  GitLab Poller  │  │  GitHub Poller  │  │  Webhook        │
│  (Worker)       │  │  (Worker)       │  │  Receiver       │
└─────────────────┘  └─────────────────┘  └─────────────────┘
```

---

## 16. Deployment Model

### How the Orchestrator Runs

**Systemd service on the server:**

```ini
# /etc/systemd/system/orchestrator.service
[Unit]
Description=Multi-Board Agent Orchestrator
After=network.target

[Service]
Type=simple
User=orchestrator
WorkingDirectory=/home/orchestrator
Environment="PATH=/usr/local/bin:/usr/bin:/bin"
EnvironmentFile=/home/orchestrator/env
ExecStart=/home/orchestrator/venv/bin/python /home/orchestrator/orchestrator.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

### Startup

```bash
# Install
sudo systemctl daemon-reload
sudo systemctl enable orchestrator
sudo systemctl start orchestrator

# Manage
sudo systemctl status orchestrator
sudo systemctl restart orchestrator
sudo journalctl -u orchestrator -f
```

### Graceful Shutdown

On SIGTERM:
1. Stop accepting new tasks
2. Wait for running agents to complete (with timeout)
3. Persist state to SQLite
4. Exit

---

## Appendix: Key API Endpoints Used

### GitLab API

```bash
# List issues with label
GET /projects/:id/issues?labels=agent::ready&state=opened

# Get single issue
GET /projects/:id/issues/:issue_iid

# Update issue (change labels)
PUT /projects/:id/issues/:issue_iid
Body: {"add_labels": "agent::processing", "remove_labels": "agent::ready"}

# Create MR
POST /projects/:id/merge_requests
Body: {"source_branch": "agent/42-fix", "target_branch": "main", "title": "...", "description": "..."}

# Create branch
POST /projects/:id/repository/branches
Body: {"branch": "agent/42-fix", "ref": "main"}

# Post comment
POST /projects/:id/issues/:issue_iid/notes
Body: {"body": "Agent completed task. MR ready for review."}

# Subscribe to issue
POST /projects/:id/issues/:issue_iid/subscribe
```

### GitLab Webhook Events

| Event | Trigger |
|-------|---------|
| `Issue Hook` | Issue created, updated, closed, reopened |
| `Merge Request Hook` | MR created, updated, merged |
| `Note Hook` | Comment posted |

---

## Summary

This architecture provides:

1. **Label-based Kanban** - Works within GitLab's API constraints
2. **Polling with webhook option** - Simple start, real-time later
3. **Manual board addition** - Explicit configuration, no surprises
4. **Repo pre-existence** - Orchestrator manages tasks, not projects
5. **Human-initiated triggers** - Humans add `agent::ready`, agent takes over
6. **SQLite persistence** - Survives restarts, simple backup
7. **Subprocess agents** - Simple, debuggable, no container overhead

The system is designed to be **incremental**: start with polling, add webhooks later; start with subprocess agents, add Docker later.
