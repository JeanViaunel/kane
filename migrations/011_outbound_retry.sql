-- Replies that could not be sent are tried again (three times in all, with a growing wait). A reply is claimed
-- ('sending') before the network call, so the sender after a commit and the scheduler never send the same one.
alter table messages add column if not exists send_attempts int not null default 0;
alter table messages add column if not exists next_send_at timestamptz;
create index if not exists messages_outbound_waiting on messages (created_at)
  where direction = 'outbound' and status in ('queued', 'failed', 'sending');
