-- Due date of a case for follow-ups (FA-19); nullable, so existing cases stay valid.
ALTER TABLE assist.cases ADD COLUMN due_at timestamptz;
