-- SMS sender numbers can be forged, so an SMS number counts only once its owner has sent back a one-time code
-- that Kanè texted to it (review finding 8).
create table sms_numbers (
  address      text primary key,
  verified_at  timestamptz not null
);

create table sms_codes (
  address     text not null,
  purpose     text not null,                 -- link | delete
  code_hash   text not null,                 -- keyed hash, never the code itself
  expires_at  timestamptz not null,
  sent_at     timestamptz not null,
  tries       int not null default 0,        -- wrong answers to this code
  day         date not null,                 -- sends are counted per day
  sends       int not null default 1,
  primary key (address, purpose)
);

-- Until now an SMS number was marked verified on its first message, with nothing checked.
update seller_channels set verified_at = null where channel = 'sms';
