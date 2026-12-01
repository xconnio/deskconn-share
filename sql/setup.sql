-- Run once as a superuser against the account service's database (deskconn_account_service),
-- after its migrations created the deskconn schema. Safe to run again. `make db-setup` runs it.
--   psql -v share_db_user=... -v share_db_password=... -v account_service_db_user=... -f sql/setup.sql

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'share_db_user', :'share_db_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'share_db_user') \gexec
SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :'share_db_user', :'share_db_password') \gexec

SELECT format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), :'share_db_user') \gexec

-- Our schema: the share service owns it and runs its migrations there.
SELECT format('CREATE SCHEMA IF NOT EXISTS share AUTHORIZATION %I', :'share_db_user') \gexec

-- The account service's tables we read. REFERENCES lets share.shares point at them.
SELECT format('GRANT USAGE ON SCHEMA deskconn TO %I', :'share_db_user') \gexec
SELECT format(
    'GRANT SELECT, REFERENCES ON deskconn.users, deskconn.desktops, deskconn.desktop_user_access TO %I',
    :'share_db_user'
) \gexec
-- Recipients' registered keys, which the daemon checks their key exchange signature against.
SELECT format('GRANT SELECT ON deskconn.principals, deskconn.devices TO %I', :'share_db_user') \gexec

-- The account service reads share.shares: its cryptosign.verify lets in a share's named recipients.
SELECT format('GRANT USAGE ON SCHEMA share TO %I', :'account_service_db_user') \gexec
SELECT format('GRANT SELECT ON ALL TABLES IN SCHEMA share TO %I', :'account_service_db_user') \gexec
SELECT format(
    'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA share GRANT SELECT ON TABLES TO %I',
    :'share_db_user',
    :'account_service_db_user'
) \gexec
