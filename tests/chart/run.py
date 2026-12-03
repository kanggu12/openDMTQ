#!/usr/bin/env python3
"""The Helm chart (deploy/helm/opendmtq) rendered with each kind of values an owner gives it, and what it renders checked:
on SQLite what it rendered before (one api pod, Recreate, Litestream), with a database server the parts as Deployments of
their own (the game's and the site's replicas with rolling updates, one live view and one worker, the migration Job before
an install or upgrade, Litestream not there), the database's and the cache's settings and Secrets as files, the router's
paths per part, the NetworkPolicies, the ServiceMonitor, the scrape annotations and the Grafana dashboard; and values it
refuses, in words. Every object of every case against Kubernetes' schemas (kubeconform, when it is there), helm lint on
each, and the dashboard's copies as deploy/grafana/make.py makes them.

    python3 tests/chart/run.py [--kubeconform PATH]

Needs Helm 3 (the version CI pins) and Python 3's standard library: what Helm renders is read back as JSON by Helm itself
(a chart made for the reading, below), so that no YAML library is needed. Prints PASS or FAIL per check and exits 1 on any
FAIL."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

# The repository and the chart.
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CHART = os.path.join(ROOT, "deploy", "helm", "opendmtq")
# Every case starts from the kind cluster's values (a host path for the data, the local images) and a made-up address.
BASE = ["-f", os.path.join(ROOT, "deploy", "kind", "values.yaml"), "--set", "publicHost=192.168.1.10:8791"]
# Kubernetes' version the objects are checked against, as CI's step has it, and where the Prometheus Operator's schema is.
KUBERNETES = "1.30.0"
CRDS = "https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"

failures = 0


def check(name, ok, detail=""):
    """One check's line: PASS, or FAIL with what was found."""
    global failures
    if ok:
        print(f"PASS {name}")
    else:
        failures += 1
        print(f"FAIL {name}" + (f": {detail}" if detail else ""))


# ------------------------------------------------------------------------------------------------- rendering

class Reader:
    """Reads what Helm renders back as JSON, one object a line: a chart of one template that splits the rendered text at
    its documents' separators and writes each document as JSON (Helm's fromYaml and toJson)."""

    def __init__(self, work):
        self.chart = os.path.join(work, "reader")
        os.makedirs(os.path.join(self.chart, "templates"))
        with open(os.path.join(self.chart, "Chart.yaml"), "w", encoding="utf-8") as f:
            f.write("apiVersion: v2\nname: reader\nversion: 0.0.0\n")
        with open(os.path.join(self.chart, "templates", "objects.yaml"), "w", encoding="utf-8") as f:
            f.write('{{- range $doc := splitList "\\n---\\n" (printf "\\n%s" (.Files.Get "rendered.yaml")) }}'
                    '{{- $o := fromYaml $doc }}{{- if $o }}{{ $o | toJson }}\n{{ end }}{{- end }}\n')

    def objects(self, text):
        """The rendered text's objects, as dicts, in their order."""
        with open(os.path.join(self.chart, "rendered.yaml"), "w", encoding="utf-8") as f:
            f.write(text)
        out = subprocess.run(["helm", "template", "r", self.chart], capture_output=True, text=True, check=True).stdout
        found = []
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("{"):
                found.append(json.loads(line))
        return found


def render(*sets):
    """helm template of the chart with the base values and these --set (or -f) words: (exit status, text, errors)."""
    words = list(BASE)
    for s in sets:
        words += (["-f", s[2:]] if s.startswith("f:") else ["--set", s])
    done = subprocess.run(["helm", "template", "t", CHART, "--namespace", "game", *words], capture_output=True, text=True)
    return done.returncode, done.stdout, done.stderr


def named(objects, kind, name):
    """The object of this kind and name, or None."""
    return next((o for o in objects if o.get("kind") == kind and o["metadata"]["name"] == name), None)


def container(obj, name):
    """A container of a Deployment's or Job's pod by its name (init containers too), or None."""
    spec = obj["spec"]["template"]["spec"]
    return next((c for c in spec.get("containers", []) + spec.get("initContainers", []) if c["name"] == name), None)


def env(c):
    """A container's variables with a value, by name."""
    return {e["name"]: e.get("value") for e in c.get("env", [])}


def mounts(c):
    """A container's mounts, by path."""
    return {m["mountPath"]: m for m in c.get("volumeMounts", [])}


def volumes(obj):
    """A pod's volumes, by name."""
    return {v["name"]: v for v in obj["spec"]["template"]["spec"].get("volumes", [])}


# ----------------------------------------------------------------------------------------------------- the cases

def sqlite_case(reader):
    """DEP-334: nothing set about the database: the one api pod, and none of the parts a database server gives."""
    code, text, err = render()
    check("SQLite: the chart renders", code == 0, err)
    objects = reader.objects(text)
    api = named(objects, "Deployment", "t-opendmtq-api")
    check("SQLite: one api pod, replaced, never two", api and api["spec"]["replicas"] == 1
          and api["spec"]["strategy"]["type"] == "Recreate")
    names = {o["metadata"]["name"] for o in objects if o["kind"] == "Deployment"}
    check("SQLite: no pods of the parts' own", not names & {"t-opendmtq-game", "t-opendmtq-site", "t-opendmtq-live",
                                                              "t-opendmtq-admin", "t-opendmtq-worker"}, sorted(names))
    check("SQLite: no migration Job", named(objects, "Job", "t-opendmtq-migrate") is None)
    check("SQLite: Litestream replicates the file", named(objects, "ConfigMap", "t-opendmtq-litestream") is not None
          and container(api, "litestream") is not None)
    server = container(api, "server")
    check("SQLite: the server names no database server", "DATABASE_URL" not in env(server), env(server))
    check("SQLite: ready by the database's readiness, alive by health", server["readinessProbe"]["httpGet"]["path"]
          == "/opendmtq/ready" and server["livenessProbe"]["httpGet"]["path"] == "/opendmtq/health")
    # The file that Litestream brought back, as it was before this release's server changes it: kept where the Backups page lists it.
    first = [c["name"] for c in api["spec"]["template"]["spec"]["initContainers"]]
    kept = container(api, "before-update") or {}
    check("SQLite: an older release's database kept as a backup before the server starts, once it is restored",
          first[-1:] == ["before-update"] and "restore" in first[:-1] and "server_data before-update" in " ".join(kept.get("command", []))
          and mounts(kept).get("/data", {}).get("name") == "state" and mounts(kept).get("/backups", {}).get("subPath") == "backups", first)
    admin = container(api, "admin")
    check("SQLite: the admin pages beside the server on 127.0.0.1", admin and "127.0.0.1:8000" in " ".join(admin["command"]))
    check("SQLite: a sign-in service's way back to the api pod, out of the router's log",
          re.search(r"location \^~ /opendmtq/sso/ \{\s+access_log off;\s+error_log /dev/stderr crit;\s+proxy_pass http://api;",
                    named(objects, "ConfigMap", "t-opendmtq-router")["data"]["nginx.conf"]))
    check("SQLite: the router's one upstream for the api", "upstream api" in named(objects, "ConfigMap", "t-opendmtq-router")
          ["data"]["nginx.conf"])
    return objects


def network_case(reader):
    """DEP-335 to DEP-338, SVC-070 to SVC-080: MariaDB of the owner's at a public address, its password in values."""
    # The app builder's Job and the songs' list at the start on, as an install that is not the kind cluster has them.
    code, text, err = render("database.driver=mariadb", "database.host=db.example.com", "database.password=made-up-pass",
                             "builder.enabled=true", "songs.rebuildOnStart=true")
    check("MariaDB: the chart renders", code == 0, err)
    objects = reader.objects(text)
    check("MariaDB: no api pod", named(objects, "Deployment", "t-opendmtq-api") is None)
    check("MariaDB: no Litestream", named(objects, "ConfigMap", "t-opendmtq-litestream") is None)
    game = named(objects, "Deployment", "t-opendmtq-game")
    site = named(objects, "Deployment", "t-opendmtq-site")
    live = named(objects, "Deployment", "t-opendmtq-live")
    admin = named(objects, "Deployment", "t-opendmtq-admin")
    worker = named(objects, "Deployment", "t-opendmtq-worker")
    check("MariaDB: game, site, live, admin and worker Deployments", all((game, site, live, admin, worker)))
    for part, obj, replicas in (("game", game, 2), ("site", site, 2), ("admin", admin, 1)):
        check(f"MariaDB: {part} has its replicas and a rolling update that never drops one",
              obj["spec"]["replicas"] == replicas and obj["spec"]["strategy"].get("rollingUpdate")
              == {"maxUnavailable": 0, "maxSurge": 1})
    for part, obj in (("live", live), ("worker", worker)):
        check(f"MariaDB: one {part} pod, replaced, never two", obj["spec"]["replicas"] == 1
              and obj["spec"]["strategy"]["type"] == "Recreate")
    roles = {part: env(container(obj, "server")).get("ROLE") for part, obj in (("game", game), ("site", site), ("live", live))}
    check("MariaDB: each server pod has its role", roles == {"game": "game", "site": "site", "live": "live"}, roles)
    url = env(container(game, "server")).get("DATABASE_URL")
    check("MariaDB: DATABASE_URL from the values, encrypted for a public address", url
          == "mariadb://opendmtq@db.example.com:3306/opendmtq?tls=on", url)
    pw = env(container(game, "server")).get("DATABASE_PASSWORD_FILE")
    check("MariaDB: the password a file of the Secret, never a variable", pw == "/run/secrets/opendmtq/database/DATABASE_PASSWORD"
          and "made-up-pass" not in json.dumps(game))
    secret = named(objects, "Secret", "t-opendmtq-database")
    job = named(objects, "Job", "t-opendmtq-migrate")
    check("MariaDB: the password's Secret before the migration Job, both before install and upgrade",
          secret and job and secret["metadata"]["annotations"]["helm.sh/hook"] == "pre-install,pre-upgrade"
          and job["metadata"]["annotations"]["helm.sh/hook"] == "pre-install,pre-upgrade"
          and int(secret["metadata"]["annotations"]["helm.sh/hook-weight"])
          < int(job["metadata"]["annotations"]["helm.sh/hook-weight"]))
    migrate = container(job, "migrate")
    check("MariaDB: the Job runs the server image's setup-db.php --migrate-only", migrate["command"]
          == ["php", "/opt/opendmtq/game/bin/setup-db.php", "--migrate-only"] and "opendmtq-server" in migrate["image"])
    check("MariaDB: the Job reads the same database", env(migrate).get("DATABASE_URL") == url)
    for part, obj in (("game", game), ("site", site), ("live", live)):
        c = container(obj, "server")
        check(f"MariaDB: {part} is ready by /opendmtq/ready and alive by /opendmtq/health",
              c["readinessProbe"]["httpGet"]["path"] == "/opendmtq/ready"
              and c["startupProbe"]["httpGet"]["path"] == "/opendmtq/ready"
              and c["livenessProbe"]["httpGet"]["path"] == "/opendmtq/health")
    a = container(admin, "admin")
    ae = env(a)
    check("MariaDB: the admin pages on every address, ready by their own readiness", "0.0.0.0:8000" in " ".join(a["command"])
          and a["readinessProbe"]["httpGet"]["path"] == "/opendmtq/admin/ready")
    check("MariaDB: the admin pages leave the worker's work and the migrations to their pods",
          ae.get("WORKER") == "apart" and ae.get("OPENDMTQ_MIGRATE") == "no")
    check("MariaDB: the admin pages take visitors' addresses from the site's pods",
          ae.get("SERVER_URL") == "http://t-opendmtq-site-pods.game.svc.cluster.local:8080", ae.get("SERVER_URL"))
    check("MariaDB: the site passes the admin pages to their Service", env(container(site, "server")).get("ADMIN_URL")
          == "http://t-opendmtq-admin.game.svc.cluster.local:8000")
    check("MariaDB: the site knows the owner's ID, and the owner's password is the admin pages' pods' alone",
          env(container(site, "server")).get("ADMIN_USER") == "admin" and "ADMIN_PASSWORD" in ae
          and all("ADMIN_PASSWORD" not in env(container(obj, name)) for obj, name in ((site, "server"), (game, "server"), (worker, "worker"))))
    w = container(worker, "worker")
    check("MariaDB: the worker runs on its own port with its probes", w["args"] == ["opendmtq_tools.worker", "--port", "8001"]
          and w["readinessProbe"]["httpGet"]["port"] == "worker")
    conf = named(objects, "ConfigMap", "t-opendmtq-router")["data"]["nginx.conf"]
    check("MariaDB: the router's upstreams are the parts", all(f"upstream {u}" in conf for u in ("game", "site", "live", "assets"))
          and "upstream api" not in conf)
    check("MariaDB: the game's paths to the game, the admin pages through the site, uploads to the live view",
          "proxy_pass http://game;" in conf and "location = /live/upload" in conf and "proxy_pass http://live;" in conf)
    check("MariaDB: a sign-in service's way back to the admin pages through the site, out of the router's log",
          re.search(r"location \^~ /opendmtq/sso/ \{\s+access_log off;\s+error_log /dev/stderr crit;\s+proxy_pass http://site;", conf))
    pdbs = {o["metadata"]["name"] for o in objects if o["kind"] == "PodDisruptionBudget"}
    check("MariaDB: the game and the site keep a pod through a node's drain", {"t-opendmtq-game", "t-opendmtq-site"} <= pdbs)
    builder = named(objects, "Job", "t-opendmtq-builder")
    check("MariaDB: the app builder agrees on one build at a time in the database", env(container(builder, "builder"))
          .get("DATABASE_URL") == url)
    songs = container(admin, "songs")
    check("MariaDB: the songs' list made by the admin pages' pods, under the database's lease", songs is not None
          and env(songs).get("DATABASE_URL") == url)
    return objects


def everything_case(reader, dashboard):
    """DEP-339 to DEP-343, SVC-081 to SVC-090: PostgreSQL in the cluster with TLS checked against the owner's authority, a
    client certificate and its key's password; a cache with TLS; the figures for Prometheus Operator and Grafana; the
    NetworkPolicies; the recordings' claim."""
    code, text, err = render("database.driver=postgres", "database.host=pg.db.svc", "database.existingSecret=pg-account",
                             "database.tls.mode=verify", "database.tls.caSecret=pg-ca", "database.tls.clientSecret=pg-client",
                             "database.tls.keyPasswordSecret=pg-key", "database.options.lock_timeout=10",
                             "database.options.persistent=true", "database.user=odq@corp",
                             "cache.url=rediss://valkey.cache.svc:6380/0", "cache.existingSecret=valkey-account",
                             "cache.tls.caSecret=valkey-ca", "metrics.serviceMonitor.enabled=true",
                             "metrics.serviceMonitor.labels.release=prom", "metrics.grafanaDashboard.enabled=true",
                             "networkPolicy.enabled=true",
                             "networkPolicy.metricsFrom[0].namespaceSelector.matchLabels.name=monitoring",
                             "live.recordings.persistence.enabled=true", "metrics.from=lan", "logs.format=json")
    check("PostgreSQL: the chart renders", code == 0, err)
    objects = reader.objects(text)
    game = named(objects, "Deployment", "t-opendmtq-game")
    e = env(container(game, "server"))
    url = ("postgres://odq%40corp@pg.db.svc:5432/opendmtq?tls=verify&ca=/run/secrets/opendmtq/database/ca.crt"
           "&cert=/run/secrets/opendmtq/database/tls.crt&key=/run/secrets/opendmtq/database/tls.key"
           "&lock_timeout=10&persistent=yes")
    check("PostgreSQL: DATABASE_URL with TLS's files, the options and the account's name encoded", e.get("DATABASE_URL") == url,
          e.get("DATABASE_URL"))
    check("PostgreSQL: the key's password a file too", e.get("DATABASE_KEY_PASSWORD_FILE")
          == "/run/secrets/opendmtq/database/key-password")
    check("PostgreSQL: the cache's address with this release's prefix and its authority", e.get("CACHE_URL")
          == "rediss://valkey.cache.svc:6380/0?prefix=t:&ca=/run/secrets/opendmtq/cache/ca.crt", e.get("CACHE_URL"))
    check("PostgreSQL: the behaviour settings the values fix", e.get("METRICS_FROM") == "lan" and e.get("LOG_FORMAT") == "json"
          and "METRICS" not in e and "LOG_LEVEL" not in e)
    sources = volumes(game)["secrets"]["projected"]["sources"]
    names = [s["secret"]["name"] for s in sources]
    check("PostgreSQL: one projected volume of every Secret, readable by the pod's group alone",
          names == ["pg-account", "pg-ca", "pg-client", "pg-key", "valkey-account", "valkey-ca"]
          and volumes(game)["secrets"]["projected"]["defaultMode"] == 0o440, names)
    check("PostgreSQL: no Secret made for a password the owner's Secret holds",
          named(objects, "Secret", "t-opendmtq-database") is None and named(objects, "Secret", "t-opendmtq-cache") is None)
    check("PostgreSQL: no automatic encryption for a Service's address (verify as asked)", "tls=verify" in e["DATABASE_URL"])
    sm = named(objects, "ServiceMonitor", "t-opendmtq")
    check("Figures: a ServiceMonitor with its labels, every part's port and path",
          sm and sm["metadata"]["labels"].get("release") == "prom"
          and [(x["port"], x["path"]) for x in sm["spec"]["endpoints"]]
          == [("http", "/opendmtq/metrics"), ("admin", "/opendmtq/admin/metrics"), ("worker", "/metrics")])
    scraped = {o["metadata"]["name"] for o in objects if o["kind"] == "Service"
               and o["metadata"]["labels"].get("opendmtq/metrics") == "true"}
    check("Figures: one Service of each part, the router's none", scraped == {"t-opendmtq-game-pods", "t-opendmtq-site-pods",
                                                                              "t-opendmtq-live", "t-opendmtq-assets",
                                                                              "t-opendmtq-admin", "t-opendmtq-worker"}, scraped)
    board = named(objects, "ConfigMap", "t-opendmtq-dashboard")
    check("Figures: the Grafana dashboard's ConfigMap for the sidecar, the file as deploy/grafana has it",
          board and board["metadata"]["labels"].get("grafana_dashboard") == "1"
          and json.loads(board["data"]["opendmtq.json"]) == dashboard)
    # The Korean one when asked.
    code, text, err = render("metrics.grafanaDashboard.enabled=true", "metrics.grafanaDashboard.language=ko")
    board = named(reader.objects(text), "ConfigMap", "t-opendmtq-dashboard")
    with open(os.path.join(ROOT, "deploy", "grafana", "opendmtq.ko.json"), encoding="utf-8") as f:
        korean = json.load(f)
    check("Figures: the Korean dashboard when asked", code == 0 and json.loads(board["data"]["opendmtq.json"]) == korean, err)
    policies = {o["metadata"]["name"]: o for o in objects if o["kind"] == "NetworkPolicy"}
    check("Network: a policy for every part", set(policies) == {f"t-opendmtq-{p}" for p in
                                                                ("game", "live", "assets", "site", "admin", "worker")}, sorted(policies))
    admin_from = policies["t-opendmtq-admin"]["spec"]["ingress"][0]["from"]
    check("Network: the admin pages from the site's pods alone (and the figures' readers)",
          admin_from == [{"podSelector": {"matchLabels": {"app.kubernetes.io/name": "opendmtq", "app.kubernetes.io/instance": "t",
                                                            "app.kubernetes.io/component": "site"}}}]
          and policies["t-opendmtq-admin"]["spec"]["ingress"][1]["from"]
          == [{"namespaceSelector": {"matchLabels": {"name": "monitoring"}}}])
    site = named(objects, "Deployment", "t-opendmtq-site")
    rec = mounts(container(site, "server")).get("/data/live-rec")
    check("Recordings: the site reads the live view's claim, read-only", rec and rec.get("readOnly") is True
          and volumes(site)["recordings"]["persistentVolumeClaim"]["readOnly"] is True)
    for part, cname in (("live", "server"), ("admin", "admin"), ("worker", "worker")):
        obj = named(objects, "Deployment", f"t-opendmtq-{part}")
        m = mounts(container(obj, cname)).get("/data/live-rec")
        check(f"Recordings: the {part} pod writes the claim", m is not None and not m.get("readOnly"))
    return objects


def annotations_case(reader):
    """DEP-344: the scrape annotations instead of a ServiceMonitor, and the figures switched off by the chart."""
    code, text, err = render("database.driver=mysql", "database.host=10.0.0.9", "database.password=x",
                             "metrics.podAnnotations=true")
    objects = reader.objects(text)
    ann = {o["metadata"]["name"]: o["spec"]["template"]["metadata"].get("annotations", {}) for o in objects
           if o["kind"] == "Deployment" and o["metadata"]["name"] != "t-opendmtq-router"}
    check("Annotations: every part's pod says its port and path", ann.get("t-opendmtq-game", {}).get("prometheus.io/port") == "8080"
          and ann.get("t-opendmtq-admin", {}).get("prometheus.io/path") == "/opendmtq/admin/metrics"
          and ann.get("t-opendmtq-worker", {}).get("prometheus.io/port") == "8001", ann)
    e = env(container(named(objects, "Deployment", "t-opendmtq-game"), "server"))
    check("MySQL: a private address keeps the default encryption (when offered)", e.get("DATABASE_URL")
          == "mysql://opendmtq@10.0.0.9:3306/opendmtq", e.get("DATABASE_URL"))
    code, text, _ = render("metrics.enabled=false")
    e = env(container(named(reader.objects(text), "Deployment", "t-opendmtq-api"), "server"))
    check("SQLite: figures off by the chart", e.get("METRICS") == "off")


def refusals():
    """DEP-345: values the chart refuses, each with what it needs."""
    cases = [
        (["database.driver=oracle"], "must be sqlite, mysql, mariadb or postgres"),
        (["database.driver=mysql", "database.password=x"], "database.host is required"),
        (["database.driver=mysql", "database.host=db"], "database.password or database.existingSecret is required"),
        (["database.driver=mysql", "database.host=db", "database.password=x", "database.tls.mode=off",
          "database.tls.caSecret=ca"], "cannot be off"),
        (["database.driver=mysql", "database.host=db", "database.password=x", "database.options.charset=x"],
         "is no option of DATABASE_URL"),
        (["database.driver=mysql", "database.host=db x", "database.password=x"], "must be a host name"),
        (["cache.url=memcached://x"], "must be redis://"),
        (["metrics.from=everyone"], "must be local, lan, token or empty"),
        (["metrics.enabled=false", "metrics.serviceMonitor.enabled=true"], "metrics.enabled false switches off"),
        (["metrics.grafanaDashboard.enabled=true", "metrics.grafanaDashboard.language=fr"], "must be en or ko"),
    ]
    for sets, words in cases:
        code, _, err = render(*sets)
        check(f"Refused: {' '.join(sets)}", code != 0 and words in err, err.strip()[-200:])
    # An account that signs in by its client certificate alone needs no password.
    code, _, err = render("database.driver=postgres", "database.host=pg", "database.tls.clientSecret=client")
    check("Accepted: a client certificate without a password", code == 0, err)


def kubeconform(path, texts):
    """Every object of every case against Kubernetes' schemas, the ServiceMonitor against the Operator's."""
    if not path:
        print("SKIP kubeconform: not on the PATH (--kubeconform PATH)")
        return
    work = tempfile.mkdtemp()
    try:
        files = []
        for i, text in enumerate(texts):
            files.append(os.path.join(work, f"case-{i}.yaml"))
            with open(files[-1], "w", encoding="utf-8") as f:
                f.write(text)
        done = subprocess.run([path, "-strict", "-summary", "-kubernetes-version", KUBERNETES, "-schema-location", "default",
                               "-schema-location", CRDS, *files], capture_output=True, text=True)
        check("kubeconform: every case's objects", done.returncode == 0, (done.stdout + done.stderr).strip()[-600:])
        print("    " + (done.stdout.strip().splitlines() or [""])[-1])
    finally:
        shutil.rmtree(work, ignore_errors=True)


def lint():
    """helm lint with each kind of values."""
    for sets in ([], ["database.driver=mariadb", "database.host=db.example.com", "database.password=x"],
                 ["database.driver=postgres", "database.host=pg", "database.password=x", "cache.url=redis://c:6379/0",
                  "metrics.serviceMonitor.enabled=true", "metrics.grafanaDashboard.enabled=true", "networkPolicy.enabled=true"]):
        words = list(BASE)
        for s in sets:
            words += ["--set", s]
        done = subprocess.run(["helm", "lint", CHART, *words], capture_output=True, text=True)
        check(f"helm lint {' '.join(sets) or '(SQLite)'}", done.returncode == 0, done.stdout[-400:] + done.stderr[-400:])


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--kubeconform", default=shutil.which("kubeconform"))
    args = parser.parse_args()
    # The dashboard's copies as deploy/grafana/make.py makes them, every figure on it.
    made = subprocess.run([sys.executable, os.path.join(ROOT, "deploy", "grafana", "make.py"), "--check"],
                          capture_output=True, text=True)
    check("The Grafana dashboard: its copies as make.py makes them, every figure on it", made.returncode == 0, made.stdout)
    with open(os.path.join(ROOT, "deploy", "grafana", "opendmtq.json"), encoding="utf-8") as f:
        dashboard = json.load(f)
    work = tempfile.mkdtemp()
    try:
        reader = Reader(work)
        sqlite_case(reader)
        network_case(reader)
        everything_case(reader, dashboard)
        annotations_case(reader)
        refusals()
        lint()
        texts = [render(*sets)[1] for sets in (
            [],
            ["database.driver=mariadb", "database.host=db.example.com", "database.password=x"],
            ["database.driver=postgres", "database.host=pg.db.svc", "database.existingSecret=a", "database.tls.mode=verify",
             "database.tls.caSecret=b", "database.tls.clientSecret=c", "cache.url=rediss://v:6380/0", "cache.password=p",
             "metrics.serviceMonitor.enabled=true", "metrics.grafanaDashboard.enabled=true", "networkPolicy.enabled=true",
             "live.recordings.persistence.enabled=true", "router.tls.secretName=tls", "metrics.podAnnotations=true"],
        )]
        kubeconform(args.kubeconform, texts)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"{'PASS' if failures == 0 else 'FAIL'} the Helm chart: {failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
