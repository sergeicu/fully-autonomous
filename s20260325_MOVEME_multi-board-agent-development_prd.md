# Product Requirements Document: Multi-Board Agent Orchestration System

## Document Status

This is the **implementable PRD** - a concrete, technical specification that engineers can use to build the system. It supersedes the aspirational Vision document.

---

## 1. Overview

### 1.1 Purpose

Build a system where an AI agent (orchestrator) monitors GitLab boards and automatically executes tasks when issues are tagged with specific labels.

### 1.2 Scope - Phase 1

**In Scope:**
- Single GitLab instance (gitlab.com or self-hosted)
- Polling-based detection (60-second intervals)
- Label-based Kanban state tracking (NOT GitLab Board API)
- Up to 10 monitored projects
- Up to 3 concurrent sub-agents
- SQLite for state persistence
- CLI for human interaction

**Out of Scope for Phase 1:**
- GitHub integration (Phase 3)
- Webhook receiver (Phase 4)
- Gmail/Discord integrations (Phase 5+)
- Multi-user support
- Auto-discovery of projects

### 1.3 Success Criteria

1. Human adds `agent::ready` label to an issue
2. Within 60 seconds, orchestrator detects it
3. Orchestrator claims the issue (changes label to `agent::processing`)
4. Sub-agent is spawned
5. Sub-agent creates branch, writes code, opens MR
6. Sub-agent updates label to `agent::done`
7. Human reviews and merges MR
8. Human moves issue to "Done" column

---

## 2. System Architecture

### 2.1 Components

```
┌─────────────────────────────────────────────────────────────────────┐
│                        ORCHESTRATOR AGENT                            │
│                        (Single Process, Python)                      │
│                                                                     │
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐    │
│  │  GitLab Poller  │  │   Task Queue    │  │   Agent Pool    │    │
│  │  (60s loop)     │  │  (in-memory)    │  │  (subprocess)   │    │
│  │                 │  │                 │  │                 │    │
│  │  - GET issues  │  │  - pending[]    │  │  - max: 3      │    │
│  │  - filter:     │  │  - running[]    │  │  - spawn()     │    │
│  │    agent::ready│  │                 │  │  - reap()      │    │
│  └────────┬────────┘  └────────┬────────┘  └────────┬────────┘    │
│           │                    │                    │              │
│           └────────────────────┼────────────────────┘              │
│                               │                                    │
│                    ┌──────────▼──────────┐                        │
│                    │      SQLite         │                        │
│                    │    (state.db)       │                        │
│                    └─────────────────────┘                        │
└─────────────────────────────────────────────────────────────────────┘
```

### 2.2 Key Architectural Decision: Labels Over Board API

**GitLab Board API cannot move cards programmatically.** The API only supports CRUD on board lists themselves.

Therefore, **labels are the source of truth** for Kanban state:

| Status | Label |
|--------|-------|
| Backlog | `status::backlog` |
| To Do | `status::todo` |
| In Progress | `status::in-progress` |
| Review | `status::review` |
| Done | `status::done` |
| Blocked | `status::blocked` |

Agent workflow labels:

| Label | Meaning | Who Sets |
|-------|---------|----------|
| `agent::ready` | Queued for agent | Human |
| `agent::processing` | Agent working | Orchestrator |
| `agent::done` | Work complete | Sub-agent |
| `agent::failed` | Error occurred | Sub-agent |

---

## 3. Database Schema

### 3.1 Tables

```sql
-- Projects being monitored
CREATE TABLE projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,                    -- Human-readable name (e.g., "my-project")
    gitlab_project_id TEXT NOT NULL,       -- GitLab numeric project ID
    gitlab_url TEXT NOT NULL,              -- https://gitlab.com or self-hosted URL
    token_env_var TEXT NOT NULL,           -- Environment variable name holding token
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_polled_at TIMESTAMP,
    UNIQUE(gitlab_project_id, gitlab_url)
);

-- Tasks/Issues being handled
CREATE TABLE tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    issue_iid INTEGER NOT NULL,             -- GitLab issue IID (local to project)
    issue_global_id TEXT,                   -- Display: "project!iid"
    title TEXT,
    description TEXT,
    status TEXT DEFAULT 'pending',         -- pending, queued, running, done, failed, blocked
    agent_id TEXT,                          -- Which agent is handling (e.g., "agent-12345")
    branch_name TEXT,                       -- Created branch name
    pr_url TEXT,                            -- Opened MR URL
    error TEXT,                             -- Last error message
    retry_count INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    queued_at TIMESTAMP,
    started_at TIMESTAMP,
    completed_at TIMESTAMP,
    FOREIGN KEY (project_id) REFERENCES projects(id),
    UNIQUE(project_id, issue_iid)
);

-- Agent processes
CREATE TABLE agents (
    id TEXT PRIMARY KEY,                    -- "agent-{pid}"
    task_id INTEGER,
    pid INTEGER,                            -- Process ID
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

-- Indexes for performance
CREATE INDEX idx_tasks_status ON tasks(status);
CREATE INDEX idx_tasks_project ON tasks(project_id);
CREATE INDEX idx_agents_status ON agents(status);
```

---

## 4. Configuration

### 4.1 File Location

`~/orchestrator/config.yaml`

### 4.2 Format

```yaml
# Orchestrator settings
orchestrator:
  poll_interval_seconds: 60
  max_concurrent_agents: 3
  log_dir: ~/orchestrator/logs
  state_db: ~/orchestrator/state.db
  work_dir: ~/orchestrator/work

# GitLab configuration
gitlab:
  url: https://gitlab.com  # Use https://gitlab.example.com for self-hosted
  token_env_var: GITLAB_TOKEN  # Environment variable containing token

# Monitored projects
projects:
  - name: "my-first-project"
    gitlab_project_id: "12345"  # Found in Project Settings > General > Project ID
    labels:
      trigger: "agent::ready"
      in_progress: "agent::processing"
      done: "agent::done"
      failed: "agent::failed"

  - name: "work-backend"
    gitlab_project_id: "67890"
    # Uses defaults if labels omitted

# Agent settings
agent:
  branch_prefix: "agent"
  max_retries: 2
  heartbeat_interval_seconds: 300  # 5 minutes
  heartbeat_timeout_seconds: 900   # 15 minutes
```

### 4.3 How to Add a New Project

1. Create project in GitLab (via UI or API)
2. Note the Project ID from Project Settings
3. Add entry to `config.yaml` under `projects:`
4. Create required labels in GitLab project
5. Send `SIGHUP` to orchestrator process to reload config

```bash
# Labels to create in each GitLab project
glab label create --name "agent::ready" --color "#5843AD" --description "Ready for agent"
glab label create --name "agent::processing" --color "#22863A" --description "Agent working"
glab label create --name "agent::done" --color "#2E8B57" --description "Work complete"
glab label create --name "agent::failed" --color "#CB2431" --description "Agent failed"
glab label create --name "status::backlog" --color "#FET492"
glab label create --name "status::todo" --color "#FCFD8D"
glab label create --name "status::in-progress" --color "#FB8532"
glab label create --name "status::review" --color "#B31942"
glab label create --name "status::done" --color "#2E8B57"
```

---

## 5. CLI Interface

### 5.1 Commands

| Command | Description | Example |
|---------|-------------|---------|
| `./orchestrator.sh status` | Show all projects and task counts | |
| `./orchestrator.sh list [project]` | List tasks for project or all | `./orchestrator.sh list my-project` |
| `./orchestrator.sh start <project> <issue-iid>` | Manually spawn agent | `./orchestrator.sh start my-project 42` |
| `./orchestrator.sh stop <agent-id>` | Kill running agent | `./orchestrator.sh stop agent-12345` |
| `./orchestrator.sh logs <agent-id>` | Tail agent logs | `./orchestrator.sh logs agent-12345` |
| `./orchestrator.sh sync` | Force poll all boards now | |
| `./orchestrator.sh reload` | Reload config file | |
| `./orchestrator.sh help` | Show help | |

### 5.2 Status Output Format

```
$ ./orchestrator.sh status
ORCHESTRATOR STATUS
==================
Projects: 2 monitored
Agents: 1 running, 2 idle, 0 failed

PROJECT: my-first-project (GitLab #12345)
  Pending: 2  Running: 1  Done: 5  Failed: 0
  Running: #42 "Fix auth bug" [agent-12345] 12min

PROJECT: work-backend (GitLab #67890)
  Pending: 0  Running: 0  Done: 10  Failed: 1

RECENT: #42 agent-12345 running 12min - Fix auth bug
```

---

## 6. Workflow Specification

### 6.1 Trigger Mechanism

**Trigger = Adding `agent::ready` label to an open issue.**

Nothing else triggers the agent:
- Creating an issue does NOT trigger
- Moving cards does NOT trigger (labels drive state)
- Commenting does NOT trigger

### 6.2 Task Lifecycle State Machine

```
                    ┌─────────────────┐
                    │    PENDING     │  (in DB, not yet claimed)
                    └────────┬────────┘
                             │ orchestrator dequeues
                             ▼
                    ┌─────────────────┐
         ┌──────────│     QUEUED      │  (about to spawn)
         │          └────────┬────────┘
         │                   │ spawn agent subprocess
         ▼                   ▼
┌─────────────────┐  ┌─────────────────┐
│     BLOCKED     │  │    RUNNING      │
│ (human blocks)  │  │ (agent active)  │
└────────┬────────┘  └────────┬────────┘
         │                    │
         │    ┌────────────────┼────────────────┐
         │    │                │                │
         ▼    ▼                ▼                ▼
┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐
│     DONE        │  │     FAILED      │  │    BLOCKED      │
│  (success)      │  │  (error)        │  │ (human blocked) │
└─────────────────┘  └─────────────────┘  └─────────────────┘
                              │
                              │ retry < max_retries?
                              ▼
                    ┌─────────────────┐
                    │    PENDING      │  (re-queue)
                    │   (retry)       │
                    └─────────────────┘
```

### 6.3 Orchestrator Main Loop

```python
def main_loop():
    while True:
        # 1. Poll all projects for new agent::ready issues
        for project in config.projects:
            issues = gitlab_api.get_issues(
                project_id=project.gitlab_project_id,
                labels="agent::ready",
                state="opened"
            )

            for issue in issues:
                # Add to DB if not already tracked
                if not db.task_exists(issue.iid, project.id):
                    db.create_task(
                        project_id=project.id,
                        issue_iid=issue.iid,
                        title=issue.title,
                        status='pending'
                    )
                    log_event('task_created', task_id=task.id)

        # 2. Process pending tasks (up to max_concurrent_agents)
        running_count = db.count_agents(status='busy')
        pending_tasks = db.get_pending_tasks(limit=max_agents - running_count)

        for task in pending_tasks:
            # Atomic claim
            if db.claim_task(task.id):
                spawn_agent(task)

        # 3. Reap finished agents
        for agent_id, returncode in reap_finished_agents():
            handle_agent_exit(agent_id, returncode)

        # 4. Check for stale heartbeats
        for stale_agent in db.get_stale_agents(timeout=heartbeat_timeout):
            kill(stale_agent.pid)
            db.mark_agent_dead(stale_agent.id)
            db.mark_task_failed(stale_agent.task_id, "Agent heartbeat stale")

        sleep(poll_interval)
```

### 6.4 Agent Spawning

```python
def spawn_agent(task):
    agent_id = f"agent-{os.getpid()}"

    # Prepare environment
    env = os.environ.copy()
    env['GITLAB_TOKEN'] = os.environ[task.project.token_env_var]
    env['GITLAB_URL'] = task.project.gitlab_url
    env['PROJECT_ID'] = task.project.gitlab_project_id
    env['ISSUE_IID'] = str(task.issue_iid)
    env['TASK_ID'] = str(task.id)
    env['AGENT_ID'] = agent_id

    # Prepare working directory
    work_dir = f"{config.work_dir}/{task.project.name}"

    # Log file
    log_file = f"{config.log_dir}/{agent_id}.log"

    # Spawn subprocess
    proc = subprocess.Popen(
        ['python', 'agent_worker.py'],
        env=env,
        cwd=work_dir,
        stdout=open(log_file, 'w'),
        stderr=subprocess.STDOUT
    )

    # Record in DB
    db.create_agent(
        id=agent_id,
        task_id=task.id,
        pid=proc.pid,
        log_file=log_file
    )
    db.update_task(task.id, status='running', agent_id=agent_id)

    log_event('agent_spawned', agent_id=agent_id, task_id=task.id)

    return agent_id
```

---

## 7. Sub-Agent Worker

### 7.1 Responsibilities

1. Clone/fetch project repo (if not already cloned)
2. Read CLAUDE.md for project conventions
3. Read issue description for task requirements
4. Create feature branch: `agent/{issue_iid}-{slug}`
5. Implement solution
6. Run tests if available
7. Commit and push
8. Open MR with description
9. Update labels: `add_labels=status::review,agent::done`
10. Update heartbeat periodically
11. On failure: set `agent::failed` label, log error

### 7.2 Exit Codes

| Code | Meaning |
|------|---------|
| 0 | Success - task completed |
| 1 | Generic failure |
| 2 | Retryable error (will retry) |
| 3 | Non-retryable error (e.g., auth failure) |

### 7.3 Security Constraints

- Branch name MUST start with `agent/`
- Never force push
- Never push to main/master
- Read secrets only from environment variables passed in
- Never read/write files outside work_dir

---

## 8. API Integration

### 8.1 GitLab Endpoints Used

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
Body: {
  "source_branch": "agent/42-fix",
  "target_branch": "main",
  "title": "Agent: Fix auth bug (Closes #42)",
  "description": "Automated PR for issue #42"
}

# Post comment
POST /projects/:id/issues/:issue_iid/notes
Body: {"body": "Agent completed task. MR ready for review."}

# Get project info (for repo URL)
GET /projects/:id
```

### 8.2 Token Requirements

**GitLab Personal Access Token:**
- Scope: `api` (read/write issues, branches, MRs)
- Scope: `write_repository` (push branches)
- Stored as environment variable, name in config

---

## 9. Deployment

### 9.1 Directory Structure

```
~/orchestrator/
├── config.yaml              # Main configuration
├── state.db                 # SQLite database
├── orchestrator.py          # Main orchestrator process
├── agent_worker.py          # Sub-agent worker script
├── orchestrator.sh          # CLI wrapper script
├── logs/                    # Agent execution logs
│   ├── orchestrator.log
│   └── agent-12345.log
└── work/                    # Working directory for clones
    ├── project-a/
    └── project-b/
```

### 9.2 Systemd Service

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
StandardOutput=append:/home/orchestrator/logs/orchestrator.log
StandardError=append:/home/orchestrator/logs/orchestrator.log

[Install]
WantedBy=multi-user.target
```

### 9.3 Startup Commands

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

### 9.4 Environment File

`/home/orchestrator/env`:
```
GITLAB_TOKEN=glpat-xxxxxxxxxxxx
```

---

## 10. Error Handling

### 10.1 Retry Policy

- On failure, retry up to `max_retries` times (default: 2)
- On retry: reset labels to `agent::ready`, re-queue
- After max retries: set `agent::failed`, log, move on

### 10.2 Zombie Detection

- Agent updates heartbeat every 5 minutes
- If heartbeat older than 15 minutes: mark as dead
- Kill agent process, mark task as failed
- Human must manually investigate

### 10.3 Crash Recovery

On orchestrator restart:
1. Read all "running" tasks from DB
2. Check if agent process is still alive
3. If not alive but task marked running: mark as failed
4. Reconcile with GitLab: check actual labels on issues
5. Continue normal operation

---

## 11. Monitoring

### 11.1 Logs

- Orchestrator logs: `~/orchestrator/logs/orchestrator.log`
- Agent logs: `~/orchestrator/logs/agent-{pid}.log`

### 11.2 Log Format

```
2024-01-15 10:30:45 [INFO] Starting orchestrator loop
2024-01-15 10:30:46 [INFO] Polling project my-project (GitLab #12345)
2024-01-15 10:30:47 [INFO] Found 1 new issue with agent::ready: #42
2024-01-15 10:30:47 [INFO] Task #42 queued
2024-01-15 10:30:47 [INFO] Spawning agent-12345 for task #42
2024-01-15 10:35:22 [INFO] Agent-12345 completed task #42
2024-01-15 10:35:22 [INFO] MR opened: https://gitlab.com/project/-/merge_requests/5
```

### 11.3 Health Check

```bash
# Simple health check
ps aux | grep orchestrator | grep -v grep

# Check DB connectivity
sqlite3 ~/orchestrator/state.db "SELECT COUNT(*) FROM projects"
```

---

## 12. Acceptance Criteria

### 12.1 Functional

- [ ] Orchestrator starts and runs continuously
- [ ] Config file is read on startup and reload
- [ ] GitLab API is polled every 60 seconds
- [ ] Issues with `agent::ready` label are detected
- [ ] Agents spawn for pending tasks (up to max_concurrent_agents)
- [ ] Agents create branches and open MRs
- [ ] Task status is tracked in SQLite
- [ ] CLI commands work: status, list, stop, logs
- [ ] Failed agents are detected and marked
- [ ] Heartbeat mechanism detects stale agents

### 12.2 Non-Functional

- [ ] Task detection latency < 60 seconds
- [ ] Agent spawn time < 10 seconds
- [ ] Orchestrator uses < 100MB RAM
- [ ] SQLite DB handles 10,000 tasks without slowdown
- [ ] Systemd service auto-restarts on failure

---

## 13. Future Phases (Out of Scope)

| Phase | Feature | Triggers |
|-------|---------|----------|
| Phase 2 | Add GitHub support | When GitHub projects need monitoring |
| Phase 3 | Webhook receiver | When <60s latency needed |
| Phase 4 | Gmail integration | When email-to-task needed |
| Phase 5 | Discord integration | When chat commands needed |
| Phase 6+ | LinkedIn/Twitter | When social posting needed |

---

## 14. Definitions

| Term | Definition |
|------|------------|
| Orchestrator | Main process that polls boards and spawns agents |
| Sub-agent | Child process that executes a single task |
| Task | A GitLab issue being worked on |
| Project | A GitLab project being monitored |
| Claim | Atomic operation to take ownership of a task |
| Heartbeat | Periodic signal that agent is still alive |

---

## 15. References

- GitLab API: https://docs.gitlab.com/ee/api/
- GitLab Boards API: https://docs.gitlab.com/ee/api/boards.html
- SQLite: https://www.sqlite.org/
- Python subprocess: https://docs.python.org/3/library/subprocess.html
