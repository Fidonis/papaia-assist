-- The rights label of a reminder's text (ISB-B06, ASS-17-A5).
--
-- The code sets it from the context the text was written in, never the
-- model: `quelle` when the step or the recent turns showed a non-public
-- source, which `refs` then names; else `persoenlich`. A mail carries a fixed
-- sentence and the link instead of a text labelled `quelle`. Existing rows
-- keep the person's own words. The due service reads neither column.
ALTER TABLE assist.reminders ADD COLUMN label text NOT NULL DEFAULT 'persoenlich'
    CONSTRAINT reminders_label_check
    CHECK (label IN ('persoenlich', 'quelle')
           AND (label = 'persoenlich' OR jsonb_array_length(refs) > 0));
