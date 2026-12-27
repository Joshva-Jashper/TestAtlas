-- Disposable acceptance only. Never seed these fixture users in a hosted project.
begin;
insert into auth.users(id) values ('10000000-0000-4000-8000-000000000001'),('10000000-0000-4000-8000-000000000002');
set local role testatlas_app;
select set_config('testatlas.owner_id','10000000-0000-4000-8000-000000000001',true);
insert into evidence values ('shared-attempt','artifact','private-a'::bytea);
select set_config('testatlas.owner_id','10000000-0000-4000-8000-000000000002',true);
insert into evidence values ('shared-attempt','artifact','private-b'::bytea);
do $$
begin
  if (select count(*) from evidence) <> 1 then raise exception 'Owner visibility failed'; end if;
  if (select convert_from(content,'UTF8') from evidence) <> 'private-b' then raise exception 'Foreign evidence exposed'; end if;
  begin
    insert into evidence(attempt_id,artifact_id,content,owner_id) values ('forged','x','x'::bytea,'10000000-0000-4000-8000-000000000001');
    raise exception 'Foreign owner insert accepted';
  exception when insufficient_privilege then null;
  end;
end $$;
reset role;
do $$
declare item record;
begin
  for item in select c.relname,c.relrowsecurity,c.relforcerowsecurity from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='public' and c.relkind='r' loop
    if not item.relrowsecurity or not item.relforcerowsecurity then raise exception 'Missing forced RLS'; end if;
    if has_table_privilege('anon',format('public.%I',item.relname),'SELECT,INSERT,UPDATE,DELETE') then raise exception 'Anonymous table access'; end if;
  end loop;
  if pg_has_role('authenticated','testatlas_app','MEMBER') or pg_has_role('anon','testatlas_app','MEMBER') then raise exception 'Client backend role membership'; end if;
end $$;
rollback;
