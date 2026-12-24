-- Tables of the autocomplete designs, before load_names.py. Only in the spike's own database.
-- 1. Copy uri, type, source, default_label, labels and usage_count of the source database's
--    entity_labels into ent (COPY ... TO in a read-only session), then run the ALTER.
create table ent(uri text, type text, source text, default_label text, labels jsonb,
                 usage_count int);
alter table ent add column eid serial primary key;
-- 2. The input --names of load_names.py is this query's answer as tab-separated values, asked of
--    a QLever server with today's index (lines whose entity is an inner node, /node/..., removed):
--      PREFIX crm: <http://www.cidoc-crm.org/cidoc-crm/>
--      SELECT ?e ?lit WHERE { ?n crm:P190_has_symbolic_content ?lit .
--        ?n a crm:E33_E41_Linguistic_Appellation . ?e crm:P1_is_identified_by ?n }
create unlogged table names(eid int, type text, folded text collate "C", len int);
create unlogged table name_words(eid int, type text, word text collate "C", rank int);
