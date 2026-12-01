# Decisions

1. One uv project at the repo root; Python packages are import roots listed in `pyproject.toml` (`pythonpath`) instead of separate installable packages. Layout differs slightly from the plan: one module per provider instead of one directory per provider.
2. Management API needs a bearer token from `GATEHOUSE_API_TOKEN`; there is no default token. The Vite dev proxy adds the header so the token is not in the browser bundle.
3. Applying a deployment only writes Traefik dynamic files owned by Gatehouse (`gh-` prefix, ownership header). DNS and tunnel changes are skipped unless explicitly enabled.
4. Test suite is capped at fewer than 15 tests for the whole project (owner request); tests cover the riskiest behavior only. Feature work comes first.
5. Mockup images cannot be generated here (no image tool); the five prompts are kept in `docs/design/mockups/PROMPTS.md`.
