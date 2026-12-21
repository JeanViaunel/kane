-- Data and report links carry this number. Asking for a new link raises it, so every earlier link of that
-- seller stops working at once instead of living on for the rest of its 24 hours.
alter table sellers add column if not exists link_version int not null default 0;
