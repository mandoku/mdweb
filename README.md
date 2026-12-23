MdWeb
======

Code for the Mandoku Webserver

## Catalog collections

Set `MDWEB_CATALOG_DIR` to the KR-Catalog checkout (default
`/home/Shared/krp/KR-Catalog`). The catalog reads edition numbers from
`KR/`, `daoist/`, and `general/` and links works present in SQLite metadata.
Changes to those catalog files take effect without rebuilding the search index.

## Request limits

Each client IP gets 20 requests per minute across `/api` and the versioned
API routes combined. `/mcp` has a separate 20-request rolling minute per IP.
Other web routes retain the configured `MDWEB_RATELIMIT`.

## Kanripo MCP

The server provides Streamable HTTP access to a read-only snapshot of the
upstream Kanripo master texts. The public deployment target is
`https://kanripo.org/mcp`.
Use `browse_catalog` to discover section and subsection IDs and the exact
catalog dynasty labels. An example tool call is
`search_passages(query="無上菩提", subsection="KR6q", dynasty="宋")`.
Scopes combine by intersection. Pass the returned reference to `get_passage`
for transcription context and use `count_matches` for counts of matching lines.
Search uses the index's character normalization, including punctuation removal.
Short queries are supported with a three-second query deadline.

With BKK frontmatter, work lookup accepts Chinese, English, and pinyin titles.
Pinyin tone marks are optional. Catalog entries and citations include translated
titles, catalog year bounds, and individual DZT years when available. The CSV
Chinese title takes precedence, and the earlier title remains searchable.
Use inclusive `from_year` and `to_year` in `browse_catalog`, `search_passages`,
or `count_matches`. Either bound can be omitted. Negative years represent BCE.
A work qualifies if its catalog range overlaps the request or an individual
DZT year falls inside it. Year filters require an enriched snapshot.

Search hits include ordered `snippet_segments`, and each passage line includes
ordered `segments`. Each segment has `text` and a `kind` of `base_text` or
`commentary`. ASCII and full-width parentheses mark commentary, including
nested parentheses and spans that continue across lines within a juan. Passage
segments preserve the source parentheses. Search and counts cover both kinds of
text, and the original `snippet` and line `text` fields are still available.

### Build and run

With the existing MdWeb environment and a local mirror of the public Kanripo
repositories, build a versioned snapshot. The builder reads the locally fetched
`origin/master` refs for upstream Kanripo repositories. Refresh the mirror
before a release and review the builder's skipped-work log for coverage gaps.

```sh
python -m kanripo_mcp.build_snapshot \
  --mirror /home/Shared/krpdev/gh \
  --metadata /home/Shared/krpdev/system \
  --frontmatter /home/chris/Dropbox/projects/bkk/catalog/frontmatter.csv \
  --output data/mcp/2026-12-02
```

The optional `--frontmatter` file is read during the build. Pass repeated
`--work KR1a0001` arguments for a small test snapshot. A completed
snapshot contains both the index and the source files. New builds index
commentary labels for search snippets. Older snapshots derive them from the
source files on request. Keep the snapshot immutable after
publication. Each service start resolves the version directory once. Cursors
and passage references apply to that version.

For a local smoke test, install `requirements/mcp.txt` in a separate virtual
environment and run from the checkout root.

```sh
KANRIPO_MCP_SNAPSHOT="$PWD/data/mcp/2026-12-02" \
KANRIPO_MCP_HOST=127.0.0.1:5010 \
KANRIPO_MCP_ORIGIN=http://127.0.0.1:5010 \
python -m uvicorn kanripo_mcp.server:from_environment --factory --port 5010
```

Connect an MCP client or MCP Inspector to `http://127.0.0.1:5010/mcp`, list the
tools, and verify a scoped search and passage retrieval. Check representative
short and common queries and confirm timeouts under concurrent load before
exposing the service.

### Deploy

The [systemd unit](deploy/kanripo-mcp.service) runs from
`/home/Shared/baseline/mdweb` and reads the snapshot at
`data/mcp/2026-12-02`. From the checkout, install the MCP dependencies in the
virtual environment used by the unit.

```sh
cd /home/Shared/baseline/mdweb
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements/mcp.txt
```

Give the unprivileged `kanripo-mcp` system user read access to the checkout and
snapshot and permission to traverse their parent directories. Install and start
the unit. The server listens on
`127.0.0.1:5010` and accepts the public Host `kanripo.org` and the Origin
`https://kanripo.org`. Server-to-server requests may omit Origin. Remove any
previous environment overrides for the `www` host.

Enable Apache's `proxy`, `proxy_http`, and `headers` modules. Add
[the Apache routing snippet](deploy/kanripo-mcp.apache.conf) inside the existing
`kanripo.org` HTTPS virtual host, before any catch-all proxy rule. If the apex
host redirects to `www`, exempt `/mcp` from that redirect so MCP clients can
POST directly to the endpoint. On Debian and Ubuntu, check and reload Apache
with `sudo apache2ctl configtest && sudo systemctl reload apache2`.

If Cloudflare fronts the site, make sure `kanripo.org/mcp` allows non-browser
clients through any interactive challenge rules. Configure Apache to trust
client-IP headers only from Cloudflare's proxy addresses if you need the MCP
rate limit to distinguish visitors behind Cloudflare.

Test from outside the host with an MCP client, or send an initialize request.

```sh
curl --fail-with-body https://kanripo.org/mcp \
  -H 'Accept: application/json, text/event-stream' \
  -H 'Content-Type: application/json' \
  --data '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"smoke-test","version":"1"}}}'
```

Expect a JSON-RPC response naming the Kanripo server. To switch or roll back a
snapshot, set `KANRIPO_MCP_SNAPSHOT` to the desired version directory in a
systemd drop-in, reload the unit configuration, and restart the service. To remove
the endpoint from public traffic, remove its Apache routing snippet and
reload Apache. Follow the service journal for per-tool latency and timeouts
and the Apache access log for 429s.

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

