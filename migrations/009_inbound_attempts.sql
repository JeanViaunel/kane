-- An inbound message is stored and committed before anything else happens to it (status 'received'), so a
-- failure while it is processed can no longer lose it. The retry job counts its tries here: a message that
-- keeps failing reaches the limit instead of being tried for ever.
alter table messages add column if not exists attempts int not null default 0;
create index if not exists messages_inbound_waiting on messages (created_at)
  where direction = 'inbound' and status in ('received', 'parse_pending');
