-- Telegram, SMS and the test page next to WhatsApp.

-- SMS ids already handled. Twilio is polled, so the same message is seen many times. Kept apart from
-- "messages" because strangers are never logged there and DELETE EVERYTHING empties it: without this
-- table both would be answered (and paid for) again on every poll. Holds no phone number or text.
create table sms_seen (
  sid     text primary key,
  seen_at timestamptz not null default now()
);

-- whatsapp_usd counted every outbound message; keep it to WhatsApp and add SMS.
create or replace view v_daily_cost as
select d::date as day,
       coalesce((select sum(cost_usd_estimate) from messages m where m.direction = 'outbound' and m.channel = 'whatsapp' and m.created_at::date = d::date), 0) as whatsapp_usd,
       coalesce((select sum(cost_usd_estimate) from parse_runs p where p.created_at::date = d::date), 0) as llm_usd,
       coalesce((select count(*) from messages m where m.direction = 'outbound' and m.created_at::date = d::date), 0) as outbound_messages,
       coalesce((select count(*) from messages m where m.direction = 'inbound' and m.created_at::date = d::date), 0) as inbound_messages,
       coalesce((select sum(cost_usd_estimate) from messages m where m.direction = 'outbound' and m.channel = 'sms' and m.created_at::date = d::date), 0) as sms_usd
from generate_series((select coalesce(min(created_at), now()) from messages)::date, now()::date, interval '1 day') d;
