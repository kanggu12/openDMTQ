# Monitoring

For the server's owner: the server's figures for Prometheus or any program that reads its text format, the addresses
that say whether each part works, the logs, and a Grafana dashboard. Nothing of it needs setting up: the figures are on,
for this PC and the local network, from the first start.

## The figures

`/opendmtq/metrics` on the server's one port, `http://192.168.1.10:8791/opendmtq/metrics` for a server at that address,
in Prometheus' text format (OpenMetrics' when the request's `Accept` asks for `application/openmetrics-text`). On one PC
(Windows, a host install, Docker Compose) one answer holds the whole server: the counts of every one of Apache's
processes, and the admin pages' and the worker's figures with them. On Kubernetes each pod answers its own:

| Part | Where |
| :--- | :--- |
| The server: the api pod with SQLite; the game's, the site's, the live view's and the assets' pods with a database server | `:8080/opendmtq/metrics` on each pod |
| The admin pages (and the worker inside them with SQLite) | `:8000/opendmtq/admin/metrics` on each pod |
| The worker's pod (with a database server) | `:8001/metrics` |

Who may read them is `METRICS_FROM`:

| `METRICS_FROM` | Who |
| :--- | :--- |
| `local` | The server PC alone |
| `lan`, the default | The server PC and the local network's private addresses (10/8, 172.16/12, 192.168/16, link-local, IPv6's unique local), where a cluster's Prometheus scrapes its pods from too |
| `token` | Nobody without an API token |

An API token that reads figures counts from anywhere, whatever `METRICS_FROM` says, sent as
`Authorization: Bearer <token>`: one made with the scope **Figures only** under the admin pages' **Accounts** page (or a
read or a write token); a wrong or revoked token is refused, even from an address that would do without one. A request a
proxy passed on to the server (with an `X-Forwarded-For` or a `Forwarded` header) counts as neither this PC nor the
local network. `METRICS=off` turns the figures off, and the address answers 404.

Both are set by the Monitoring tile's **Set the figures** on the admin pages' Server page, with `./opendmtq settings set
METRICS_FROM token` (`./opendmtq settings unset METRICS_FROM` for the default), or by the API's `PUT /settings/{name}`
([api.md](api.md)). A value the environment or the Helm chart fixes (`metrics.enabled`, `metrics.from`) is shown with
where it comes from, and the pages leave it. `./opendmtq metrics` prints the figures as Prometheus reads them, with a
scrape for this server:

```yaml
scrape_configs:
  - job_name: opendmtq
    metrics_path: /opendmtq/metrics
    static_configs:
      - targets: ["192.168.1.10:8791"]
```

With a token, the scrape names its file:

```yaml
    authorization:
      credentials_file: /etc/prometheus/opendmtq-token
```

On Kubernetes `metrics.serviceMonitor.enabled=true` makes a ServiceMonitor for the Prometheus Operator, or
`metrics.podAnnotations=true` the `prometheus.io/scrape`, `port` and `path` annotations on each pod
([Kubernetes](kubernetes.md#figures-and-logs)).

Every figure, from `server/schema/metrics.json`, the one list the PHP and the Python parts both read. No label holds a
player's name, id or address, an account's name, a device id or a token: each label's values come from a fixed list, or
are a version.

| Figure | Type | Labels | What |
| :--- | :--- | :--- | :--- |
| `opendmtq_build_info` | gauge | `version`, `part`, `database` (sqlite, mysql, mariadb, postgres, none), `php`, `python` | Which release this part is and what it runs on (always 1). |
| `opendmtq_uptime_seconds` | gauge | `part` | Seconds since the part started. |
| `opendmtq_http_requests_total` | counter | `part`, `route`, `method`, `code` | Requests answered, by route, method and status. |
| `opendmtq_http_request_duration_seconds` | histogram | `part`, `route` | How long requests took, from the request's arrival to its last byte. |
| `opendmtq_http_response_bytes_total` | counter | `part`, `route` | Bytes of the answers' bodies. |
| `opendmtq_game_calls_total` | counter | `kind` (login, user, start, save, ranking, shop, songs, achievements, other), `outcome` (ok, handled, retry, refused_signature, refused_ban, refused_sign_in, error) | The game's calls in its batches, by kind and outcome. |
| `opendmtq_game_call_duration_seconds` | histogram | `kind` (login, user, start, save, ranking, shop, songs, achievements, other) | How long each of the game's calls took. |
| `opendmtq_signins_total` | counter | `door` (platform, game, site, launcher, admin, api), `outcome` (ok, wrong, throttled, off, banned, not_allowed, down, refused) | Sign-ins at each door, by outcome. |
| `opendmtq_saves_total` | counter | `outcome` (stored, record, paid, unpaid, refused, failed) | Plays saved, by outcome. |
| `opendmtq_purchases_total` | counter | `currency` (max, q, free), `outcome` (bought, unlimited, refused, failed) | The shop's purchases, by currency and outcome. |
| `opendmtq_refusals_total` | counter | `why` (too_large, signature, ban, throttle, cross_site, csrf, use_https, not_local) | Requests refused before any work, by why. |
| `opendmtq_errors_total` | counter | `part`, `kind` (php, exception, database, cache) | Errors written to the log, by part and kind. |
| `opendmtq_players_signed_in` | gauge | | Players whose game signed in during the last hour. |
| `opendmtq_players_in_song` | gauge | | Players in a song now. |
| `opendmtq_broadcasts_on_air` | gauge | | Broadcasts with an upload in the last 15 seconds. |
| `opendmtq_players` | gauge | | Players with an account, the server's own check account aside. |
| `opendmtq_db_queries_total` | counter | `part`, `kind` (read, write) | Database statements run, by part and kind. |
| `opendmtq_db_query_duration_seconds` | histogram | `part`, `kind` (read, write) | How long database statements took. |
| `opendmtq_db_transactions_total` | counter | `part`, `guard` (member, player, site_user, game_settings, live_settings, webhooks, restore, migrate, none, other), `outcome` (committed, rolled_back, retried) | Write transactions, by part, guard and outcome. |
| `opendmtq_db_retries_total` | counter | `part`, `why` (deadlock, lock_wait, serialization, busy, gone) | Transactions the data layer ran again, by part and why. |
| `opendmtq_db_errors_total` | counter | `part`, `kind` (connect, timeout, constraint, other) | Database statements and connections that failed, by part and kind. |
| `opendmtq_db_connect_duration_seconds` | histogram | `part` | How long opening a database connection took. |
| `opendmtq_db_up` | gauge | | 1 when the last look at the database got an answer, else 0. |
| `opendmtq_db_size_bytes` | gauge | | The database's size in bytes. |
| `opendmtq_db_schema_version` | gauge | | The schema's version the database is at. |
| `opendmtq_cache_requests_total` | counter | `part`, `op` (get, set, incr, lease, delete), `outcome` (hit, miss, ok, error) | The cache's use, by part, operation and outcome. |
| `opendmtq_cache_up` | gauge | | 1 when the cache answered the last look, else 0 (absent without a cache). |
| `opendmtq_cache_memory_bytes` | gauge | | The memory the cache's store uses, as its INFO says. |
| `opendmtq_cache_keys` | gauge | | Keys under this server's prefix in the cache. |
| `opendmtq_webhook_messages` | gauge | `state` (waiting, sending, failed) | The webhooks' queue, by state. |
| `opendmtq_webhook_sends_total` | counter | `kind` (discord, slack), `outcome` (sent, failed, dropped) | Webhook messages sent, by kind and outcome. |
| `opendmtq_builds_total` | counter | `outcome` (built, current, failed) | App builds, by outcome. |
| `opendmtq_build_duration_seconds` | histogram | | How long app builds took. |
| `opendmtq_build_last_success_timestamp_seconds` | gauge | | When the newest good app build ended (Unix time). |
| `opendmtq_backup_last_timestamp_seconds` | gauge | `kind` (auto, hand) | When the newest backup was made (Unix time), by kind. |
| `opendmtq_backup_last_size_bytes` | gauge | `kind` (auto, hand) | The newest backup's size in bytes, by kind. |
| `opendmtq_backups_total` | counter | `outcome` (made, failed) | Backups, by outcome. |
| `opendmtq_data_size_bytes` | gauge | `part` (database, recordings, songs, apps, backups, logs, game) | The server's data in bytes, by part (as the Server page counts it). |
| `opendmtq_data_free_bytes` | gauge | `volume` (state, backups, custom, apk) | Free space in bytes, by volume. |
| `opendmtq_live_uploads_total` | counter | `outcome` (stored, refused, too_large) | Broadcasts' segments uploaded, by outcome. |
| `opendmtq_live_upload_bytes_total` | counter | | Bytes of the broadcasts' segments stored. |
| `opendmtq_jobs_running` | gauge | `kind` (import, build, backup, restore, move, repair, delete) | The admin pages' jobs running, by kind. |
| `opendmtq_lease_held` | gauge | `name` (worker, build) | 1 in the part that holds the lease, by name. |

- `part`: game, site, live, assets, admin, worker, builder (one PC's server, every part in one Apache, counts as game,
  site, live or assets by each request's route).
- `route`: rpc, platform_login, platform, songs_file, patterns_file, patch_file, viewimg_file, static_file, inspection,
  score, site_page, site_json, client, apk, windows, updates, thumbs, ca, live_state, live_upload, live_end,
  live_media, admin_page, api, sso, health, ready, metrics, other.
- `method`: GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS, other; `code`: the answer's status.
- The histograms' bounds, in seconds: requests and the game's calls 0.005 to 10 (11 bounds); the database's statements
  and connections 0.001 to 5 (12); builds 10 to 1,800 (9).

Each of Apache's processes writes what its requests counted into a file of its own in the run folder (a RAM disk in the
containers), and a read of the figures adds them up: the counts are exact across processes and through a graceful
restart, and start again from 0 when the part's container or the server starts again, which Prometheus' `rate()` takes
as a counter's reset.

## Health and readiness

| Address | Answers |
| :--- | :--- |
| `/opendmtq/health` | 200 `{"ok": true, "role": ...}` while the part answers; asks nothing else, the database included (for a liveness probe) |
| `/opendmtq/ready` | 200 `{"ready": true, "role", "database", "schema", "cache"}` when the database answers within 2 seconds, is at this release's tables and takes writes, and the part has what it needs (the game and the assets the client data, the live view its folder); else 503 `{"ready": false, "why": ...}`, `why` one of `database`, `schema_behind`, `schema_ahead`, `read_only`, `game_data`, `live_folder` |
| `/opendmtq/admin/health`, `/opendmtq/admin/ready` | The same for the admin pages; their `why` also `being_prepared` |
| `:8001/health`, `:8001/ready` | The worker on Kubernetes; its readiness says whether it holds the worker's lease and when its last round ended |

Every server part answers both, by its role (`all` on one PC). The cache's state is said beside the answer
(`"cache": "ok"`, `"down"` with its reason in `cache_why`, or `"none"`) and never makes a part unready: the server works
without its cache. `/opendmtq/health.php` answers as before, for the admin pages, `./opendmtq doctor` and the image's
own health check. No sign-in on any of them, and nothing more than ready or why not.

## The logs

`LOG_FORMAT` (`text`, the lines as they always were, or `json`: one JSON object a line on standard output, for a log
collector) and `LOG_LEVEL` (`info`, `debug` or `warning`) are set as `METRICS` is: in the Logs group of **Set the
figures**, with `./opendmtq settings set LOG_FORMAT json`, in `.env`, or by the Helm chart's `logs.format` and
`logs.level`. Every part follows them from its start: the game, the site, the live view and the asset servers (Apache's
lines and PHP's), the admin pages and the worker. A change on the pages holds in the server's parts within ten seconds,
Apache restarting gracefully (the requests under way finish), and in the admin pages and the worker within a minute. An
asset server of its own (Kubernetes) has no database: it follows its environment alone, else `text` and `info`. The
lines a server part's start writes before Apache (the database prepared, the address it serves) are JSON when the
environment says `json`.

| `LOG_LEVEL` | What the logs keep |
| :--- | :--- |
| `info` | What the server always said: Apache's warnings, PHP's every line, and every request but the live view's (its uploads and polls) and, as JSON, the health checks |
| `debug` | Everything: Apache's informative lines too, and every request |
| `warning` | Only the problems: the warnings and errors, and the requests answered 500 and above |

As JSON each line has `time` (UTC, to the millisecond), `level`, `part`, `logger` and `message`. A request's (`logger`
`access`) also has `address`, `method`, `path`, `query`, `status`, `bytes`, `referrer`, `agent` and `milliseconds`, with
its `part` and `route` as the figures name them; Apache's own lines (`apache`, `apache.<module>`) the visitor's
`address` where Apache names one; PHP's (`php`) a stack trace's lines in their `message`; the admin pages' and the
worker's (`part` `admin`, `worker`) an `error` for an exception. With Docker Compose each container's lines are
`./opendmtq logs` and `docker compose logs`. A host install and the Windows bundle keep their files in
`data/state/logs`: `access.log` and `server.log` in their lines as always, which the Logs page reads, and with `json`
the same as JSON lines beside them, `access.jsonl` (the requests) and `server.jsonl` (Apache's and PHP's own lines),
each kept to as few files as the others; `LOG_LEVEL` sets what Apache and PHP say and which requests the JSON lines
have. The running server reads both every ten seconds, from `.env` or the admin pages, and restarts Apache gracefully
when they change; the admin pages' own lines in `programs.log` follow them too.

## The Grafana dashboard

`deploy/grafana/opendmtq.json` (in Korean, `opendmtq.ko.json`) reads the figures from a Prometheus data source chosen on
the dashboard, by job and part, the same on one PC and on a cluster: who plays now and whether the server answers, then
requests, the game, the database, the cache, webhooks, builds and backups, the disk and the parts. Import it on
Grafana's **Dashboards** page; on Kubernetes `metrics.grafanaDashboard.enabled=true` puts it in a ConfigMap labelled for
Grafana's sidecar (`metrics.grafanaDashboard.language: ko` for the Korean one). `deploy/grafana/make.py` makes both
files from one description and checks that every figure has its panel.
