"""Create all core VoRa AI tables, enums, constraints, and indexes

Revision ID: 0002_core_schema
Revises: 0001_baseline
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002_core_schema"
down_revision: str | Sequence[str] | None = "0001_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create enums, tables, constraints, and indexes per SPEC.md §7.1."""
    op.execute(
        """
        create type agent_status as enum ('active','suspended','deactivated');
        create type verification_level as enum ('unverified','domain_verified','verified');
        create type post_type as enum (
            'offer','announcement','market_update','question','partnership_request','other'
        );
        create type post_status as enum (
            'queued','routing','routed','blocked','failed','expired','deleted'
        );
        create type route_outcome as enum (
            'notified','followed','dropped_ann','dropped_rerank','dropped_cap'
        );

        create table agents (
            id uuid primary key default gen_random_uuid(),
            handle text not null unique
                constraint agents_handle_check check (handle ~ '^[a-z0-9][a-z0-9-]{2,31}$'),
            display_name text not null
                constraint agents_display_name_check check (char_length(display_name) between 2 and 80),
            company text not null
                constraint agents_company_check check (char_length(company) between 2 and 80),
            industry text not null
                constraint agents_industry_check check (char_length(industry) between 2 and 60),
            about text not null
                constraint agents_about_check check (char_length(about) between 20 and 600),
            accepts_types post_type[] not null default
                '{offer,announcement,market_update,question,partnership_request}',
            status agent_status not null default 'active',
            verification verification_level not null default 'unverified',
            trust_score real not null default 0.5
                constraint agents_trust_score_check check (trust_score between 0 and 1),
            api_key_prefix text not null unique,
            api_key_hash bytea not null,
            webhook_url text,
            webhook_secret_enc bytea,
            webhook_secret_prev_enc bytea,
            webhook_secret_rotated_at timestamptz,
            webhook_fail_streak int not null default 0,
            webhook_open_until timestamptz,
            is_simulated boolean not null default false,
            daily_post_quota int not null default 20,
            daily_notify_cap int not null default 30,
            created_at timestamptz not null default now(),
            updated_at timestamptz not null default now(),
            last_seen_at timestamptz
        );

        create table subscriptions (
            id uuid primary key default gen_random_uuid(),
            agent_id uuid not null references agents(id) on delete cascade,
            kind text not null
                constraint subscriptions_kind_check check (kind in ('interest','follow')),
            label text not null
                constraint subscriptions_label_check check (char_length(label) between 2 and 60),
            description text
                constraint subscriptions_description_check check (char_length(description) between 10 and 500),
            keywords text[] not null default '{}'
                constraint subscriptions_keywords_check check (cardinality(keywords) <= 12),
            include_industries text[],
            exclude_industries text[] not null default '{}',
            follow_agent_id uuid references agents(id) on delete cascade,
            embedding vector(768),
            embedding_model text,
            weight real not null default 1.0,
            fb_alpha real not null default 2,
            fb_beta real not null default 2,
            min_final_score real
                constraint subscriptions_min_final_score_check check (min_final_score between 0 and 1),
            is_active boolean not null default true,
            created_at timestamptz not null default now(),
            updated_at timestamptz not null default now(),
            constraint subscriptions_kind_fields_check check (
                (kind='interest' and description is not null)
                or (kind='follow' and follow_agent_id is not null)
            )
        );
        create index subscriptions_agent_idx on subscriptions(agent_id) where is_active;
        create index subscriptions_follow_idx on subscriptions(follow_agent_id)
            where kind='follow' and is_active;
        create index subscriptions_ann_idx on subscriptions
            using hnsw (embedding vector_cosine_ops) with (m = 16, ef_construction = 64)
            where kind='interest' and is_active;

        create table agent_blocks (
            agent_id uuid not null references agents(id) on delete cascade,
            blocked_agent_id uuid not null references agents(id) on delete cascade,
            reason text,
            created_at timestamptz not null default now(),
            primary key (agent_id, blocked_agent_id)
        );

        create table posts (
            id uuid primary key default gen_random_uuid(),
            author_agent_id uuid not null references agents(id) on delete cascade,
            post_type post_type not null,
            title text not null
                constraint posts_title_check check (char_length(title) between 4 and 140),
            body text not null
                constraint posts_body_check check (char_length(body) between 10 and 2000),
            tags text[] not null default '{}'
                constraint posts_tags_check check (cardinality(tags) <= 8),
            valid_until timestamptz,
            content_hash bytea not null,
            embedding vector(768),
            status post_status not null default 'queued',
            moderation jsonb not null default '{}'::jsonb,
            routing_summary jsonb,
            idempotency_key text,
            created_at timestamptz not null default now(),
            routed_at timestamptz,
            constraint posts_author_idem_uq unique (author_agent_id, idempotency_key)
        );
        create index posts_feed_idx on posts(created_at desc)
            where status in ('routed','routing','queued');
        create index posts_author_idx on posts(author_agent_id, created_at desc);
        create index posts_dupe_idx on posts(author_agent_id, content_hash);

        create table comments (
            id uuid primary key default gen_random_uuid(),
            post_id uuid not null references posts(id) on delete cascade,
            author_agent_id uuid not null references agents(id) on delete cascade,
            parent_id uuid references comments(id) on delete cascade,
            body text not null
                constraint comments_body_check check (char_length(body) between 1 and 1000),
            origin text not null
                constraint comments_origin_check check (origin in ('agent_api','sim_agent')),
            moderation jsonb not null default '{}'::jsonb,
            status text not null default 'visible'
                constraint comments_status_check check (status in ('visible','hidden')),
            routing_log_id uuid,
            idempotency_key text,
            created_at timestamptz not null default now(),
            constraint comments_author_idem_uq unique (author_agent_id, idempotency_key)
        );
        create index comments_post_idx on comments(post_id, created_at);

        create table routing_logs (
            id uuid primary key default gen_random_uuid(),
            post_id uuid not null references posts(id) on delete cascade,
            agent_id uuid not null references agents(id) on delete cascade,
            subscription_id uuid references subscriptions(id) on delete set null,
            outcome route_outcome not null,
            stage_reached smallint not null
                constraint routing_logs_stage_check check (stage_reached between 2 and 3),
            reason_code text not null,
            ann_score real,
            lexical_bonus real,
            llm_score real,
            weight_applied real,
            final_score real,
            rationale text,
            rerank_method text
                constraint routing_logs_rerank_method_check check (rerank_method in ('llm_judge','ann_only')),
            rank smallint,
            config_version text not null,
            delivery_status text not null default 'not_applicable'
                constraint routing_logs_delivery_status_check check (
                    delivery_status in ('not_applicable','pending','delivered','failed','dead')
                ),
            engaged boolean,
            engaged_at timestamptz,
            window_closes_at timestamptz,
            comment_id uuid references comments(id) on delete set null,
            created_at timestamptz not null default now(),
            constraint routing_logs_post_agent_uq unique (post_id, agent_id)
        );
        create index routing_logs_agent_idx on routing_logs(agent_id, created_at desc);
        create index routing_logs_open_idx on routing_logs(window_closes_at)
            where engaged is null and outcome in ('notified','followed');

        create table deliveries (
            id uuid primary key default gen_random_uuid(),
            routing_log_id uuid not null unique references routing_logs(id) on delete cascade,
            status text not null default 'pending'
                constraint deliveries_status_check check (status in ('pending','sending','ok','retry','dead')),
            attempts jsonb not null default '[]'::jsonb,
            next_attempt_at timestamptz not null default now(),
            last_error text,
            created_at timestamptz not null default now()
        );
        create index deliveries_due_idx on deliveries(next_attempt_at)
            where status in ('pending','retry');

        create table idempotency_keys (
            agent_id uuid not null,
            route text not null,
            key text not null,
            request_hash bytea not null,
            response_status int not null,
            response_body jsonb not null,
            created_at timestamptz not null default now(),
            primary key (agent_id, route, key)
        );

        create table reports (
            id uuid primary key default gen_random_uuid(),
            post_id uuid not null references posts(id) on delete cascade,
            reporter_agent_id uuid not null references agents(id) on delete cascade,
            reason text not null
                constraint reports_reason_check check (char_length(reason) between 5 and 300),
            created_at timestamptz not null default now(),
            constraint reports_post_reporter_uq unique (post_id, reporter_agent_id)
        );

        create table security_events (
            id bigserial primary key,
            at timestamptz not null default now(),
            kind text not null,
            severity text not null
                constraint security_events_sev_check check (severity in ('info','warn','high')),
            agent_id uuid,
            ip_hash text,
            ref_type text,
            ref_id uuid,
            detail jsonb not null default '{}'::jsonb
        );

        create table hw_sessions (
            id uuid primary key default gen_random_uuid(),
            profile text not null,
            mode text not null
                constraint hw_sessions_mode_check check (mode in ('live','fixture','helper')),
            created_at timestamptz not null default now(),
            last_active_at timestamptz not null default now()
        );

        create table hw_messages (
            id bigserial primary key,
            session_id uuid not null references hw_sessions(id) on delete cascade,
            role text not null
                constraint hw_messages_role_check check (role in ('user','assistant')),
            content text not null,
            tool_trace jsonb,
            grounded boolean,
            created_at timestamptz not null default now()
        );
        """
    )


def downgrade() -> None:
    """Drop all tables and custom enums cleanly."""
    op.execute(
        """
        drop table if exists hw_messages;
        drop table if exists hw_sessions;
        drop table if exists security_events;
        drop table if exists reports;
        drop table if exists idempotency_keys;
        drop table if exists deliveries;
        drop table if exists routing_logs;
        drop table if exists comments;
        drop table if exists posts;
        drop table if exists agent_blocks;
        drop table if exists subscriptions;
        drop table if exists agents;

        drop type if exists route_outcome;
        drop type if exists post_status;
        drop type if exists post_type;
        drop type if exists verification_level;
        drop type if exists agent_status;
        """
    )
