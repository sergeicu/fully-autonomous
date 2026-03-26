# Prompt for Building the Multi-Board Agent Orchestration System

---

## Files to Read First

Read these files in order:
1. `s20260325_MOVEME_multi-board-agent-development_prd.md` - The primary specification
2. `s20260325_MOVEME_multi-board-agent-development_architecture.md` - Technical details
3. `s20260325_MOVEME_multi-board-agent-development_plan.md` - Phase 1 implementation steps
4. `s20260325_MOVEME_multi-board-agent-development_risks.md` - Known risks to avoid

---

## Your Task

Build the Multi-Board Agent Orchestration System as specified in the PRD.

**Start with Phase 1 only** - the minimal working system:
- Single GitLab instance
- Polling-based (60-second intervals)
- Label-based Kanban (NOT GitLab Board API)
- Up to 10 monitored projects
- Up to 3 concurrent sub-agents
- SQLite for state persistence
- CLI for human interaction

**Do NOT implement yet:**
- GitHub integration
- Webhook receiver
- Gmail/Discord integrations
- Multi-user support

---

## Key Architectural Decisions (Already Made)

1. **Labels are source of truth, not Board API** - GitLab Board API cannot move cards programmatically

2. **Trigger mechanism** - Adding `agent::ready` label to an open issue triggers the orchestrator

3. **Manual project configuration** - Each project is added to `config.yaml`, no auto-discovery

4. **Repos must pre-exist** - Orchestrator does NOT create GitLab projects

5. **Human triggers, agent claims** - Human adds `agent::ready`, orchestrator changes to `agent::processing` to claim

---

## Implementation Order

### Step 1: Directory Structure
Create `~/orchestrator/` with:
```
orchestrator/
├── config.yaml
├── orchestrator.py
├── agent_worker.py
├── orchestrator.sh
├── db.py
├── cli.py
├── state.db (will be created)
└── logs/
└── work/
```

### Step 2: Database Schema
Create SQLite tables as specified in PRD Section 3.

### Step 3: Configuration
Create `config.yaml` with format from PRD Section 4.

### Step 4: Core Orchestrator Loop
Implement polling, task queue, agent pool as in PRD Section 6.

### Step 5: Sub-Agent Worker
Implement `agent_worker.py` with responsibilities in PRD Section 7.

### Step 6: CLI Interface
Implement `orchestrator.sh` with commands in PRD Section 5.

### Step 7: GitLab API Integration
Use endpoints in PRD Section 8.

### Step 8: Deployment
Create systemd service file as in PRD Section 9.

---

## Critical Implementation Details

### Labels to Use (Scoped)
- `agent::ready` - trigger
- `agent::processing` - agent working
- `agent::done` - complete
- `agent::failed` - error
- `status::backlog`, `status::todo`, `status::in-progress`, `status::review`, `status::done`

### Token Handling
- Store token as environment variable
- Reference by name in config (`token_env_var: GITLAB_TOKEN`)
- NEVER put actual tokens in config files

### Database Location
`~/orchestrator/state.db`

### Config Location
`~/orchestrator/config.yaml`

### Agent Log Location
`~/orchestrator/logs/agent-{pid}.log`

---

## Success Criteria (Test Your Implementation)

1. Orchestrator starts and runs continuously
2. Config file is read on startup
3. GitLab API is polled every 60 seconds
4. Issues with `agent::ready` label are detected within 60 seconds
5. Agents spawn for pending tasks (up to max_concurrent_agents)
6. Agents create branches and open MRs
7. Task status is tracked in SQLite
8. CLI commands work: status, list, stop, logs
9. Failed agents are detected and marked
10. Heartbeat mechanism detects stale agents

---

## First Test

1. Create a test GitLab project
2. Add the required labels to it
3. Create one issue with `agent::ready` label
4. Start the orchestrator
5. Verify it detects the issue within 60 seconds
6. Verify it spawns an agent and opens an MR

---

## When Stuck

Refer to:
- `s20260325_MOVEME_multi-board-agent-development_prd.md` - Detailed specification
- `s20260325_MOVEME_multi-board-agent-development_architecture.md` - Why decisions were made
- `s20260325_MOVEME_multi-board-agent-development_plan.md` - Step-by-step Phase 1

---

## Questions to Answer Before Proceeding

If any of these are unclear, ask before implementing:
1. Which GitLab instance? (gitlab.com or self-hosted?)
2. Where should the orchestrator run? (local machine? server?)
3. What language/framework? (Python assumed in PRD)
4. Authentication method? (Personal Access Token confirmed?)
