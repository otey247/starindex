-- Implicit signs of interest in a repository (see indexing/tiers.py). One row per distinct
-- occasion: a search it ranked highly in, a report that cited it, a day an agent read it,
-- a research run that loaded its documentation.
CREATE TABLE repo_signals (
    repo_id    INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL,              -- search_hit | cited | agent_read | deepened
    key        TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (repo_id, kind, key)
);
