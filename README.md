MdWeb
======

Code for the Mandoku Webserver

GitHub sign-in
--------------

Set `GITHUB_OAUTH_CLIENT_ID` and `GITHUB_OAUTH_CLIENT_SECRET` in the
environment (or `.env` when starting through `manage.py`). In the GitHub
OAuth app settings, set the Authorization callback URL to:

    https://<your-app-domain>/login/github/authorized

For local development, use `http://localhost:5000/login/github/authorized`
and open the app using that same host and port. The callback must match the
public scheme, host, port, and path used by the app. If running behind a
proxy, ensure its forwarded headers and `MDWEB_PROXY_HOPS` configuration
reflect the proxy chain so Flask generates the correct public URL.
`MDWEB_PROXY_PROTO_HOPS` separately controls the trusted
`X-Forwarded-Proto` count (default: `1`, for Caddy's single scheme value).

Sign-in starts at `/login`. GitHub returns to `/login/github/authorized`,
then the app redirects to `/login` to populate the signed-in user session.
Flask-Dance's `redirect_to` setting controls that final app destination;
it is separate from the callback URL configured at GitHub.
