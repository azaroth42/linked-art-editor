-- Indexes and tables of the autocomplete designs, after load_names.py. Only in the spike's own database.
-- 1. Proposed design (and the plain range, trigram and word designs it was compared with).
set maintenance_work_mem='1GB';
create index nw_eid on name_words(eid);
create index n_eid on names(eid);
create index nw_range on name_words(type, word, rank, eid);
create index nw_l2 on name_words(type, left(word,2), rank, eid);
create index nw_l3 on name_words(type, left(word,3), rank, eid);
create index n_start on names(type, folded, len, eid);
vacuum analyze names;
vacuum analyze name_words;
vacuum analyze ent;
create extension if not exists pg_trgm;
create index n_trgm on names using gin (folded gin_trgm_ops);
create index n_tsv on names using gin (array_to_tsvector(array_remove(regexp_split_to_array(folded, '[\W_]+'), '')));
-- 2. Names with their stored word list (design steps_stored).
create unlogged table names2 as select eid,type,folded,len, array_to_tsvector(array_append(array_remove(regexp_split_to_array(folded,'[\W_]+'),''), '~'||type)) as tsv from names;
create index n2_tsv on names2 using gin(tsv);
create index n2_start on names2(type, folded, len, eid);
create index n2_eid on names2(eid);
vacuum analyze names2;
-- 3. Logged copies with a tenth of the entities, for pg_autocomplete_bench.py --write.
create table names2_l as select * from names2 where eid%10=0;
create table name_words_l as select * from name_words where eid%10=0;
create index on names2_l using gin(tsv); create index on names2_l(type, folded, len, eid); create index on names2_l(eid);
create index on name_words_l(eid); create index on name_words_l(type,word,rank,eid);
create index on name_words_l(type, left(word,2), rank, eid); create index on name_words_l(type, left(word,3), rank, eid);
vacuum analyze names2_l; vacuum analyze name_words_l;
