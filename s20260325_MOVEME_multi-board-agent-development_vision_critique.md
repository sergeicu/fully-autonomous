# Vision Document Critique: Multi-Board Agent Development System

## Executive Summary

The Vision document (`s20260325_MOVEME_multi-board-agent-development_vision.md`) describes a compelling aspirational system but lacks the specificity required for engineering implementation. It reads as a product wishlist, not a technical specification. An engineer reading this document would have to make dozens of architectural decisions not addressed here.

**Verdict:** This document is a good starting point for a product discussion but would confuse any engineer trying to build the system.

---

## Critical Gaps

### 1. No Trigger Mechanism Defined

**Problem:** The Vision is contradictory about what triggers the agent.

It says:
- "Watches for new tasks moved to 'In Progress' or tagged for agent work"
- "Issue tagged `agent:ready`"
- "Card moved to 'In Progress' or board column"
- "Card moved to 'To Do' or board column"

**What it doesn't answer:**
- Is the trigger label-based or card-movement-based?
- If an issue has `agent:ready` but is in Backlog, does it trigger?
- If I move a card to "In Progress" column but don't add the label, does it trigger?
- If I add the label but don't move the card?
- What happens if I remove the label mid-work?

**Impact:** Any implementation will make different assumptions, leading to incompatible systems.

**Recommendation:** Define exactly: "Adding the `agent::ready` label to an open issue triggers the orchestrator to queue that task."

---

### 2. No Data Model Specified

**Problem:** The Vision mentions `tasks.db` but never defines the schema.

It implies:
- Tasks have a status
- Tasks belong to projects
- Tasks have agents assigned

**What it doesn't specify:**
- What tables exist?
- What columns?
- What are the relationships?
- How is state machine defined?
- What happens on crash recovery?

**Impact:** Without a schema, two engineers would build different databases. State management is foundational - it must be defined.

**Recommendation:** Specify complete SQL schema before building.

---

### 3. No Board Discovery Defined

**Problem:** The Vision shows "Connected Projects" table in CLAUDE.md example, implying configuration exists, but never explains:
- Where is this configuration stored?
- What format?
- How is a new board added?
- Can boards be auto-discovered or only manually configured?

**What it doesn't answer:**
- Do I edit a YAML file? JSON? Database?
- Do I run a command? Which?
- Can the orchestrator auto-detect new GitLab projects?
- If I have 50 repos but only want to monitor 3, how does that work?

**Impact:** Every implementation will have different configuration mechanisms.

**Recommendation:** State explicitly: "Configuration is in `~/orchestrator/config.yaml`. Each project is added manually."

---

### 4. No Repo Creation Story

**Problem:** The Vision assumes repos exist ("orchestrator watches boards"), but doesn't address:

- Must repos already exist?
- Can the orchestrator create repos?
- Or must repos be created manually first?

**Impact:** User could think "orchestrator manages everything" and expect it to create projects, but it can't.

**Recommendation:** Clearly state: "Repos must exist before the orchestrator can monitor them. The orchestrator does not create GitLab/GitHub projects."

---

### 5. No Security Model

**Problem:** The Vision mentions "Secret access | Only via env vars" but doesn't explain:
- Which tokens are needed?
- What scopes?
- How are they stored?
- How rotated?
- What isolation exists between agents?

**Impact:** High risk of token leakage or overprivileged agents.

**Recommendation:** Specify exact token types, scopes, and how they're managed.

---

### 6. No Deployment Model

**Problem:** The Vision describes what the orchestrator does, but not how it runs:
- Systemd service? Cron? Manual?
- What user? What permissions?
- How start/stop?
- What happens on reboot?

**Impact:** User might try to run it manually and forget to restart it.

**Recommendation:** Specify systemd unit file or explicit run instructions.

---

### 7. No Error Recovery Story

**Problem:** The Vision mentions troubleshooting ("tail logs") but doesn't explain:
- What happens if orchestrator crashes mid-task?
- How does it recover?
- Are tasks replayed?
- How does it detect zombie agents?

**Impact:** Production system without recovery is fragile.

**Recommendation:** Define crash recovery: reconcile state from GitLab API, don't trust local state.

---

### 8. No Scale Limits Defined

**Problem:** The Vision says it scales, but doesn't define:
- How many projects?
- How many concurrent agents?
- What degrades first?

**Impact:** User might try to scale to 100 projects and hit rate limits immediately.

**Recommendation:** Define Phase 1 limits: 10 projects, 3 agents.

---

### 9. No Multi-User Consideration

**Problem:** The Vision is clearly single-user (one person's orchestrator), but never states this:
- Is this single-user or multi-user?
- If multi-user, how do permissions work?
- Can two users spawn agents for same issue?

**Impact:** If extended to multi-user, current design won't support it.

**Recommendation:** State explicitly: "Phase 1 is single-user. Multi-user is out of scope."

---

### 10. No Communication Protocol Specified

**Problem:** The Vision shows commands (`status`, `start`, `ask`) but doesn't define:
- Is this a REPL? HTTP API? CLI script?
- What is the interface contract?
- Is there a chat interface?
- How does Discord/Slack fit in?

**Impact:** Everyone imagines different interfaces.

**Recommendation:** Define Phase 1 interface: "CLI only, via `orchestrator.sh` script."

---

## Detailed Gap Analysis

### A. Workflow Ambiguities

#### Who Moves Cards?

| Step in Vision | Question |
|----------------|----------|
| "2. READY FOR AGENT - Card moved to 'To Do'" | Who moves it? Human? |
| "3. ORCHESTRATOR DETECTS" | Detects what? Label? Position? |
| "4. SUB-AGENT EXECUTES - Updates board card to 'Review'" | Agent moves card? Or just label? |

**Problem:** The workflow mixes human actions and system actions without specifying who does what.

**Recommendation:** Define explicitly:
- Human moves card to "To Do" AND adds `agent::ready` label
- Orchestrator detects `agent::ready` label
- Orchestrator changes label to `agent::processing` (claim)
- Agent updates `status::review` label when PR opened
- Human moves card to "Done" after merge

#### What About Board API?

**Problem:** The Vision mentions "GitLab Board" but research shows Board API cannot move cards. The document doesn't acknowledge this limitation.

**Recommendation:** State: "This system uses labels as the source of truth for Kanban state, not the GitLab Board API."

---

### B. Technical Imprecision

#### GitHub vs GitLab Inconsistency

**Problem:** The Vision shows both GitHub and GitLab but doesn't address:
- Different APIs
- Different webhook events
- Different token formats
- Different board features

**Recommendation:** Start with GitLab only. Add GitHub later.

#### Orchestrator Commands Underspecified

**Example:** `start <issue>`

**Problems:**
- Which project? What if #42 exists in multiple?
- Is this synchronous or async?
- What if agent is already running?
- Does it return immediately or wait?

**Recommendation:** Define command contracts precisely.

---

### C. Missing Edge Cases

#### Multiple Label Changes

**Scenario:** Human adds `agent::ready`, then removes it 5 seconds later, then adds it again.

**Questions:**
- Does agent spawn? Stop? Ignore?
- What if agent is already spawned when second add happens?

**Recommendation:** Define: "Once `agent::processing` is set, removing `agent::ready` has no effect."

#### Concurrent Spawn Requests

**Scenario:** Same issue gets `agent::ready` added 3 times rapidly.

**Question:** Does it queue 3 tasks or 1?

**Recommendation:** Use database unique constraint to prevent duplicates.

---

### D. Undefined Boundaries

#### What Can the Agent NOT Do?

**Problem:** Vision says agent can "write/modify code, run tests, open PRs"

**Missing:**
- Can it run shell commands?
- Can it access environment variables?
- Can it make network requests?
- Can it read/write files outside the repo?
- Can it push to main?
- Can it delete branches?

**Recommendation:** Define explicit allowlist and blocklist.

#### What Happens to Failed Tasks?

**Problem:** Vision says "Issue marked with `agent:failed` label" but doesn't specify:
- Does it retry?
- How many times?
- Does human get notified?
- Can human manually retry?

**Recommendation:** Define retry policy: 2 retries, then human review.

---

### E. Missing Non-Functional Requirements

#### Performance

- How fast must agent spawn? (<30 seconds? <5 minutes?)
- How many API calls per poll cycle?
- What latency is acceptable?

#### Reliability

- What's the target uptime? (99%? 99.9%?)
- What's the recovery time objective?
- Is data loss acceptable?

#### Observability

- What metrics to collect?
- What to log?
- What to alert on?

**Recommendation:** Define at least basic metrics: queue depth, agent utilization, failure rate.

---

## Specific Recommendations by Section

### Section: Core Architecture

**Issue:** Diagram shows multiple agents per board but doesn't explain agent lifecycle.

**Fix:** Add agent lifecycle state machine.

### Section: Key Components

**Issue:** "Communication Layer" mentions Slack/Discord but doesn't explain integration.

**Fix:** Remove Slack/Discord from Phase 1 scope.

### Section: Project Management Structure

**Issue:** "Per-Project Setup" doesn't explain how orchestrator finds the CLAUDE.md.

**Fix:** Define: "Orchestrator clones repo to `~/orchestrator/work/{project-name}/` on first task. CLAUDE.md is in repo root."

### Section: Board Column Conventions

**Issue:** Doesn't clarify if these are labels or board columns.

**Fix:** State: "These are labels, not board columns. Label changes drive state."

### Section: Issue Labels

**Issue:** Suggests labels like `agent:in-progress` but GitLab convention is `agent::in-progress` (scoped).

**Fix:** Use scoped labels: `agent::ready`, `agent::processing`, etc.

### Section: Orchestrator Specification

**Issue:** Commands like `block <task>` don't specify who calls them.

**Fix:** Clarify these are human commands, not agent actions.

### Section: Sub-Agent Workflow

**Issue:** Step 6 says "YOUR REVIEW" but doesn't define when human reviews.

**Fix:** Define: "Human reviews within same business day. If no response in 24h, agent sends reminder."

### Section: Implementation Phases

**Issue:** Phase 1 says "Day 1" but doesn't define success criteria.

**Fix:** Add concrete success criteria for each phase.

---

## Summary: What Would Still Be Unclear After Reading

Even after reading the Vision, the following would be completely unclear:

1. **How exactly does the agent detect a new task?** Label change? Card movement? Both?
2. **Where is configuration stored and what format?**
3. **What is the database schema?**
4. **Do repos need to exist first?**
5. **Who creates the GitLab/GitHub projects?**
6. **How does the agent get API tokens?**
7. **How do you start/stop the orchestrator?**
8. **What happens if orchestrator crashes with running agents?**
9. **Can two agents work on same issue?**
10. **How does the agent handle failures?**
11. **What is the exact CLI command syntax?**
12. **How does Claude Code integrate with this?**

---

## Conclusion

The Vision has good high-level structure and clear motivation, but lacks the technical precision required for implementation. It needs:

1. **Complete data model** (schema)
2. **Exact trigger definition** (label, not card movement)
3. **Configuration format** (config.yaml)
4. **Deployment model** (systemd)
5. **Security model** (token scopes, env var handling)
6. **Error recovery** (crash reconciliation)
7. **Scope boundaries** (Phase 1 = GitLab only, CLI only, single-user)

The accompanying PRD document (`s20260325_MOVEME_multi-board-agent-development_prd.md`) addresses these gaps and provides a concrete, implementable specification.
