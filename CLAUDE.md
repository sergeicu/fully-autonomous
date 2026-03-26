# Project: Fully Autonomous Agent Orchestrator

## Overview

This repository contains an autonomous agent orchestration system that monitors GitHub issues and spawns AI coding agents to implement solutions.

## Multi-Repo Architecture

The orchestrator watches multiple GitHub repositories. Each target repository must be cloned locally on the server. Configure repos in `config.yaml` under the `github.repos` section.

Example config:
```yaml
github:
  repos:
    - owner: "sergeicu"
      repo: "fully-autonomous"
      local_path: "./"
    - owner: "sergeicu"
      repo: "another-project"
      local_path: "/lab-share/repos/another-project"
```

## Repository Structure

- `orchestrator/` - The orchestrator daemon source code (Python). Do NOT modify these files unless the issue specifically asks you to.
- `config.yaml` - Orchestrator configuration (gitignored - contains local paths)
- `logs/` - Runtime logs (gitignored)
- `data/` - SQLite database (gitignored)
- `worktrees/` - Git worktrees for agent isolation (gitignored, per-repo)
- `s20260325_*.md` - Design documents and specifications

## Tech Stack

- Python 3.10+
- SQLite for state persistence
- GitHub REST API via `requests` library
- Git worktrees for branch isolation

## Conventions

- Branch naming: `agent/{issue_number}-{short-description}`
- Commit messages: Reference the issue number, e.g., "Fix #42: description"
- Target branch: `main`
- Test command: None yet (no test suite)
- Linting: None configured yet

## For AI Agents Working on Issues

When you are assigned an issue:
1. Read this file first for project context
2. Read the issue description carefully
3. Implement the changes described
4. If tests exist, run them
5. Stage, commit, and push your changes
6. Do NOT create pull requests - the orchestrator handles that
7. Do NOT modify GitHub labels
8. Do NOT force push or push to main
9. Focus only on files relevant to the issue
10. If you cannot complete the task, commit what you have with "WIP:" prefix

## Current State

The orchestrator supports multi-repo operation. The design documents describe the system architecture and implementation plan.
