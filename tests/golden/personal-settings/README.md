# Recorded answers of the personal settings contract

Written by `tests/api/test_personal_settings_golden.py` from the real routes of
assist-api over the test app (stand-in token verifier, stand-in export of
assist-db; not a live system). The personal settings area copies these files
and replays them in its own tests, so a change of shape breaks a test there.

Regenerate after an intended change:

    ASSIST_UPDATE_GOLDEN=1 uv run --locked pytest -q tests/api/test_personal_settings_golden.py

Each file is `{request: {method, path, headers, body?}, status, headers, body}`;
`request.headers` holds only `If-Match` and `Idempotency-Key` when they were sent, the answer headers only
`content-type`, `cache-control` and `etag` when present.

There are no placeholders: the person is the fixed id
`4c0a5b1e-0000-4000-8000-000000000001`, and every version (`etag`) is a hash
over the group and its values, so it is the same on every run.

| File | Answer |
|---|---|
| `get.json` | `GET /api/v1/me/personal-settings`, every group |
| `put-200.json` | group `assistant` replaced with the version read |
| `put-412.json` | the same version once more: `stale` |
| `put-428.json` | without `If-Match`: `precondition_required` |
| `put-422.json` | an unknown key and a value that is no option: `invalid` |
| `put-403-step-up.json` | widening `approvals` without a fresh sign-in |
| `summary.json` | `GET /api/v1/me/data/summary` with titled categories |
| `v2-summary.json` | `GET /api/v2/me/data/summary`: categories with count, purpose and retention (default periods) |
| `delegations.json` | `GET /api/v1/me/delegations`: what assist-gate holds for the person, with its purposes |
| `delegation-revoke-204.json` | `DELETE /api/v1/me/delegations/{id}/{purpose}`: one purpose withdrawn, no body |
| `delegation-revoke-404.json` | the same for a delegation that is not the person's |
