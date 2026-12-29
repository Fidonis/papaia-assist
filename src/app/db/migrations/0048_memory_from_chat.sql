-- What the chat does to the memory, with the rights it needs (ADR 0042, ADR 0049).
--
-- "Change: ..." on a saved card is carried out by assist-core, like deleting
-- from a card. The function changes only an entry of `assist.principal`, the
-- person of the transaction, whoever calls it.
GRANT EXECUTE ON FUNCTION assist.memory_correct(bigint, text, text) TO assist_core;

-- "Delete conversation" also removes the references to the sources that the
-- deleted turns showed, so they label no later entry. The row rule keeps it to
-- the person's own rows; assist-api reads no reference (`refs`).
GRANT SELECT (person, room), DELETE ON assist.memory_source_marks TO assist_api;
