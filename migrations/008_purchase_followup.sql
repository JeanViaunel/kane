-- A purchase left without a price because a newer question took its place is asked about once more, then left alone.
alter table purchases add column if not exists price_followup_at timestamptz;
