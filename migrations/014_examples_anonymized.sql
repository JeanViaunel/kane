-- Labelled examples are stored without names or phone numbers from now on (spec §14.8, review finding 23).
-- Rows written before this still hold the raw text: they are marked as such and are no longer shareable.
alter table labeled_examples add column if not exists anonymized boolean not null default false;
update labeled_examples set shareable = false where not anonymized;
