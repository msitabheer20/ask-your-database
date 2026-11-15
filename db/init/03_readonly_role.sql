-- The agent never connects as the owner. Read-only at the role level, so a
-- generated UPDATE fails in the database even if every check above it misses it.
create role ayd_ro login password 'ayd_ro';

grant connect on database ayd to ayd_ro;
grant usage on schema sales to ayd_ro;
grant select on all tables in schema sales to ayd_ro;
alter default privileges in schema sales grant select on tables to ayd_ro;

alter role ayd_ro set default_transaction_read_only = on;
alter role ayd_ro set statement_timeout = '8s';
