-- Read-only views for pilot staff (§7.14 pilot profile: SQL views + weekly CSV, no admin console).
-- Phone numbers are masked in every view.

create or replace function mask_phone(p text) returns text language sql immutable as $$
  select case when p is null then null
              when length(p) <= 8 then '****'
              else left(p, 4) || repeat('*', length(p) - 8) || right(p, 4) end
$$;

-- One row per seller per local day with at least one active sale.
create or replace view v_seller_days as
select s.id as seller_id,
       mask_phone(s.phone_e164) as phone,
       (e.occurred_at at time zone s.timezone)::date as local_date,
       count(*) as sales,
       sum(e.total_amount) as total_htg
from sellers s
join sale_events e on e.seller_id = s.id and e.status = 'active'
group by 1, 2, 3;

-- Pilot success metric (§23.1 review): days logged per ISO week per seller.
create or replace view v_weekly_activity as
select seller_id, phone,
       date_trunc('week', local_date)::date as week_start,
       count(*) as days_logged,
       (count(*) >= 4) as active_4_plus
from v_seller_days
group by 1, 2, 3;

-- Messages that need a human look: low confidence, clarifications, parser errors, voided or corrected sales.
create or replace view v_parse_review as
select m.id as message_id,
       mask_phone(s.phone_e164) as phone,
       m.created_at,
       coalesce(m.transcript, m.body) as text,
       r.parser, r.output->>'type' as parsed_type,
       (r.output->>'confidence')::real as confidence,
       r.error
from messages m
join sellers s on s.id = m.seller_id
left join lateral (
  select * from parse_runs pr where pr.message_id = m.id order by pr.created_at desc limit 1
) r on true
where m.direction = 'inbound'
  and (r.error is not null
       or (r.output->>'confidence')::real < 0.85
       or r.output->>'clarification_needed' is not null
       or exists (select 1 from sale_events e where e.message_id = m.id and (e.status = 'voided' or e.revision > 1 or e.flag is not null)));

-- Cost per day: outbound WhatsApp estimates plus LLM spend.
create or replace view v_daily_cost as
select d::date as day,
       coalesce((select sum(cost_usd_estimate) from messages m where m.direction = 'outbound' and m.created_at::date = d::date), 0) as whatsapp_usd,
       coalesce((select sum(cost_usd_estimate) from parse_runs p where p.created_at::date = d::date), 0) as llm_usd,
       coalesce((select count(*) from messages m where m.direction = 'outbound' and m.created_at::date = d::date), 0) as outbound_messages,
       coalesce((select count(*) from messages m where m.direction = 'inbound' and m.created_at::date = d::date), 0) as inbound_messages
from generate_series((select coalesce(min(created_at), now()) from messages)::date, now()::date, interval '1 day') d;
