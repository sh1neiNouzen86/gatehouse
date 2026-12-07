from gatehouse_ingress.cloudflare_tunnel import hostname_conflicts, inspect_tunnel


def test_tunnel_inspection_is_read_only_and_reports_conflicts_and_blocked(tmp_path):
    config = tmp_path / "config.yml"
    config.write_text("tunnel: abc\ningress:\n  - hostname: Jupyter.example.com\n    service: http://localhost:8888\n  - service: http_status:404\n")
    before = config.read_text()
    state = inspect_tunnel(str(config))
    assert state.status == "VERIFIED" and state.tunnel == "abc"
    assert hostname_conflicts(state, ["jupyter.example.com", "other.example.com"]) == ["jupyter.example.com"]
    assert config.read_text() == before
    assert inspect_tunnel(None).status == "BLOCKED"
