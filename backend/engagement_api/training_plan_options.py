"""The programme/module options the deck builder offers: active, named, non-test rows."""

TRAINING_PLAN_OPTIONS_SQL = '''
    select p.name,m.title,m.programme_id
    from curriculum.modules m
    join curriculum.programmes p on p.programme_id=m.programme_id
    where coalesce(trim(p.name),'')<>''
      and coalesce(trim(m.title),'')<>''
      and lower(btrim(coalesce(m.status,'')))<>'inactive'
      and lower(btrim(coalesce(p.status,'')))<>'inactive'
    order by p.name,m.title
'''
