-- Tiered indexing: who chose a repository's level, and whether its passages were capped.
ALTER TABLE repos ADD COLUMN index_level_source TEXT NOT NULL DEFAULT 'auto';   -- auto | user
ALTER TABLE repos ADD COLUMN chunks_truncated INTEGER NOT NULL DEFAULT 0;
-- Levels set before tiering existed that differ from the old default were chosen by the user.
UPDATE repos SET index_level_source='user' WHERE index_level IN ('deep', 'metadata');
