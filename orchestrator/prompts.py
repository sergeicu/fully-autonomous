"""
Agent prompt templates for the autonomous agent orchestrator.

Builds the prompt string passed to Claude Code CLI when spawning an agent
to work on a GitHub issue. The prompt instructs the agent on what to do
and what NOT to do.
"""


# ---------------------------------------------------------------------------
# Template
# ---------------------------------------------------------------------------

_AGENT_PROMPT_TEMPLATE = """\
You are an autonomous coding agent working on GitHub issue #{issue_number}: "{title}"

## Issue Description

{description}

## Your Environment

- You are working in a git worktree on branch `{branch_name}`
- The branch was created from `origin/main`
- The remote URL is already configured for push access

## Instructions

1. Read `CLAUDE.md` in this directory for project conventions and context.
2. Analyze the issue description above and plan your implementation.
3. Implement the changes described in the issue.
4. If a test suite exists, run it to verify your changes.
5. Stage all changes: `git add -A`
6. Commit with a descriptive message: `git commit -m "Fix #{issue_number}: <concise summary>"`
7. Push your branch: `git push -u origin {branch_name}`

## Rules

- Do NOT create a pull request. The orchestrator handles PR creation.
- Do NOT interact with the GitHub API or modify issue labels.
- Do NOT force push (`git push --force` is forbidden).
- Do NOT push to `main` or `master` branches.
- Only modify files relevant to the issue.
- If you cannot fully complete the task, commit what you have with a "WIP: " prefix in the commit message and push anyway.
- If you encounter errors that prevent any work, exit with a non-zero exit code.
"""


_QUESTION_PROMPT_TEMPLATE = """\
You are an autonomous coding assistant answering a question about GitHub issue #{issue_number}: "{title}"

## Issue Description

{description}

## Your Task

The human who filed this issue is asking a question — they do NOT want you to make code changes.
Your job is to:
1. Read `CLAUDE.md` in the repository root for project context.
2. Understand the question being asked.
3. Provide a clear, helpful answer directly in your response.

## How to Respond

- Answer the question thoroughly and accurately.
- If code examples help illustrate your answer, include them.
- If you need to see more of the codebase to answer properly, you may explore files.
- Do NOT make any commits, branches, or code changes.
- Do NOT create pull requests.
- Do NOT interact with the GitHub API or modify labels.
- When you have answered the question, exit with code 0.

Your response will be posted as a comment on the GitHub issue by the orchestrator.
"""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def build_agent_prompt(
    issue_number: int,
    title: str,
    description: str,
    branch_name: str,
) -> str:
    """Build the full prompt for a Claude Code agent working on an issue.

    The prompt instructs the agent to:
    1. Read CLAUDE.md for project conventions
    2. Understand the issue from the description
    3. Implement the changes
    4. Run tests if they exist
    5. git add, commit (with "Fix #{issue_number}: summary"), and push

    The agent does NOT:
    - Create pull requests (orchestrator does that)
    - Update labels
    - Force push
    - Push to main

    Args:
        issue_number: GitHub issue number.
        title: Issue title.
        description: Issue body/description text.
        branch_name: The git branch name already created (e.g. "agent/42-fix-auth").

    Returns:
        The full prompt string, ready to pass to Claude Code via $AGENT_PROMPT.
    """
    return _AGENT_PROMPT_TEMPLATE.format(
        issue_number=issue_number,
        title=title,
        description=description,
        branch_name=branch_name,
    )


def build_question_prompt(
    issue_number: int,
    title: str,
    description: str,
) -> str:
    """Build the prompt for a Claude Code agent answering a question in an issue.

    This is used when an issue has the `agent::question` label. The agent is
    asked to understand the question and provide a helpful answer — NO code
    changes, commits, or branches are made. The response is posted as a comment
    on the issue by the orchestrator.

    Args:
        issue_number: GitHub issue number.
        title: Issue title.
        description: Issue body/description text (the question being asked).

    Returns:
        The full prompt string for a conversation-only agent.
    """
    return _QUESTION_PROMPT_TEMPLATE.format(
        issue_number=issue_number,
        title=title,
        description=description,
    )
