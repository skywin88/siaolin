-- ==============================================================================
-- ZERO-BANDWIDTH HLS AGGREGATOR & DUAL-VPS ARCHITECTURE: DB ROLES & TUNING
-- Target: PostgreSQL 15/16 + PgBouncer (Transaction Pooling)
-- Least-Privilege RBAC: app_user (DML only), core_db_user (DDL+DML), edge_db_user
-- ==============================================================================

-- 1. KÍCH HOẠT POSTGRESQL EXTENSIONS
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "pg_trgm";
CREATE EXTENSION IF NOT EXISTS "unaccent";
CREATE EXTENSION IF NOT EXISTS "btree_gin";

-- 2. TẠO ROLES LEAST-PRIVILEGE (NOLOGIN mặc định; mật khẩu & LOGIN được cấp qua env trong docker-init-db-roles.sh)
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'app_user') THEN
        CREATE ROLE app_user NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'core_db_user') THEN
        CREATE ROLE core_db_user NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'edge_db_user') THEN
        CREATE ROLE edge_db_user NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
    END IF;
END $$;

-- Cấp quyền CONNECT động trên database hiện tại bằng EXECUTE format() hợp lệ
DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO app_user', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO core_db_user', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO edge_db_user', current_database());
END $$;

-- Schema public privileges (PG15+ revokes CREATE from PUBLIC, so explicitly grant CREATE to core_db_user for migrations)
GRANT USAGE ON SCHEMA public TO app_user;
GRANT USAGE, CREATE ON SCHEMA public TO core_db_user;
GRANT USAGE ON SCHEMA public TO edge_db_user;

-- APP_USER (Least-Privilege Runtime Application Role: chỉ DML + Sequences, không DDL/DROP DATABASE/SUPERUSER)
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app_user;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app_user;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_user;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO app_user;
-- Đảm bảo bảng & sequence do core_db_user tạo qua Django migrations tự động cấp quyền DML cho app_user
ALTER DEFAULT PRIVILEGES FOR ROLE core_db_user IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_user;
ALTER DEFAULT PRIVILEGES FOR ROLE core_db_user IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO app_user;

-- CORE_DB_USER: Toàn quyền trên bảng và sequences trong schema public (không SUPERUSER/CREATEDB/CREATEROLE)
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO core_db_user;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO core_db_user;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO core_db_user;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO core_db_user;

-- EDGE_DB_USER (Least Privilege Principle):
-- 2.1 Chỉ được quyền SELECT trên bảng danh mục, phim, tập phim, cấu hình, quảng cáo
GRANT SELECT ON ALL TABLES IN SCHEMA public TO edge_db_user;
ALTER DEFAULT PRIVILEGES FOR ROLE core_db_user IN SCHEMA public GRANT SELECT ON TABLES TO edge_db_user;
ALTER DEFAULT PRIVILEGES FOR ROLE core_db_user IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO edge_db_user;

-- 2.2 Được quyền SELECT, INSERT, UPDATE, DELETE trên các bảng tương tác người dùng
DO $$
DECLARE
    rw_tables text[] := ARRAY[
        'auth_user',
        'core_userprofile',
        'core_watchhistory',
        'core_bookmark',
        'core_review',
        'core_brokenreport',
        'core_tokendepositorder',
        'core_wallettransaction',
        'core_chatmessage',
        'password_resets'
    ];
    tbl text;
BEGIN
    FOREACH tbl IN ARRAY rw_tables LOOP
        IF EXISTS (SELECT FROM information_schema.tables WHERE table_schema = 'public' AND table_name = tbl) THEN
            EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE %I TO edge_db_user', tbl);
        END IF;
    END LOOP;
END $$;

GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO edge_db_user;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO edge_db_user;

-- 3. TINH CHỈNH AUTOVACUUM CHỐNG PHÌNH BẢNG (ANTI-BLOAT) CHO LƯỢT XEM CAO
DO $$
BEGIN
    IF EXISTS (SELECT FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'core_movie') THEN
        ALTER TABLE core_movie SET (
            autovacuum_vacuum_scale_factor = 0.05,
            autovacuum_vacuum_cost_limit = 1000,
            autovacuum_analyze_scale_factor = 0.02
        );
    END IF;
    IF EXISTS (SELECT FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'core_episode') THEN
        ALTER TABLE core_episode SET (
            autovacuum_vacuum_scale_factor = 0.05,
            autovacuum_analyze_scale_factor = 0.02
        );
    END IF;
END $$;
