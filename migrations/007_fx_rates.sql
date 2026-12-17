-- Gourdes for 1 US dollar, one row per source and the day the source gives for it.
create table fx_rates (
  day         date        not null,
  source      text        not null check (source in ('brh', 'exchangerate-api', 'currency-api')),
  reference   numeric(10,4) not null check (reference > 0),
  bank_buy    numeric(10,4),
  bank_sell   numeric(10,4),
  street_buy  numeric(10,4),
  street_sell numeric(10,4),
  fetched_at  timestamptz not null default now(),
  primary key (source, day)
);
