-- Seller tools (Dec 18, 2026): stock purchases and profit, supplier debts, sòl, market-closed days,
-- and the loan record page. Every table hangs off sellers(id) with on delete cascade, so
-- "EFASE TOUT" (delete everything) still removes all of a seller's data.

create table suppliers (
  id         uuid primary key default gen_random_uuid(),
  seller_id  uuid not null references sellers(id) on delete cascade,
  name_raw   text not null,
  name_norm  text not null,
  created_at timestamptz not null default now(),
  unique (seller_id, name_norm)
);
create index suppliers_trgm on suppliers using gin (name_norm gin_trgm_ops);

-- One row per purchase message ("achte 1 sak diri 3500"), with its lines in purchase_items.
create table purchases (
  id           uuid primary key default gen_random_uuid(),
  seller_id    uuid not null references sellers(id) on delete cascade,
  message_id   uuid not null references messages(id) on delete cascade,
  occurred_at  timestamptz not null,
  total_amount numeric(12,2),                       -- HTG; null = amount not said
  amount_raw   numeric(12,2),
  currency_raw text,
  supplier_id  uuid references suppliers(id) on delete set null,
  on_credit    boolean not null default false,
  paid_now     numeric(12,2),                       -- HTG paid at purchase time when part is on credit
  status       text not null default 'active' check (status in ('active','voided')),
  created_at   timestamptz not null default now()
);
create index purchases_seller_time on purchases (seller_id, occurred_at);

create table purchase_items (
  id           uuid primary key default gen_random_uuid(),
  purchase_id  uuid not null references purchases(id) on delete cascade,
  product_id   uuid references products(id),
  product_raw  text not null,
  product_norm text not null,
  quantity     numeric(10,3) not null check (quantity > 0),
  unit         text,                                -- sak, galon, lb ... or null (pieces)
  line_amount  numeric(12,2),                       -- HTG for this line
  unit_cost    numeric(12,4)                        -- HTG per one unit above (line_amount / quantity)
);
create index purchase_items_product on purchase_items (product_norm);

-- How many selling units one bulk unit gives: 1 sak diri = 25 mamit.
create table unit_conversions (
  seller_id    uuid not null references sellers(id) on delete cascade,
  product_norm text not null,
  bulk_unit    text not null,
  sell_unit    text,                                -- null: the units the seller writes sales in
  factor       numeric(10,3) not null check (factor > 0),
  updated_at   timestamptz not null default now(),
  primary key (seller_id, product_norm, bulk_unit)
);

-- What the seller owes suppliers: + owed, - paid.
create table supplier_entries (
  id          uuid primary key default gen_random_uuid(),
  seller_id   uuid not null references sellers(id) on delete cascade,
  supplier_id uuid not null references suppliers(id) on delete cascade,
  kind        text not null check (kind in ('purchase','debt','payment','adjustment')),
  amount      numeric(12,2) not null,
  purchase_id uuid references purchases(id) on delete cascade,
  message_id  uuid references messages(id) on delete set null,
  occurred_at timestamptz not null,
  created_at  timestamptz not null default now()
);
create index supplier_entries_seller on supplier_entries (seller_id, supplier_id);

-- Sòl (rotating savings group). One active sòl per seller.
create table sols (
  id         uuid primary key default gen_random_uuid(),
  seller_id  uuid not null references sellers(id) on delete cascade,
  share      numeric(12,2) not null check (share > 0),     -- HTG paid each round
  frequency  text not null check (frequency in ('day','week','month')),
  hands      int not null check (hands between 2 and 100), -- members, so rounds
  my_turn    int not null,
  start_date date not null,                                 -- date of round 1
  status     text not null default 'active' check (status in ('active','ended')),
  created_at timestamptz not null default now(),
  ended_at   timestamptz,
  check (my_turn between 1 and hands)
);
create unique index sols_one_active on sols (seller_id) where status = 'active';

create table sol_entries (
  id          uuid primary key default gen_random_uuid(),
  sol_id      uuid not null references sols(id) on delete cascade,
  seller_id   uuid not null references sellers(id) on delete cascade,
  kind        text not null check (kind in ('pay','receive')),
  amount      numeric(12,2) not null,
  message_id  uuid references messages(id) on delete set null,
  occurred_at timestamptz not null,
  created_at  timestamptz not null default now()
);
create index sol_entries_sol on sol_entries (sol_id, kind);

create table sol_reminders (
  sol_id     uuid not null references sols(id) on delete cascade,
  local_date date not null,
  kind       text not null,                                 -- pay | turn
  status     text not null,                                 -- sent | skipped_*
  created_at timestamptz not null default now(),
  primary key (sol_id, local_date)
);

-- Days the market did not take place ("mache pa t fèt jodi a"). Left out of averages and comparisons.
create table closed_days (
  seller_id  uuid not null references sellers(id) on delete cascade,
  local_date date not null,
  reason     text,
  message_id uuid references messages(id) on delete set null,
  created_at timestamptz not null default now(),
  primary key (seller_id, local_date)
);

-- Loan record pages the seller chose to make for a lender. The link token is stored hashed.
create table loan_pages (
  id             uuid primary key default gen_random_uuid(),
  seller_id      uuid not null references sellers(id) on delete cascade,
  token_hash     text not null unique,
  created_at     timestamptz not null default now(),
  expires_at     timestamptz not null,
  revoked_at     timestamptz,
  views          int not null default 0,
  last_viewed_at timestamptz
);
create index loan_pages_seller on loan_pages (seller_id);
