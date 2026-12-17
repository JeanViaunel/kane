-- Self sign-up, monitoring and admin controls (see docs/Kane-Setup-Guide.md, "Running the pilot").

-- Switches changed from the admin page or the Telegram ops commands, without a redeploy.
-- Keys: signup_mode {"mode": allowlist|invite|open}, signup_daily_cap {"n": 20},
--       rules_only {"on": bool, "by": ..., "day": ...}, hold_outbound {"on": bool}.
create table app_settings (
  key        text primary key,
  value      jsonb not null,
  updated_at timestamptz not null default now(),
  updated_by text
);

-- Invite codes: the code a seller types (or that a wa.me or t.me link types for them) to join.
create table invite_codes (
  code       text primary key,                 -- upper-case letters, digits and dashes
  source     text not null,                    -- where it was handed out: a market, a flyer, a person
  max_uses   int,                              -- null = no limit
  uses       int not null default 0,
  expires_at timestamptz,
  ended_at   timestamptz,
  created_by text not null,
  created_at timestamptz not null default now()
);

alter table sellers
  add column source           text,            -- invite code source, 'list' for allowed numbers, 'open'
  add column invite_code      text references invite_codes(code) on delete set null,
  add column access           text not null default 'ok' check (access in ('ok','paused','blocked')),
  add column nudged_at        timestamptz,     -- the one "send me your first sale" reminder
  add column report_tip_at    timestamptz,     -- the one "try RAPÒ" line in a summary
  add column paused_notice_at timestamptz;

-- One row per day (Haiti time): counts only, so history stays when a seller deletes their data.
create table daily_metrics (
  day         date primary key,
  data        jsonb not null,
  computed_at timestamptz not null default now()
);

-- Report page opens. seller_id goes to null when the seller deletes everything.
create table report_views (
  id         bigserial primary key,
  seller_id  uuid references sellers(id) on delete set null,
  period     text not null,
  created_at timestamptz not null default now()
);
create index report_views_created on report_views (created_at);

-- Counts of events that leave no other row, such as people turned away. No phone number, no text.
create table ops_counters (
  day  date not null,
  name text not null,
  n    int not null default 0,
  primary key (day, name)
);

-- Small state for the ops jobs: last digest day, open alerts, last heartbeat.
create table ops_state (
  key        text primary key,
  value      jsonb not null,
  updated_at timestamptz not null default now()
);

-- One-time sign-in links for the admin page, sent to the ops Telegram chat. Only a hash is kept.
create table admin_logins (
  token_hash text primary key,
  expires_at timestamptz not null,
  used_at    timestamptz,
  created_at timestamptz not null default now()
);

create index messages_created on messages (created_at);
create index sale_events_created on sale_events (created_at);
create index parse_runs_created on parse_runs (created_at);
