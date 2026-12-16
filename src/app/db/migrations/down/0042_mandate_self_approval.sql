-- Back to a table that refuses an approval by the author. NOT VALID keeps
-- versions the author approved while four eyes were off; new rows are checked.
ALTER TABLE assist.mandates ADD CONSTRAINT mandates_check
    CHECK (approved_by IS NULL OR approved_by <> author) NOT VALID;
