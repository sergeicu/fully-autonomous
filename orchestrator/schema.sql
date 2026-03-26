-- Schema for the orchestrator state database.
--
-- Three tables:
--   tasks   - one row per GitHub issue, tracks the full lifecycle.
--   agents  - one row per spawned agent subprocess.
--   events  - append-only audit log for all state transitions.

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_number INTEGER NOT NULL,
    repo_owner TEXT NOT NULL DEFAULT '',
    repo_name TEXT NOT NULL DEFAULT '',
    title TEXT,
    description TEXT,
    status TEXT DEFAULT 'pending',
    task_type TEXT DEFAULT 'action',   -- 'action' or 'question'
    agent_id TEXT,
    branch_name TEXT,
    pr_url TEXT,
    pr_number INTEGER,
    error TEXT,
    retry_count INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    started_at TIMESTAMP,
    completed_at TIMESTAMP,
    UNIQUE(issue_number, repo_owner, repo_name)
);

CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    task_id INTEGER,
    pid INTEGER,
    status TEXT DEFAULT 'busy',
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

-- Indexes to keep polling queries fast even with thousands of tasks.
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_issue ON tasks(issue_number);
CREATE INDEX IF NOT EXISTS idx_agents_status ON agents(status);
