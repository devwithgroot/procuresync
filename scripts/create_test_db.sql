-- Runs once when the local Postgres volume is first created.
-- A separate database so automated tests never touch the dev data.
CREATE DATABASE procuresync_test OWNER procuresync;
