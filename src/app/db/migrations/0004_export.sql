-- Information and export of all data of one person in one step (DS-08).
-- The function finds every table of the schema with a column that names a
-- person, so a new table is covered without a change here. Sealed credentials
-- leave only as metadata. Only assist-api may call it, and only for the
-- signed-in person (checked in code, DS-06).
CREATE FUNCTION assist.export_person(p_person text) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = assist, pg_temp AS $$
DECLARE
    v_out   jsonb := '{}'::jsonb;
    v_rows  jsonb;
    v_table text;
    v_cols  text[];
    v_where text;
BEGIN
    FOR v_table, v_cols IN
        SELECT c.table_name, array_agg(c.column_name::text ORDER BY c.column_name)
          FROM information_schema.columns c
          JOIN information_schema.tables t
            ON t.table_schema = c.table_schema AND t.table_name = c.table_name
         WHERE c.table_schema = 'assist' AND t.table_type = 'BASE TABLE'
           AND c.column_name IN ('owner', 'person', 'author', 'approved_by', 'set_by',
                                 'revoked_by', 'actor', 'object', 'principal', 'deputy',
                                 'delegator')
         GROUP BY c.table_name
         ORDER BY c.table_name
    LOOP
        SELECT string_agg(format('%I = $1', col), ' OR ') INTO v_where FROM unnest(v_cols) col;
        EXECUTE format(
            'SELECT coalesce(jsonb_agg(to_jsonb(x) - %L - %L - %L - %L), ''[]''::jsonb)'
            ' FROM assist.%I x WHERE %s',
            'ciphertext', 'nonce', 'wrapped_key', 'key_nonce', v_table, v_where)
          INTO v_rows USING p_person;
        v_out := v_out || jsonb_build_object(v_table, v_rows);
    END LOOP;
    RETURN jsonb_build_object('person', p_person, 'tables', v_out);
END;
$$;

REVOKE ALL ON FUNCTION assist.export_person(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION assist.export_person(text) TO assist_api;
