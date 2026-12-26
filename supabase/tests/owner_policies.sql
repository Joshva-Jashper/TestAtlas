-- Execute after bootstrap and migration in a disposable database, with ON_ERROR_STOP.
begin;
create function public.test_assert(ok boolean, label text) returns void
language plpgsql as $$
begin
  if ok is distinct from true then raise exception 'Assertion failed: %', label; end if;
end $$;
create function public.test_denied(statement text, expected_state text) returns void
language plpgsql as $$
begin
  begin
    execute statement;
  exception when others then
    if sqlstate = expected_state then return; end if;
    raise;
  end;
  raise exception 'Statement unexpectedly succeeded';
end $$;

insert into auth.users values
 ('11111111-1111-4111-8111-111111111111'),
 ('22222222-2222-4222-8222-222222222222');
insert into public.testatlas_runs values
 ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', '11111111-1111-4111-8111-111111111111', now(),
  '{"run_id":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"}'),
 ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', '22222222-2222-4222-8222-222222222222', now(),
  '{"run_id":"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"}');

set local role authenticated;
select set_config('request.jwt.claim.sub', '11111111-1111-4111-8111-111111111111', true);
insert into public.testatlas_profiles(user_id, display_name)
 values ('11111111-1111-4111-8111-111111111111', 'User A');
select test_assert((select count(*) = 1 from public.testatlas_profiles), 'own profile visible');
select test_assert((select count(*) = 1 from public.testatlas_runs), 'one own run visible');
select test_assert((select count(*) = 0 from public.testatlas_runs
 where id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'), 'other run hidden by exact ID');
select test_denied($q$insert into public.testatlas_profiles(user_id)
 values ('22222222-2222-4222-8222-222222222222')$q$, '42501');
update public.testatlas_profiles set display_name = 'Renamed A';
select test_assert((select display_name = 'Renamed A' from public.testatlas_profiles), 'own edit');
select test_denied($q$update public.testatlas_profiles set user_id =
 '22222222-2222-4222-8222-222222222222'$q$, '42501');
select test_denied('update public.testatlas_profiles set created_at = now()', '42501');
select test_denied('delete from public.testatlas_profiles', '42501');
select test_denied($q$insert into public.testatlas_profiles(user_id, created_at)
 values ('11111111-1111-4111-8111-111111111111', now())$q$, '42501');
select test_denied($q$insert into public.testatlas_runs values
 ('cccccccc-cccc-4ccc-8ccc-cccccccccccc',
 '11111111-1111-4111-8111-111111111111', now(),
 '{"run_id":"cccccccc-cccc-4ccc-8ccc-cccccccccccc"}')$q$, '42501');
select test_denied('update public.testatlas_runs set payload = payload', '42501');
select test_denied('delete from public.testatlas_runs', '42501');

select set_config('request.jwt.claim.sub', '22222222-2222-4222-8222-222222222222', true);
select test_assert((select count(*) = 0 from public.testatlas_profiles), 'other profile hidden');
insert into public.testatlas_profiles(user_id, display_name)
 values ('22222222-2222-4222-8222-222222222222', 'User B');
update public.testatlas_profiles set display_name = 'Unexpected edit'
 where user_id = '11111111-1111-4111-8111-111111111111';
select test_assert((select count(*) = 1 from public.testatlas_runs
 where id = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'), 'user B own run');
select set_config('request.jwt.claim.sub', '11111111-1111-4111-8111-111111111111', true);
select test_assert((select display_name = 'Renamed A' from public.testatlas_profiles),
 'cross-user update did not modify A');

select set_config('request.jwt.claim.sub', '', true);
select test_assert((select count(*) = 0 from public.testatlas_runs), 'missing subject sees no runs');
select test_assert((select count(*) = 0 from public.testatlas_profiles), 'missing subject sees no profiles');
set local role anon;
select test_denied('select * from public.testatlas_runs', '42501');
select test_denied('select * from public.testatlas_profiles', '42501');
reset role;
select test_denied($q$insert into public.testatlas_runs values
 ('cccccccc-cccc-4ccc-8ccc-cccccccccccc',
 '11111111-1111-4111-8111-111111111111', now(), '{"run_id":null}')$q$, '23514');
select test_denied($q$delete from auth.users
 where id = '11111111-1111-4111-8111-111111111111'$q$, '23503');
rollback;
\echo Owner-policy assertions passed
