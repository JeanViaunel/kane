-- The day a customer said they will pay a credit sale ("l ap peye jedi"), as a date. Null when none was said.
alter table debt_entries add column if not exists due_on date;
