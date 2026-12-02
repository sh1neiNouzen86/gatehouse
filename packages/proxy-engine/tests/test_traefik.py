from gatehouse_proxy.traefik import RevisionStore, build_dynamic_config, detect_conflicts, render_yaml, validate_config, write_atomic
from gatehouse_shared.models import RouteSpec


def test_two_routes_build_validate_and_duplicate():
    routes = [
        RouteSpec(id='a', hostname='a.example.com', backend_url='http://100.95.1.1:8888', access='private'),
        RouteSpec(id='b', hostname='b.example.com', backend_url='http://100.95.1.2:8888', access='public_auth', tls=False),
    ]
    cfg = build_dynamic_config(routes)
    assert validate_config(cfg) == []
    assert render_yaml(cfg).splitlines()[0].startswith('# managed-by=gatehouse')
    assert cfg['http']['routers']['gh-a']['middlewares'] == ['gh-private-only']
    assert cfg['http']['middlewares']['gh-private-only'] == {'ipAllowList': {'sourceRange': ['100.64.0.0/10']}}
    assert cfg['http']['routers']['gh-b']['middlewares'] == ['gh-auth']
    assert cfg['http']['routers']['gh-b']['entryPoints'] == ['web']
    # Traefik refuses a file with an empty section, so a route without middleware must not write one.
    assert 'middlewares' not in build_dynamic_config([RouteSpec(id='p', hostname='p.example.com', backend_url='http://100.95.1.4:80', access='public')])['http']
    conflicts = detect_conflicts(routes + [RouteSpec(id='c', hostname='a.example.com', backend_url='http://100.95.1.3:8888')])
    assert any(c.kind == 'duplicate_hostname' and c.hostname == 'a.example.com' and set(c.route_ids) == {'a', 'c'} for c in conflicts)


def test_revision_store_and_write_atomic(tmp_path):
    store = RevisionStore(tmp_path / 'revs')
    r1 = store.save('one')
    r2 = store.save('two')
    assert store.list() == [r1, r2]
    assert store.get(r1) == 'one'
    assert store.previous(r2) == 'one'
    assert store.previous(r1) is None
    target = tmp_path / 'out.yml'
    write_atomic(str(target), 'hi')
    assert target.read_text() == 'hi'
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith('.tmp-')] == []
    assert [p.name for p in (tmp_path / 'revs').iterdir() if p.name.startswith('.tmp-')] == []
