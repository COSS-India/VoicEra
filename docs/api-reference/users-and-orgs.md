---
title: Users and organisations
description: Signup, login, email sign-in codes, password reset, membership, roles, and bot tokens.
---

## Users

`apps/api/app/routers/users.py`, prefix `/api/v1/users`.

### `POST /users/signup`

Public. `201`. Creates a user, a new organisation, and a `super_admin` membership in one call. This is the only way an organisation comes into existence.

```json
{
  "email": "you@example.com",
  "password": "a-strong-password",
  "organisation_name": "Acme Support"
}
```

Returns `UserLoginResponse`: `status`, `message`, `access_token`, `token_type`, `org_id`, `role`, `organisations` (a list of `{org_id, name, role}`), and `is_first_login`. A duplicate email returns `400`.

### `POST /users/login`

Public. Exchanges credentials for a JWT scoped to the user's default organisation.

```json
{ "email": "you@example.com", "password": "a-strong-password" }
```

Returns `UserLoginResponse`. Bad credentials return `401`.

`is_first_login` is what the dashboard uses to decide whether to show onboarding, and it is asymmetric across the three routes that share this schema:

* `true` from `POST /users/signup`, always.
* `true` from `POST /users/login` only when the user document has no `last_logged_in_at` — an account created before that field existed. Login writes the timestamp before responding, so a given account can see `true` at most once.
* `false` from `POST /users/switch-organisation`, which returns the same schema but never sets the flag.

### `POST /users/bot/token`

`X-API-Key`. The one route that trades the internal key for a JWT. The runtime and the campaign workers use it to call everything else.

```json
{ "org_id": "org_abc123" }
```

Returns `BotTokenResponse`: `access_token`, `token_type`, `org_id`, `role`. The role is always `admin` and the token's subject is the synthetic `bot@voicera.internal`. An unknown `org_id` returns `404`.

### `POST /users/switch-organisation`

Bearer. Reissues the token against another organisation you belong to, and persists that choice as your default for the next login.

```json
{ "org_id": "org_other" }
```

Returns `UserLoginResponse` with the new token. An organisation you are not a member of returns `400`.

### `GET /users/organisations`

Bearer. Organisations the caller is a member of, as an object with a `status` and the list.

### `GET /users/me`

Bearer. Returns `UserResponse` for the **active** organisation: `email`, `org_id`, `role`, `organisation_name`, `organisations` (every membership as `{org_id, name, role}`), and `created_at`. The joined fields are computed at read time, not stored on the user document.

### `GET /users/check/{email}`

Public. Invite helper. Optional `org_id` query parameter. Returns `CheckEmailResponse`: `exists`, `already_in_org`, `can_join`.

### `GET /users/{email}`

Bearer, self only. Any email other than the token's own returns `403 Not authorized to access this user's data`. Returns `UserResponse`.

<Warning>
`/users/check/{email}` is public and unauthenticated. It confirms whether an email has an account. That is deliberate — the invite form needs it — but it is an enumeration surface. Rate-limit it at your proxy.
</Warning>

### `GET /users/auth-options`

Public. Returns `{ "email_enabled": bool }`: whether this deployment can send email. The sign-in page shows "Email me a sign-in code" and "Forgot password?" only when it is `true`.

### `POST /users/login-code`

Public. Body `{ "email": "you@example.com" }`. Emails a 6-digit sign-in code that lasts 10 minutes. The reply is the same whether or not the address has an account; only existing accounts get an email. Returns `{status, message, expires_in, resend_after}` in seconds.

Limits: one send every 30 seconds per address, 5 sends per address and 20 per network in 15 minutes. Over a limit returns `429` with `detail: {code, message, retry_after}` and a `Retry-After` header (`code` is `resend_too_soon` or `too_many_requests`). `503` with `email_unavailable` when email is off.

### `POST /users/login-code/verify`

Public. Body `{ "email": "…", "code": "482913" }` (spaces and hyphens are ignored). Returns `UserLoginResponse` and marks the email verified. Each code allows 5 tries and works once. Errors carry `detail: {code, message}`: `wrong_code` (`400`, with `tries_left`), `code_expired` (`400`), `locked` (`429`), `no_organisation` (`403`). A code never creates an account.

### `POST /users/forgot-password`

Public. Body `{ "email": "you@example.com" }`. Emails a reset link that works once and lasts 1 hour, and returns the same `{status, message}` for every address. Sending a new link replaces the old one. Shares the send limits of `/users/login-code` (`429` with `retry_after`).

### `POST /users/reset-password/check`

Public. Body `{ "token": "…" }`. Returns `{email, expires_at}` for a usable link, so the page can show which account it resets. An unknown, used or expired link returns `400` with `detail: {code: "link_expired", message}`. Does not use up the link.

### `POST /users/reset-password`

Public. Body `{ "token": "…", "new_password": "…" }`. The password must have 8+ characters, an uppercase letter, a number and a symbol (`422` with `code: weak_password` otherwise). Returns `UserLoginResponse` signed in to the user's default organisation, or `access_token: null` with a message when the account has no organisation left. A bad link returns `400` with `code: link_expired`.

A reset clears the sign-in lockout for the address and signs out every older session: tokens issued before the change get `401 Your password was changed. Sign in again.`

## Members

`apps/api/app/routers/members.py`, prefix `/api/v1/members`. Members are the join between a user and an organisation, carrying a role. See [Multi-tenancy and roles](../developer/reference/multi-tenancy).

### `POST /members/invitations`

Bearer, `admin` or `super_admin`. `201`. Invites an email into the caller's **active** organisation with a role. Only the Super admin can invite Admins.

```json
{ "email": "colleague@example.com", "role": "member", "send_email": true }
```

Returns the invitation with a one-time `invite_url` (shown once, valid for 7 days, for that email only) and `email_sent`. `409` if the person is already a member; `429` once the organisation reaches `SANDBOX_INVITES_PER_ORG_PER_DAY`.

### `POST /members/join`

Public. Body `{ "email": "…", "password": "…", "invite_token": "…", "name": "…" }`. Creates the account (the password must have 8+ characters, an uppercase letter, a number and a symbol) or checks an existing account's password, adds the membership and returns a JWT. Wrong passwords count toward the sign-in lockout (`429`).

### `GET /members/{org_id}`

Bearer, must hold a membership in that organisation. Returns `{status, members: [{email, role, created_at}]}`. A non-member gets `403`.

### `POST /members/assign-admin`

Bearer, `super_admin` only. Body `{ "email": "…" }`. Promotes an existing `member` to `admin` in the active organisation.

### `POST /members/remove`

Bearer, `super_admin` only. Body `{ "email": "…" }`. Removes the membership. The `Users` document survives — a user with memberships elsewhere keeps them.

## Organisations

`apps/api/app/routers/organisations.py`, prefix `/api/v1/organisations`. One route.

### `DELETE /organisations/{org_id}`

Bearer, `super_admin`, and `org_id` must equal the token's active organisation. Deletes the organisation and its memberships.

<Warning>
There is no create-organisation endpoint — only `POST /users/signup` makes one. Deleting an organisation is not reversible and does not clean up the agents, call logs, campaigns, or MinIO objects that referenced it.
</Warning>

## Related

* [Endpoints cheatsheet](endpoints-cheatsheet) — every route on one page
* [Authentication](authentication) — tokens, headers, and roles
* [Errors](errors) — status codes and error shapes
