# Public demo login

`POST /api/auth/demo-login` (no body, no credentials) starts a demo session for
demo.hashforgamers.com.

- Answers `{status, demo: true, vendors: [...], token, expires_in, owner_pin_hint}`.
  `vendors` are the demo account's cafes (`DEMO_ACCOUNT_ID`, default 17) limited to
  `DEMO_VENDOR_IDS` (default `41,98`).
- The token is a JWT with `demo: true`, `scope: "demo_read"`, at most 2 hours long.
- `/api/validatePin` with `Authorization: Bearer <demo token>` and the demo owner PIN
  (`DEMO_OWNER_PIN`, default `0000`) answers a cafe token with the same claims. The demo
  PIN is never stored and works only with a valid demo token; without one, `/validatePin`
  and `/login` behave exactly as before (the real password and PIN still work).
- `/api/refresh-token` refuses demo tokens: the demo ends after 2 hours.
- Every other write made with a demo token gets
  `403 {"demo": true, "message": "Demo mode: changes are not saved"}` (`utils/demo_mode.py`).
- Rate limit: `DEMO_LOGIN_RATE_LIMIT_PER_HOUR` (default 10) per IP, in Redis when reachable.
- Origin: requests with an `Origin` outside `DEMO_ALLOWED_ORIGINS`
  (default `https://demo.hashforgamers.com`, comma separated) are refused.

| Env | Default |
| --- | --- |
| `DEMO_LOGIN_ENABLED` | `true` |
| `DEMO_VENDOR_IDS` | `41,98` |
| `DEMO_ACCOUNT_ID` | `17` |
| `DEMO_OWNER_PIN` | `0000` |
| `DEMO_TOKEN_TTL_MINUTES` | `120` (capped at 120) |
| `DEMO_LOGIN_RATE_LIMIT_PER_HOUR` | `10` |
| `DEMO_ALLOWED_ORIGINS` | `https://demo.hashforgamers.com` |
