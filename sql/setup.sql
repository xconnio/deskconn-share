-- Run once as a superuser against the account service's database (deskconn_account_service),
-- after its migrations created share.shares. Safe to run again. `make db-setup` runs it.
--   psql -v share_db_user=... -v share_db_password=... -f sql/setup.sql

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'share_db_user', :'share_db_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'share_db_user') \gexec
SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :'share_db_user', :'share_db_password') \gexec

SELECT format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), :'share_db_user') \gexec
SELECT format('GRANT USAGE ON SCHEMA deskconn, share TO %I', :'share_db_user') \gexec

-- Read: who may share, and the keys recipients log in with.
SELECT format(
    'GRANT SELECT ON deskconn.users, deskconn.desktops, deskconn.desktop_user_access, deskconn.principals, deskconn.devices TO %I',
    :'share_db_user'
) \gexec
-- Write: the shares themselves.
SELECT format('GRANT SELECT, INSERT, UPDATE, DELETE ON share.shares TO %I', :'share_db_user') \gexec
-- The share site's sign-in codes.
SELECT format('GRANT SELECT, INSERT, DELETE ON share.sign_ins TO %I', :'share_db_user') \gexec
