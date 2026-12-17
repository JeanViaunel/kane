-- Kanè pilot schema (spec v1.1 §8, pilot profile §16.1).
-- Left out of the first version (§23.1): seller_auth / otp_challenges / auth_sessions (PIN and SMS),
-- eval tables and pgvector columns. They are added by later migrations when those phases start.

create extension if not exists pgcrypto;
create extension if not exists pg_trgm;

-- Sellers and identity -------------------------------------------------------
create table sellers (
  id               uuid primary key default gen_random_uuid(),
  phone_e164       text unique not null,
  display_name     text,
  business_type    text,
  currency_default text not null default 'HTG',     -- HTG | HTD (Haitian dollar = 5 HTG) | USD
  dola_means       text,                             -- null until asked once (§9.6): HTD | USD
  timezone         text not null default 'America/Port-au-Prince',
  summary_time     time not null default '19:00',
  reply_policy     text not null default 'confirm' check (reply_policy in ('confirm','quiet')),
  messaging_opt_in boolean not null default true,     -- false after STOP
  opt_in_at        timestamptz,                       -- record of opt-in (§4.1)
  opt_in_message_id uuid,
  status           text not null default 'pending' check (status in ('pending','active','suspended')),
  training_consent boolean not null default false,
  quiet_offered_at timestamptz,
  created_at       timestamptz not null default now(),
  activated_at     timestamptz
);

create table seller_channels (
  id              uuid primary key default gen_random_uuid(),
  seller_id       uuid not null references sellers(id) on delete cascade,
  channel         text not null,                     -- whatsapp | sms | voice
  address         text not null,                     -- wa_id / phone
  verified_at     timestamptz,
  last_inbound_at timestamptz,                       -- WhatsApp 24 h window
  unique (channel, address)
);

-- Raw, immutable log of everything received and sent (§3 principle 2) ----------
create table messages (
  id                   uuid primary key default gen_random_uuid(),
  seller_id            uuid references sellers(id) on delete cascade,
  direction            text not null check (direction in ('inbound','outbound')),
  channel              text not null,
  provider_message_id  text,
  kind                 text not null,                -- text | audio | button | image | system | other
  body                 text,
  media_uri            text,
  transcript           text,
  stt_confidence       real,
  cost_usd_estimate    numeric(10,5),
  status               text,                         -- outbound: queued | sent | delivered | read | failed | logged
  created_at           timestamptz not null default now(),
  unique (channel, provider_message_id)
);
create index messages_seller_created on messages (seller_id, created_at);

-- Products and the lexicon ---------------------------------------------------
create table products (
  id           uuid primary key default gen_random_uuid(),
  canonical    text not null unique,                 -- Kreyòl canonical name: 'diri'
  english      text,
  default_unit text,
  created_at   timestamptz not null default now()
);

create table product_aliases (
  id            uuid primary key default gen_random_uuid(),
  product_id    uuid not null references products(id) on delete cascade,
  seller_id     uuid references sellers(id) on delete cascade,  -- null = global alias
  alias_norm    text not null,
  alias_raw     text not null,
  source        text not null,                       -- seeded | confirmed | promoted
  support_count int not null default 1,
  created_at    timestamptz not null default now()
);
create unique index product_aliases_uniq on product_aliases (product_id, coalesce(seller_id, '00000000-0000-0000-0000-000000000000'::uuid), alias_norm);
create index product_aliases_norm on product_aliases (alias_norm);
create index product_aliases_trgm on product_aliases using gin (alias_norm gin_trgm_ops);

-- Customers (credit list, §4.8) ----------------------------------------------
create table customers (
  id         uuid primary key default gen_random_uuid(),
  seller_id  uuid not null references sellers(id) on delete cascade,
  name_raw   text not null,
  name_norm  text not null,
  created_at timestamptz not null default now(),
  unique (seller_id, name_norm)
);
create index customers_trgm on customers using gin (name_norm gin_trgm_ops);

-- Sales ------------------------------------------------------------------------
create table sale_events (
  id               uuid primary key default gen_random_uuid(),
  seller_id        uuid not null references sellers(id) on delete cascade,
  message_id       uuid not null references messages(id) on delete cascade,
  kind             text not null default 'sale' check (kind in ('sale','return')),
  occurred_at      timestamptz not null,
  total_amount     numeric(12,2),                    -- HTG; negative for returns; null = unpriced
  total_source     text,                             -- stated | line_items | computed | null
  amount_raw       numeric(12,2),                    -- as said, before currency conversion
  currency_raw     text,
  status           text not null default 'active' check (status in ('active','voided')),
  flag             text,                             -- null | price_conflict | low_confidence
  flag_notified    boolean not null default false,
  on_credit        boolean not null default false,
  customer_id      uuid references customers(id) on delete set null,
  parse_confidence real,
  revision         int not null default 1,
  created_at       timestamptz not null default now()
);
create index sale_events_seller_time on sale_events (seller_id, occurred_at);

create table sale_items (
  id            uuid primary key default gen_random_uuid(),
  sale_event_id uuid not null references sale_events(id) on delete cascade,
  product_id    uuid references products(id),
  product_raw   text not null,
  product_norm  text not null,                       -- canonical name if resolved, else normalized raw
  quantity      numeric(10,3) not null check (quantity > 0),
  unit          text,
  line_amount   numeric(12,2),                       -- HTG, when the seller gave it per item
  is_return     boolean not null default false,
  bundle_size   numeric(10,3)
);
create index sale_items_event on sale_items (sale_event_id);

create table sale_event_revisions (
  id               uuid primary key default gen_random_uuid(),
  sale_event_id    uuid not null references sale_events(id) on delete cascade,
  revision         int not null,
  cause_message_id uuid references messages(id) on delete set null,
  before_json      jsonb not null,
  after_json       jsonb not null,
  created_at       timestamptz not null default now()
);

-- Receivables ledger, append-only --------------------------------------------
create table debt_entries (
  id            uuid primary key default gen_random_uuid(),
  seller_id     uuid not null references sellers(id) on delete cascade,
  customer_id   uuid not null references customers(id) on delete cascade,
  kind          text not null check (kind in ('credit_sale','payment','adjustment')),
  amount        numeric(12,2),                       -- HTG; + owed, - paid; null = amount to confirm
  sale_event_id uuid references sale_events(id) on delete cascade,
  message_id    uuid not null references messages(id) on delete cascade,
  occurred_at   timestamptz not null,
  created_at    timestamptz not null default now()
);
create index debt_entries_seller_customer on debt_entries (seller_id, customer_id);

-- Prices (seller-stated in the first version; inference comes in Phase 2) --------
create table price_points (
  id          uuid primary key default gen_random_uuid(),
  seller_id   uuid not null references sellers(id) on delete cascade,
  product_id  uuid references products(id),
  product_norm text not null,
  unit        text,
  bundle_size numeric(10,3),
  price       numeric(12,2) not null,                -- HTG per unit (or per bundle)
  status      text not null check (status in ('inferred','confirmed','seller_stated','skipped')),
  confidence  real,
  valid_from  timestamptz not null default now(),
  valid_to    timestamptz,
  message_id  uuid references messages(id) on delete set null,
  evidence    jsonb,
  created_at  timestamptz not null default now()
);
create index price_points_current on price_points (seller_id, product_norm, valid_to);

-- Conversation state -----------------------------------------------------------
create table pending_prompts (
  seller_id  uuid primary key references sellers(id) on delete cascade,
  kind       text not null,
  payload    jsonb not null default '{}'::jsonb,
  expires_at timestamptz not null,
  created_at timestamptz not null default now()
);

-- Summaries and questions ------------------------------------------------------
create table summaries (
  id              uuid primary key default gen_random_uuid(),
  seller_id       uuid not null references sellers(id) on delete cascade,
  local_date      date not null,
  status          text not null,                     -- sent | skipped_no_sales | skipped_window_closed | skipped_opt_out
  payload         jsonb not null,
  sent_message_id uuid references messages(id) on delete set null,
  created_at      timestamptz not null default now(),
  unique (seller_id, local_date)
);

create table questions (
  id                  uuid primary key default gen_random_uuid(),
  seller_id           uuid not null references sellers(id) on delete cascade,
  message_id          uuid not null references messages(id) on delete cascade,
  intent              text not null,
  params              jsonb not null,
  result              jsonb,
  answered_message_id uuid references messages(id) on delete set null,
  created_at          timestamptz not null default now()
);

-- Parser runs: model output, tokens and cost for every LLM call ------------------
create table parse_runs (
  id            uuid primary key default gen_random_uuid(),
  seller_id     uuid references sellers(id) on delete cascade,
  message_id    uuid references messages(id) on delete cascade,
  parser        text not null,                       -- model id or 'rules'
  prompt_version text not null,
  output        jsonb,
  error         text,
  input_tokens  int,
  output_tokens int,
  cache_read_tokens int,
  latency_ms    int,
  cost_usd_estimate numeric(10,6),
  created_at    timestamptz not null default now()
);

-- Learning: labeled examples from seller confirmations and corrections (§14) -------
create table labeled_examples (
  id            uuid primary key default gen_random_uuid(),
  seller_id     uuid references sellers(id) on delete cascade,
  input_text    text not null,
  input_kind    text not null,
  model_output  jsonb not null,
  gold_output   jsonb not null,
  label_source  text not null,                       -- seller_correction | clarify_answer | staff
  model_version text not null,
  shareable     boolean not null default false,
  created_at    timestamptz not null default now()
);

-- Dead-letter table for jobs that failed after retries (§17.3) ---------------------
create table job_failures (
  id         bigserial primary key,
  job        text not null,
  key        text,
  error      text not null,
  created_at timestamptz not null default now()
);

create table audit_log (
  id         bigserial primary key,
  actor      text not null,                          -- system | staff:<id> | seller:<id>
  action     text not null,
  target     text,
  detail     jsonb,
  created_at timestamptz not null default now()
);

create table if not exists schema_migrations (
  version    text primary key,
  applied_at timestamptz not null default now()
);
