-- The language Kanè answers in. Null = never chosen = Kreyòl.
alter table sellers add column language text check (language in ('ht', 'en', 'fr'));
