# Multi-Board Agent Development System

## Overview

This document describes a development workflow where you manage projects across GitHub and GitLab using AI agents that watch Kanban boards, execute tasks, and can be conversed with in real-time. The system uses an **Orchestrator Agent** as the central hub that monitors multiple boards and coordinates work.

---

## Core Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                      ORCHESTRATOR AGENT                              │
│              (Central hub - watches, coordinates, converses)         │
└─────────────────────────────────────────────────────────────────────┘
                    │                    │                    │
          ┌─────────▼─────────┐ ┌────────▼────────┐ ┌────────▼────────┐
          │   GitHub Board    │ │   GitLab Board  │ │   GitHub Board  │
          │   Project-A       │ │   Work-Project  │ │   Project-B     │
          │   (Personal)      │ │   (Enterprise)  │ │   (Personal)   │
          └────────────────────┘ └─────────────────┘ └─────────────────┘
                    │                    │                    │
              Agent(s)                Agent(s)              Agent(s)
```

---

## Key Components

### 1. Orchestrator Agent

The orchestrator is your main interface for managing all projects. It:

- **Watches multiple boards** across GitHub and GitLab simultaneously
- **Monitors for new tasks** moved to "In Progress" or tagged for agent work
- **Coordinates sub-agents** for parallel execution
- **Responds to your commands** in real-time via chat interface
- **Reports progress** on all active work

**Orchestrator responsibilities:**
- Poll or receive webhooks from board changes
- Spawn sub-agents when cards move to active states
- Aggregate results and update boards when tasks complete
- Answer questions about project status on demand

### 2. Board Services (GitHub / GitLab)

Each platform has equivalent features:

| Concept | GitHub | GitLab |
|---------|--------|--------|
| Kanban Board | Projects | Boards |
| Task Item | Issue | Issue |
| Code Package | Pull Request (PR) | Merge Request (MR) |
| CLI Tool | `gh` | `glab` |
| API | REST + GraphQL | REST + GraphQL |

### 3. Sub-Agents

Sub-agents perform the actual development work. They:

- Pick up tasks from the queue
- Create feature branches
- Write/modify code
- Run tests
- Open PRs/MRs
- Update board status

### 4. Communication Layer

How you talk to the orchestrator:

- **Chat interface** (CLI, web, or Slack/Discord)
- **Direct commands** (e.g., "check GitHub board status")
- **GitHub/GitLab mentions** (e.g., tag orchestrator on an issue)
- **Webhook triggers** (board changes → orchestrator notification)

---

## Project Management Structure

### Per-Project Setup

Each project (whether on GitHub or GitLab) follows the same pattern:

```
project-name/
├── CLAUDE.md           # Project context and instructions
├── SPEC.md             # Requirements and PRD
├── src/                # Source code
├── tests/              # Test files
├── data/               # Project data (prefixed)
├── logs/               # Execution logs (prefixed)
└── output/             # Results and artifacts
```

### Board Column Conventions

Standard columns across all boards:

| Column | Purpose |
|--------|---------|
| **Backlog** | Ideas, future work |
| **To Do** | Ready for work, spec'd |
| **In Progress** | Agent is working |
| **Review** | PR/MR open, awaiting review |
| **Done** | Completed and merged |
| **Blocked** | Waiting on something |

### Issue Labels

Standard labels for orchestrator recognition:

| Label | Meaning |
|-------|---------|
| `agent:ready` | Task is queued for agent |
| `agent:in-progress` | Agent is working |
| `agent:done` | Agent completed work |
| `investigation` | Needs CLI agent research |
| `prd:approved` | Requirements are finalized |
| `priority:high` | Handle first |

---

## Orchestrator Specification

### How the Orchestrator Watches Boards

The orchestrator uses platform APIs to monitor boards:

**GitHub:**
```python
# Check for issues with specific labels or status
gh api repos/{owner}/{repo}/issues \
  --jq '.[] | select(.labels[].name == "agent:ready")'
```

**GitLab:**
```python
# Check board lists for new cards
glab api projects/{id}/boards/{board_id}/lists
```

**Polling intervals:**
- Default: Every 60 seconds
- Configurable per project
- Webhooks can trigger immediate checks on changes

### Orchestrator Commands

You communicate with the orchestrator via natural language or commands:

| Command | Effect |
|---------|--------|
| `status` | Show all projects and current task status |
| `list <project>` | List tasks for a specific project |
| `start <issue>` | Manually trigger an agent for an issue |
| `pause <task>` | Stop work on a task |
| `block <task>` | Mark task as blocked, explain why |
| `done <task>` | Mark task complete |
| `ask <question>` | Query orchestrator about any project |
| `spawn <task>` | Launch new sub-agent for a specific task |
| `sync` | Force refresh board status from all platforms |

### Orchestrator Response Format

```
┌─────────────────────────────────────────────────────────────┐
│ ORCHESTRATOR                                                 │
│                                                              │
│ ACTIVE PROJECTS (3)                                          │
│ ├─ GitHub: project-a (Personal)    [In Progress: 2]         │
│ ├─ GitLab: work-project  (Work)    [In Progress: 1]         │
│ └─ GitHub: project-b (Personal)    [Waiting: 3]             │
│                                                              │
│ TASKS IN PROGRESS                                           │
│ ├─ #42: Fix auth null pointer        [agent-2] 45min        │
│ └─ #18: Add user dashboard          [agent-1] 12min         │
│                                                              │
│ RECENT COMPLETIONS (today)                                   │
│ ├─ #39: Setup CI/CD pipeline         [merged]  2h ago       │
│ └─ #37: Database migration           [merged]  4h ago       │
│                                                              │
│ WAITING ON YOU                                               │
│ └─ PR #45: Review "add-payment" → Please approve/reject      │
└─────────────────────────────────────────────────────────────┘
```

---

## Sub-Agent Workflow

### Task Lifecycle

```
┌─────────────────────────────────────────────────────────────┐
│ 1. ISSUE CREATED                                            │
│    └─ You or orchestrator creates issue with spec          │
│                                                              │
│ 2. READY FOR AGENT                                          │
│    └─ Label: agent:ready                                    │
│    └─ Card moved to "To Do" or board column                 │
│                                                              │
│ 3. ORCHESTRATOR DETECTS                                     │
│    └─ Polls API or receives webhook                        │
│    └─ Spawns sub-agent with task context                    │
│                                                              │
│ 4. SUB-AGENT EXECUTES                                       │
│    └─ Reads CLAUDE.md for project context                  │
│    └─ Creates feature branch from main                    │
│    └─ Implements changes                                   │
│    └─ Runs tests and linting                               │
│    └─ Opens PR/MR with description                         │
│    └─ Updates board card to "Review"                      │
│                                                              │
│ 5. NOTIFICATION                                             │
│    └─ Orchestrator notifies you: "PR ready for review"      │
│                                                              │
│ 6. YOUR REVIEW                                              │
│    └─ Review code, request changes, or merge               │
│                                                              │
│ 7. COMPLETED                                               │
│    └─ Card moved to "Done"                                 │
│    └─ Issue closed                                         │
└─────────────────────────────────────────────────────────────┘
```

### Sub-Agent Execution Details

**For each task, the sub-agent:**

1. **Clones or fetches** the latest code
2. **Reads CLAUDE.md** for project conventions
3. **Reads the issue** for task requirements
4. **Creates a branch**: `agent/{issue-number}-{short-description}`
5. **Implements** the solution
6. **Commits** with descriptive message referencing issue
7. **Pushes** branch to remote
8. **Creates PR/MR** linking to the issue
9. **Updates board** status
10. **Reports** completion to orchestrator

---

## Multi-Platform Configuration

### GitHub Setup

**Create a GitHub App or Personal Access Token:**

```bash
# Install GitHub CLI
brew install gh

# Authenticate
gh auth login

# Verify access
gh api repos --jq '.[].full_name' | head -5
```

**Project board access:**
```bash
# List projects
gh api repos/{owner}/{repo}/projects --jq '.[].name'

# List columns
gh api repos/{owner}/{repo}/projects/{project_id}/columns --jq '.[].name'
```

### GitLab Setup

**Install and configure `glab` CLI:**

```bash
# Install
brew install glab

# Authenticate
glab auth login

# Verify access
glab api projects --owned
```

**Project board access:**
```bash
# List boards
glab api projects/{id}/boards --jq '.[].name'

# List board lists (columns)
glab api projects/{id}/boards/{board_id}/lists --jq '.[].label'
```

---

## Orchestrator Implementation Options

### Option 1: Claude Code + Custom Script (Simplest)

**Components:**
- Claude Code for orchestrator logic
- Shell scripts for API calls (`gh`, `glab`)
- SQLite or JSON for persistent state

**Pros:**
- Minimal setup
- Leverages existing Claude Code capability
- Easy to modify

**Cons:**
- Requires your machine running
- Polling-based (no webhooks without extra setup)

### Option 2: Dedicated Service (More Robust)

**Components:**
- Python/Node.js service as orchestrator
- Webhook endpoints for real-time events
- Redis or SQLite for state
- Slack/Discord integration for chat

**Pros:**
- Always running (cloud host)
- Real-time via webhooks
- Multiple chat interfaces

**Cons:**
- More infrastructure to maintain
- Requires deployment

### Option 3: Hybrid (Recommended Start)

**Start with Option 1 (Claude Code + scripts):**
- Quick to set up
- Works locally
- You control everything

**Graduate to Option 2 when:**
- You need 24/7 monitoring
- Real-time is critical
- Multiple team members need access

---

## Communication Interfaces

### CLI Chat Interface

The orchestrator can be accessed via terminal:

```bash
# Start orchestrator chat
./orchestrator.sh chat

# Example session:
> orchestrator: what's the status of project-a?
> Looking at project-a...
> Current: 2 tasks in progress, 1 blocked
> Blocked: #42 - waiting for design spec from @designer
>
> orchestrator: start task #45
> Spawning agent for issue #45: "Add user authentication"
> Branch: agent/45-add-user-auth created
> Agent running...
```

### Webhook Triggers

**GitHub webhook events:**
```json
{
  "action": "opened",
  "issue": {"number": 42, "title": "Fix bug"},
  "repository": {"full_name": "owner/repo"}
}
```

**GitLab webhook events:**
```json
{
  "object_kind": "issue",
  "event_type": "issue",
  "object_attributes": {"id": 42, "title": "Fix bug", "action": "open"}
}
```

### Slack/Discord Integration (Optional)

When configured, you can message the orchestrator from Slack:

```
@orchestrator status
@orchestrator start #42 on project-a
@orchestrator what's blocked?
```

---

## File-Based Memory (CLAUDE.md Pattern)

### Root Orchestrator CLAUDE.md

Located at `~/orchestrator/CLAUDE.md`:

```markdown
# Orchestrator - Master Controller

## Role
I am your development orchestrator. I watch GitHub and GitLab boards,
coordinate agents, and help you manage multiple projects.

## Connected Projects
| Project | Platform | Board | Status |
|---------|----------|-------|--------|
| project-a | GitHub | owner/project-a | Active |
| work-project | GitLab | group/work-project | Active |

## Active Tasks
- #42: Fix auth bug (GitHub project-a) - Agent running
- #18: Add dashboard (GitHub project-b) - Queued

## How to Talk to Me
- "status" → Show all project status
- "start <issue>" → Begin work on an issue
- "list <project>" → Show project's tasks
- "ask <question>" → Ask about any project

## Platforms
- GitHub CLI: gh
- GitLab CLI: glab

## State
- Task DB: ~/orchestrator/tasks.db
- Logs: ~/orchestrator/logs/
```

### Per-Project CLAUDE.md

Located at each project's root:

```markdown
# Project: User Authentication Service

## Overview
Authentication service handling login, registration, and session management.

## Tech Stack
- Node.js 18+
- PostgreSQL 14+
- Express framework
- JWT tokens

## Conventions
- Branch from: main
- PR to: main
- Test coverage: >80%
- Style: ESLint + Prettier

## Current Phase
Development - implementing OAuth2 flow

## Active Issues
- #42: Fix null pointer in auth middleware [in progress]
- #45: Add password reset flow [to do]

## Skills Available
- nodejs_tools (custom MCP)
- database_migrations (custom)

## Recent Commits
- abc123: Add JWT validation middleware
- def456: Implement login endpoint
```

---

## Task Routing Rules

The orchestrator determines where tasks go:

| Condition | Action |
|-----------|--------|
| Issue tagged `agent:ready` | Spawn sub-agent |
| Issue tagged `investigation` | Queue for CLI investigation |
| Issue tagged `priority:high` | Immediate agent spawn |
| Issue tagged `blocked` | Mark blocked, notify owner |
| PR/MR opened by agent | Notify for review |
| Card moved to "In Progress" | Detect and spawn agent |

---

## Guardrails and Safety

### Agent Permissions

Sub-agents should have limited permissions:

| Permission | Scope |
|------------|-------|
| Read | All repos |
| Write | Only assigned task repos |
| Branch creation | Yes |
| Branch deletion | No |
| Force push | Never |
| Main branch push | Never |
| Secret access | Only via env vars |

### Human-in-the-Loop Points

Certain actions require human approval:

- Merging to main branch (always)
- Deleting branches
- Accessing secrets
- Running database migrations

---

## Implementation Phases

### Phase 1: Single Board, Manual Triggers (Day 1)

**Goal:** Get one GitHub project working with manual agent spawning

1. Create GitHub repo and project board
2. Create one issue with `agent:ready` label
3. Manually run: `./orchestrator.sh spawn 42`
4. Watch agent create branch, PR
5. Review and merge

**Deliverable:** One completed PR via agent

### Phase 2: Add GitLab Board (Day 2)

**Goal:** Orchestrator watches two platforms

1. Connect GitLab project
2. Add board configuration to orchestrator
3. Test cross-platform task handling
4. Verify unified status view

**Deliverable:** Orchestrator shows GitHub + GitLab status

### Phase 3: Auto-Detection (Day 3-4)

**Goal:** Orchestrator polls boards automatically

1. Set up polling loop in orchestrator
2. Add webhook receivers (optional)
3. Test: move card → agent spawns automatically
4. Refine polling intervals

**Deliverable:** Cards automatically trigger agents

### Phase 4: Chat Interface (Week 2)

**Goal:** Converse with orchestrator naturally

1. Build chat CLI or connect to Slack/Discord
2. Implement natural language understanding
3. Test full conversation workflow
4. Add voice/notification preferences

**Deliverable:** "Hey orchestrator, what's blocked?"

### Phase 5: Scaling (Ongoing)

- Add more projects
- Tune agent parallelism
- Implement advanced routing
- Add analytics and metrics

---

## Monitoring and Visibility

### Dashboard Views

**Orchestrator status page:**
```
┌─────────────────────────────────────────────────────────────┐
│ ORCHESTRATOR DASHBOARD                                      │
│ ┌──────────────┬──────────────┬──────────────┐              │
│ │ GITHUB       │ GITLAB       │ ACTIVE       │              │
│ │ 2 projects   │ 1 project    │ 3 agents     │              │
│ └──────────────┴──────────────┴──────────────┘              │
│                                                              │
│ TODAY                    │ WEEKLY                           │
│ ├─ 4 tasks completed    │ ├─ 12 tasks completed            │
│ ├─ 2 PRs merged          │ ├─ 8 PRs merged                  │
│ └─ 156 lines written     │ └─ 2,340 lines written           │
└─────────────────────────────────────────────────────────────┘
```

### Activity Feed

Real-time feed of what's happening:

```
[2:45pm] Agent-2 completed #42: "Fix auth null pointer"
         PR #45 opened, branch agent/42-fix-auth

[2:43pm] Card #42 moved to "In Progress" on project-a

[2:30pm] You: "orchestrator: start #42"
         Spawning agent for #42...

[2:15pm] Agent-1 completed #38: "Add user settings"
         PR #41 merged

[2:10pm] Card #38 moved to "Review" on project-b
```

---

## Troubleshooting

### Agent Doesn't Start

1. Check orchestrator is running: `ps aux | grep orchestrator`
2. Verify API credentials: `gh auth status` or `glab auth status`
3. Check task exists and has correct label
4. Review orchestrator logs: `tail -f ~/orchestrator/logs/today.log`

### Agent Fails Mid-Task

1. Agent branch remains on remote (never force pushed)
2. Issue marked with `agent:failed` label
3. Error logged to `~/orchestrator/logs/task-{id}.log`
4. Orchestrator notifies you of failure
5. You investigate and either fix spec or resolve blocker

### Board Not Syncing

1. Check API token hasn't expired
2. Verify project ID/owner is correct in config
3. Manual sync: `orchestrator: sync`
4. Check webhook delivery if using webhooks

---

## Quick Reference

### Essential Commands

```bash
# Check orchestrator status
./orchestrator.sh status

# List all projects
./orchestrator.sh list-projects

# Spawn agent for issue
./orchestrator.sh spawn <project> <issue-number>

# Force sync boards
./orchestrator.sh sync

# View agent logs
tail -f ~/orchestrator/logs/agent-<id>.log

# Stop running agent
./orchestrator.sh stop <agent-id>
```

### File Locations

| File | Purpose |
|------|---------|
| `~/orchestrator/` | Main orchestrator directory |
| `~/orchestrator/CLAUDE.md` | Orchestrator instructions |
| `~/orchestrator/config.yaml` | Platform credentials, settings |
| `~/orchestrator/tasks.db` | SQLite task database |
| `~/orchestrator/logs/` | Agent execution logs |
| `~/orchestrator/bin/` | Scripts and executables |

---

## Conclusion

This system gives you:

1. **Visual project management** via GitHub/GitLab boards
2. **Multi-platform support** with unified view
3. **AI agents** that execute tasks when triggered
4. **Conversation interface** for natural interaction
5. **Safety guardrails** for controlled automation
6. **Scalability** from one to many projects

Start with Phase 1 (single board, manual triggers) and iterate. The architecture is designed to grow with your needs.

---

## Appendix: Platform API Quick Reference

### GitHub CLI Examples

```bash
# Create issue
gh issue create --title "Fix bug" --body "Description" --label "agent:ready"

# List project cards
gh api projects/columns/{column_id}/cards --jq '.[].content'

# Update issue status
gh issue edit 42 --state open --label "agent:in-progress"

# Create branch
git push origin --force-with-lease
```

### GitLab CLI Examples

```bash
# Create issue
glab issue create --title "Fix bug" --description "Description" --label "agent:ready"

# List board lists
glab api projects/{id}/boards/{board_id}/lists --jq '.[].label.name'

# Move card
glab api --method PUT projects/{id}/issues/{issue_iid} --form 'state_event=start_work'

# Create branch
git push -o merge_request.create -o merge_request.target=main
```
