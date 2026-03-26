# Multi-Board Agent Development System - Implementation Plan

## Philosophy: Start Stupidly Small

This plan prioritizes **demonstrating value in the first hour** over building a perfect system. Every phase ends with a working system, however minimal.

**Core principle:** Get something working end-to-end in Phase 1. Improve in subsequent phases. Do not over-engineer early phases.

---

## Phase 0: Prerequisites (30 minutes)

### Goal: Have a working GitLab repo with one test issue

### Steps

1. **Create a test GitLab project** (if you don't have one)
   ```bash
   # Via GitLab UI:
   # 1. Go to GitLab > New Project > Create blank project
   # 2. Name it "orchestrator-test"
   # 3. Make it private

   # Or via API:
   curl --request POST \
     --header "PRIVATE-TOKEN: $GITLAB_TOKEN" \
     --data "name=orchestrator-test" \
     --data "visibility=private" \
     "https://gitlab.com/api/v4/projects"
   ```

2. **Create labels in the project**
   ```bash
   # Install glab if needed
   brew install glab  # macOS
   # or: pip install glab

   # Authenticate
   glab auth login

   # Create required labels
   glab label create --name "agent::ready" --color "#5843AD" --description "Ready for agent"
   glab label create --name "agent::processing" --color "#22863A" --description "Agent working"
   glab label create --name "agent::done" --color "#2E8B57" --description "Work complete"
   glab label create --name "agent::failed" --color "#CB2431" --description "Agent failed"
   ```

3. **Create one simple test issue**
   ```bash
   glab issue create \
     --title "Test: Add hello world function" \
     --description "Create a simple hello world function in Python. Add tests." \
     --label "agent::ready"
   ```

4. **Verify you can see it via API**
   ```bash
   glab api projects/:id/issues?labels=agent::ready
   ```

### Deliverable
- One GitLab project with `agent::ready` label
- One issue with `agent::ready` label
- Confirmed `glab` CLI works from your machine

---

## Phase 1: Manual Single-Board Agent (2 hours)

### Goal: Manually trigger ONE agent to complete ONE issue

**This is the minimum viable system. No polling, no webhooks, no queue.**

### What You'll Build

```
Human → runs script → Agent runs → PR created
```

### Steps

1. **Set up directory structure**
   ```bash
   mkdir -p ~/orchestrator
   cd ~/orchestrator
   mkdir -p logs work
   ```

2. **Create minimal config.yaml**
   ```yaml
   gitlab:
     token_env_var: GITLAB_TOKEN

   projects:
     - name: test-project
       gitlab_project_id: "YOUR_PROJECT_ID"  # Find with: glab api projects | jq '.[] | {name, id}'
       labels:
         trigger: "agent::ready"
         in_progress: "agent::processing"
         done: "agent::done"
   ```

3. **Create simple agent worker script** (`agent_worker.py`)
   ```python
   #!/usr/bin/env python3
   """Simple agent that claims one issue and does the work."""

   import os
   import sys
   import subprocess
   import requests

   GITLAB_TOKEN = os.environ['GITLAB_TOKEN']
   GITLAB_URL = os.environ.get('GITLAB_URL', 'https://gitlab.com')
   PROJECT_ID = sys.argv[1]
   ISSUE_IID = sys.argv[2]

   # 1. Claim the issue
   requests.put(
       f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/issues/{ISSUE_IID}",
       headers={"PRIVATE-TOKEN": GITLAB_TOKEN},
       json={
           "add_labels": "agent::processing",
           "remove_labels": "agent::ready"
       }
   )

   # 2. Clone the repo
   # (You'd need to get the repo URL from the project API)

   # 3. Create branch, make changes, push, create MR
   # (Simplified - actual implementation would be more complete)

   print(f"Completed issue #{ISSUE_IID}")
   ```

4. **Test the manual trigger**
   ```bash
   cd ~/orchestrator
   PROJECT_ID=12345 ISSUE_IID=1 python agent_worker.py 12345 1
   ```

5. **Verify:**
   - Issue label changed to `agent::processing`
   - Branch created in repo
   - MR opened
   - Label changed to `agent::done`

### Deliverable
- One issue completed by manually running a script
- Agent branch exists in repo
- MR opened and merged (manually)

### Success Criteria
- You understand the full flow: claim → work → PR → close
- No automation yet, but you know what needs automating

---

## Phase 2: Basic Orchestrator with Polling (4 hours)

### Goal: Orchestrator runs continuously, detects `agent::ready` issues, spawns agents

### What You'll Add

- Orchestrator main loop (polling)
- SQLite state database
- Agent pool (max 2 concurrent)
- CLI commands

### Steps

1. **Create database schema**
   ```sql
   CREATE TABLE tasks (
       id INTEGER PRIMARY KEY,
       project_id TEXT,
       issue_iid INTEGER,
       status TEXT DEFAULT 'pending',
       agent_id TEXT,
       created_at TIMESTAMP
   );
   ```

2. **Create orchestrator main loop**
   ```python
   # orchestrator.py (simplified)
   import time
   import sqlite3

   DB = "orchestrator.db"

   def poll_boards():
       conn = sqlite3.connect(DB)
       projects = conn.execute("SELECT * FROM projects").fetchall()

       for project in projects:
           # GET issues with agent::ready label
           issues = glab_api_get_issues(project, "agent::ready")

           for issue in issues:
               # Add to queue if not already
               existing = conn.execute(
                   "SELECT id FROM tasks WHERE issue_iid=? AND project_id=?",
                   (issue['iid'], project['id'])
               ).fetchone()

               if not existing:
                   conn.execute(
                       "INSERT INTO tasks (project_id, issue_iid, status) VALUES (?, ?, 'pending')",
                       (project['id'], issue['iid'])
                   )
                   print(f"Queued: #{issue['iid']}")

       conn.commit()
       conn.close()

   def process_queue():
       conn = sqlite3.connect(DB)
       # Get pending tasks, spawn agents (max 2)
       # ...
       conn.close()

   while True:
       poll_boards()
       process_queue()
       time.sleep(60)  # Poll every 60 seconds
   ```

3. **Create agent spawner**
   ```python
   def spawn_agent(task):
       proc = subprocess.Popen([
           'python', 'agent_worker.py',
           task['project_id'],
           task['issue_iid']
       ])
       return proc.pid
   ```

4. **Create CLI interface**
   ```bash
   #!/bin/bash
   case "$1" in
       status) python -m orchestrator status ;;
       list) python -m orchestrator list "$2" ;;
       spawn) python -m orchestrator spawn "$2" "$3" ;;
       *) echo "Usage: orchestrator {status|list|spawn}" ;;
   esac
   ```

5. **Run it**
   ```bash
   python orchestrator.py &
   echo $! > orchestrator.pid
   ```

6. **Test:**
   ```bash
   # Create a new issue with agent::ready
   glab issue create --title "Test 2" --label "agent::ready"

   # Wait 60 seconds
   # Check logs - should see it queued and agent spawned

   # Check orchestrator status
   ./orchestrator.sh status
   ```

### Deliverable
- Orchestrator daemon running
- Automatically detects new `agent::ready` issues
- Spawns agents for them
- Shows status via CLI

### Success Criteria
- Adding `agent::ready` label to any issue in monitored project
- Within 60 seconds, orchestrator picks it up
- Agent spawns and starts working

---

## Phase 3: Add GitHub Integration (3 hours)

### Goal: Orchestrator monitors both GitLab AND GitHub

### What You'll Add

- GitHub API client
- Unified board abstraction
- Dual polling

### Steps

1. **Install GitHub CLI**
   ```bash
   brew install gh
   gh auth login
   ```

2. **Add GitHub to config**
   ```yaml
   github:
     token_env_var: GITHUB_TOKEN

   github_projects:
     - name: my-github-project
       owner: myusername
       repo: myrepo
       labels:
         trigger: "agent::ready"
   ```

3. **Add GitHub polling function**
   ```python
   def poll_github_board(project):
       # Use gh CLI for simplicity
       result = subprocess.run([
           'gh', 'api', 'repos/{owner}/{repo}/issues',
           '--jq', '.[] | select(.labels[] | .name == "agent::ready")'
       ], capture_output=True)
       # Parse and queue...
   ```

4. **Unified status command**
   ```bash
   # Shows both GitLab and GitHub
   ./orchestrator.sh status

   # Output:
   # GitLab: test-project (In Progress: 1)
   # GitHub: my-github-project (In Progress: 0)
   ```

### Deliverable
- Orchestrator monitors at least one GitLab and one GitHub project
- Unified status view

---

## Phase 4: Add Webhook Receiver (2 hours)

### Goal: Sub-30-second response time via webhooks

### What You'll Add

- FastAPI webhook server
- GitLab webhook registration
- GitHub webhook registration

### Steps

1. **Install FastAPI**
   ```bash
   pip install fastapi uvicorn
   ```

2. **Create webhook receiver**
   ```python
   from fastapi import FastAPI, Header
   app = FastAPI()

   @app.post("/webhook/gitlab")
   async def gitlab_webhook(x_gitlab_token: str = Header(None)):
       if x_gitlab_token != os.environ['WEBHOOK_SECRET']:
           return {"error": "unauthorized"}, 401

       payload = await request.json()
       # Fast-track: add to queue immediately
       # (bypass 60-second poll wait)
       queue.fast_track(payload)
       return {"status": "ok"}
   ```

3. **Register webhook in GitLab**
   ```bash
   # Get webhook URL (you need a public URL or use ngrok for dev)
   # Settings > Webhooks > Add new webhook
   # URL: https://your-server.com/webhook/gitlab
   # Triggers: Issues events
   # Secret: (set a secret token)
   ```

4. **Configure webhook endpoint in orchestrator**
   ```yaml
   webhook:
     enabled: true
     port: 8000
     secret_env_var: WEBHOOK_SECRET
   ```

### Deliverable
- Webhooks registered on GitLab/GitHub
- Issue label changes trigger within seconds
- Polling continues as fallback

---

## Phase 5: Add Gmail Integration (4 hours)

### Goal: Receive task requests via email, send notifications

### What You'll Add

- Gmail API integration (via MCP or direct API)
- Email-to-task parser
- Status notifications via email

### Steps

1. **Set up Gmail API credentials**
   - Create Google Cloud project
   - Enable Gmail API
   - Create OAuth2 credentials
   - Store refresh token

2. **Create email worker**
   ```python
   def check_gmail():
       # Get unread emails from INBOX
       # Parse for task requests
       # Create issue in GitLab with parsed content
       # Add agent::ready label
   ```

3. **Add to orchestrator loop**
   ```python
   while True:
       poll_gitlab_boards()
       poll_github_boards()
       check_gmail()  # New
       process_queue()
       send_pending_emails()  # New
       time.sleep(60)
   ```

4. **Email format for tasks**
   ```
   Subject: [agent] Fix login bug

   Body:
   Project: my-project
   Priority: high

   Users cannot login with special characters in password.
   Please investigate and fix.
   ```

### Deliverable
- Can receive task requests via email
- Orchestrator creates issues from emails
- Status updates sent back via email

---

## Phase 6: Add Discord Integration (3 hours)

### Goal: Chat with orchestrator via Discord

### What You'll Add

- Discord bot
- Discord command parser
- Status responses in Discord

### Steps

1. **Create Discord bot**
   - Go to Discord Developer Portal
   - Create application
   - Add bot to server
   - Get bot token

2. **Add to orchestrator**
   ```python
   import discord

   @client.event
   async def on_message(message):
       if message.content.startswith('!status'):
           await message.channel.send(get_status_text())
       elif message.content.startswith('!list'):
           await message.channel.send(get_tasks_text())
   ```

3. **Configure**
   ```yaml
   discord:
     enabled: true
     token_env_var: DISCORD_TOKEN
     channel_ids:
       - "123456789"
   ```

### Deliverable
- Bot responds to `!status`, `!list`, `!start` in Discord
- Notifications sent when tasks complete

---

## Phase 7: Add LinkedIn/Twitter Integration (4 hours)

### Goal: Cross-post content, monitor mentions

### What You'll Add

- LinkedIn API (requires approval)
- Twitter API v2
- Content publishing workflow
- Mention monitoring

### Steps

1. **LinkedIn OAuth**
   - Create LinkedIn app
   - Get access token
   - Implement OAuth flow

2. **Twitter API v2**
   - Create Twitter Developer account
   - Create App with read/write permissions
   - Get Bearer token

3. **Create social MCP server**
   ```python
   @mcp.tool()
   async def post_linkedin(content: str) -> dict:
       """Post content to LinkedIn."""
       # LinkedIn API call
       pass

   @mcp.tool()
   async def post_twitter(content: str) -> dict:
       """Post content to Twitter/X."""
       # Twitter API call
       pass

   @mcp.tool()
   async def monitor_mentions() -> list:
       """Get recent mentions."""
       # Twitter/LI API call
       pass
   ```

### Deliverable
- Can post updates to LinkedIn/Twitter
- Can receive mentions/messages
- Integrates with task workflow

---

## Phase 8: Scaling & Productionization (ongoing)

### Items to Address

| Area | Issue | Solution |
|------|-------|----------|
| Concurrency | More than 3 agents needed | Docker-based agent isolation |
| Persistence | SQLite bottleneck | PostgreSQL |
| Reliability | No HA | Multiple orchestrator instances with leader election |
| Monitoring | No metrics | Prometheus + Grafana |
| Alerting | No notifications | PagerDuty/OpsGenie integration |
| Security | Token sprawl | Vault for secrets management |
| Testing | No tests | Integration test suite |

### When to Do Each

**Docker when:**
- You want to limit agent resource usage
- You need reproducible agent environments
- You're running agents on remote machines

**PostgreSQL when:**
- You have 20+ projects
- Multiple orchestrator instances
- Need concurrent writes at scale

**HA when:**
- Orchestrator downtime = missed tasks
- You need 24/7 coverage

---

## Timeline Summary

| Phase | Duration | What You Get |
|-------|----------|--------------|
| Phase 0 | 30 min | Test repo ready |
| Phase 1 | 2 hours | Manual agent execution |
| Phase 2 | 4 hours | Automated polling orchestrator |
| Phase 3 | 3 hours | GitHub + GitLab monitoring |
| Phase 4 | 2 hours | Webhook for real-time |
| Phase 5 | 4 hours | Gmail integration |
| Phase 6 | 3 hours | Discord integration |
| Phase 7 | 4 hours | LinkedIn/Twitter |
| Phase 8 | ongoing | Production hardening |

**Total to basic multi-platform: ~22 hours**
**Full social integration: ~30 hours**

---

## Daily Execution Recommendation

1. **Day 1 Morning**: Phase 0 + Phase 1 (2.5 hours)
   - Get one issue completed manually
   - Prove the concept works

2. **Day 1 Afternoon**: Phase 2 (4 hours)
   - Get polling working
   - Walk away with running system

3. **Day 2**: Phase 3 + Phase 4 (5 hours)
   - Add GitHub
   - Add webhooks

4. **Day 3+**: Phase 5-7 as desired
   - Add integrations as needed

---

## What NOT To Do In Early Phases

1. **Don't build a containerized agent system yet**
   - Subprocess is fine until you hit resource limits

2. **Don't build multi-user support yet**
   - Single user is fine for personal productivity

3. **Don't build auto-discovery**
   - Manual config is explicit and debuggable

4. **Don't build a web UI yet**
   - CLI is sufficient and simpler

5. **Don't build sophisticated routing**
   - Simple FIFO queue is fine for <10 projects

6. **Don't worry about rate limits yet**
   - You're far from GitLab's limits at this scale

---

## Success Checkpoints

### End of Phase 1
```
$ python agent_worker.py 12345 1
Queued: #1
Branch: agent/1-test created
MR: https://gitlab.com/project/-/merge_requests/5
Done.
```
Issue completed, PR merged (manually).

### End of Phase 2
```
$ ./orchestrator.sh status
GitLab: orchestrator-test [In Progress: 1]
  #1: Fix login bug [agent-12345] Running 12min
```
Orchestrator running, auto-detecting issues.

### End of Phase 3
```
$ ./orchestrator.sh status
GitLab: orchestrator-test [In Progress: 1]
GitHub: my-project [In Progress: 0]
```
Multi-platform monitoring working.

---

## Appendix: Minimal Files to Create

### Phase 1 (Manual) - 3 files
```
~/orchestrator/
├── config.yaml         # 15 lines
├── agent_worker.py     # 50 lines
└── README.md          # How to run
```

### Phase 2 (Polling) - 4 files
```
~/orchestrator/
├── config.yaml
├── orchestrator.py    # 150 lines
├── agent_worker.py
├── db.py              # 30 lines - SQLite helpers
└── cli.py             # 50 lines - commands
```

### Phase 2 Complete System - ~10 files
```
~/orchestrator/
├── config.yaml
├── orchestrator.py
├── agent_worker.py
├── db.py
├── cli.py
├── github_client.py
├── gitlab_client.py
├── requirements.txt
├── README.md
└── tests/
    └── test_orchestrator.py
```
