#!/usr/bin/env bash
# Runs as postgres, on every boot. All operations are idempotent.
set -euo pipefail
psql -v ON_ERROR_STOP=1 -d postgres <<'SQL'
SELECT 'CREATE ROLE todo LOGIN PASSWORD ''todo'''
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'todo')\gexec
SELECT 'CREATE DATABASE todo OWNER todo'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'todo')\gexec
SQL
psql -v ON_ERROR_STOP=1 -d todo <<'SQL'
SET ROLE todo;
CREATE TABLE IF NOT EXISTS stops (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    x REAL NOT NULL,
    y REAL NOT NULL,
    color TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    url TEXT
);
SQL
PGPASSWORD=todo psql -h 127.0.0.1 -U todo -d todo -v ON_ERROR_STOP=1 -c 'SELECT count(*) FROM stops'
