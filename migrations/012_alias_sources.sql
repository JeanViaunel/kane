-- Product words are learned from use, not from one reading (review finding 15).
-- source: seeded | promoted | confirmed (the seller said yes to a read-back) | learned (used several times with no
--         correction) | observed (seen, counted in support_count, not used for matching yet).
-- Until now every word was stored as 'confirmed' after a single reading. None of those came from a yes, so they are
-- relabelled as what they are. They stay in use; a correction of a sale that used one takes it back out.
update product_aliases set source = 'learned' where seller_id is not null and source = 'confirmed';
