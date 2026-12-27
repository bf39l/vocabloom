-- Clone of the lookup result captured at favourite time (user decision
-- 2026-12-27): expanding a favourites row shows the stored snapshot — whether
-- it came from the verified dictionary or an AI/web source — without any
-- further fetch. NULL falls back to lazy lexical detail for rows created
-- before this migration.
ALTER TABLE favourites ADD COLUMN result_json TEXT;
