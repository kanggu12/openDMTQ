#!/usr/bin/env python3
"""The Helm chart's pods with a database server, started as Kubernetes starts them but on Docker, as no cluster runs on a
computer of ours (a cluster's nodes would be privileged containers). Each pod is made from what the chart renders: its
image, command and arguments, variables (the Secrets' values as the chart wrote them, the pod's namespace), user and
group, read-only root, dropped capabilities, volumes (the kind values' data folder, empty folders, the Secrets'
projected files with their mode and group, the router's configuration), init containers first, and as many of it as
its replicas; each Service's cluster name is an alias of the pods it selects, so the router's upstreams and the admin
pages' address resolve as in a cluster. Against the data tests' MariaDB 12.3 (tests/data/run.sh: an owner's least
rights). Checked: the migration Job's pod prepares the database; each pod's startup, readiness and liveness probes
answer 200 as the kubelet asks them; the router sends each path to its part (the game's requests to the game's pods,
each of them answering, the admin pages through the site's pods, the live view's paths, the game's files); a part asked
for another part's path answers 404.

    tests/chart/pods.py      NAME_PREFIX (default odq); TAG (default local): the images opendmtq-server:TAG and
                             opendmtq-tools:TAG, or SERVER_IMAGE and TOOLS_IMAGE; KEEP=1 leaves everything up

Not checked here, as only a cluster does them: the scheduler, rolling updates and disruption budgets, NetworkPolicies,
the Secrets' own lifecycle, a ServiceMonitor scraped by the Prometheus Operator, Grafana's sidecar. Needs Docker and
Helm; nothing of the game's own (tests/ui/make_content.php's stand-in game files)."""

import base64
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse

# This tree, its chart, and the names that keep this run apart from another one on the same machine.
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CHART = os.path.join(ROOT, "deploy", "helm", "opendmtq")
PREFIX = os.environ.get("NAME_PREFIX", "odq")
TAG = os.environ.get("TAG", "local")
# The images the pods run: this tree's by default, others' (an integration's) when named.
SERVER_IMAGE = os.environ.get("SERVER_IMAGE", f"opendmtq-server:{TAG}")
TOOLS_IMAGE = os.environ.get("TOOLS_IMAGE", f"opendmtq-tools:{TAG}")
# The release and namespace the names are rendered for (t-opendmtq-game-pods.game.svc.cluster.local).
RELEASE, NAMESPACE = "t", "game"
# The data tests' network, MariaDB, PHP image and test authority (tests/data/run.sh names them so).
NET = f"{PREFIX}-data-net"
DATABASE = f"{PREFIX}-data-mariadb123"
PHP_IMAGE = f"{PREFIX}-data-php:{TAG}"
TLS_DIR = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"{PREFIX}-data-tls")
# The parts a database server leaves out: the object store keeps only SQLite's replica.
LEFT_OUT = {"storage"}
# The label each pod's part goes by, which the Services select.
PART = "app.kubernetes.io/component"
failures = 0


def check(name, ok, detail=""):
    """One check's line: PASS, or FAIL with what was found."""
    global failures
    if not ok:
        failures += 1
    # The detail only for a failure, cut short: a body or a log can be long.
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or not detail else f": {str(detail)[:400]}"), flush=True)


def docker(*args, ok=True):
    """docker with these words, its output kept; a failure stops the run unless ok is False."""
    done = subprocess.run(["docker", *args], capture_output=True, text=True)
    if ok and done.returncode:
        raise RuntimeError(f"docker {' '.join(args[:4])}: {done.stderr.strip()[-600:]}")
    return done


def exists(kind, name):
    """True when Docker has this container, network or image already (what a run before this one left)."""
    return docker(kind, "inspect", name, ok=False).returncode == 0


def chart_test():
    """tests/chart/run.py, for its way of reading Helm's output back as JSON."""
    spec = importlib.util.spec_from_file_location("chart_run", os.path.join(os.path.dirname(__file__), "run.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def image_words(key, image):
    """--set words for an image's repository and tag (the tag after the last colon that follows the last slash)."""
    name, _, tag = image.rpartition(":") if ":" in image.rsplit("/", 1)[-1] else (image, "", "latest")
    return ["--set", f"image.{key}.repository={name}", "--set", f"image.{key}.tag={tag}"]


def as_root(folder, script):
    """A shell script run as root on a folder of this computer (at /w), from the server's image: the files of the
    pods' users are changed there, and this run needs no root of its own (CI's runner has none)."""
    docker("run", "--rm", "-u", "0", "-v", f"{folder}:/w", "--entrypoint", "sh", SERVER_IMAGE, "-c", script)


class Cluster:
    """The rendered objects run on Docker: pods as containers on the data tests' network."""

    def __init__(self, objects, work, data):
        self.objects = objects
        # This run's folder (each pod's volumes under it) and the kind values' data folder.
        self.work = work
        self.data = data
        # Every container this run started, for its end.
        self.started = []

    def named(self, kind, name):
        """The object of this kind and name, or None."""
        return next((o for o in self.objects if o["kind"] == kind and o["metadata"]["name"] == name), None)

    def of_kind(self, kind):
        """Every object of this kind, in the chart's order."""
        return [o for o in self.objects if o["kind"] == kind]

    def secret(self, name, key):
        """A Secret's value as the chart rendered it (its data are base64), or None."""
        s = self.named("Secret", name) or {}
        if key in (s.get("data") or {}):
            return base64.b64decode(s["data"][key]).decode()
        return (s.get("stringData") or {}).get(key)

    def config(self, name, key):
        """A ConfigMap's value, or None."""
        return ((self.named("ConfigMap", name) or {}).get("data") or {}).get(key)

    def aliases(self, pod):
        """The cluster names of the Services that select this pod's part: each one's short and long forms, as a pod's
        resolver finds them."""
        part = pod["metadata"]["labels"].get(PART)
        names = []
        for s in self.of_kind("Service"):
            if (s["spec"].get("selector") or {}).get(PART) == part:
                n = s["metadata"]["name"]
                names += [n, f"{n}.{NAMESPACE}", f"{n}.{NAMESPACE}.svc", f"{n}.{NAMESPACE}.svc.cluster.local"]
        return names

    def write_files(self, folder, files, mode, group):
        """A volume's files (path: text) in a folder of its own, owned by root and the pod's group with the volume's
        mode, as the kubelet writes a Secret's or a ConfigMap's files (fsGroup, defaultMode)."""
        os.makedirs(folder, exist_ok=True)
        for path, text in files.items():
            full = os.path.join(folder, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
        # The owner and modes from inside a container: this run's user may not own root's files.
        as_root(folder, f"chown -R 0:{group} /w && find /w -type d -exec chmod 755 {{}} + "
                        f"&& find /w -type f -exec chmod {mode:o} {{}} +")

    def volumes(self, pod_name, spec):
        """Each of a pod's volumes by its name: ("tmpfs", None) for an empty folder, or ("bind", a folder of this
        computer)."""
        group = (spec.get("securityContext") or {}).get("fsGroup", 0)
        found = {}
        for v in spec.get("volumes", []):
            folder = os.path.join(self.work, "volumes", pod_name, v["name"])
            if "hostPath" in v:
                # The kind values' one host folder: the data folder of this run.
                found[v["name"]] = ("bind", self.data)
            elif "emptyDir" in v:
                # An empty folder for the pod's life.
                found[v["name"]] = ("tmpfs", None)
            elif "persistentVolumeClaim" in v:
                # A claim's volume: a folder of its own that the pod's user may write.
                os.makedirs(folder, mode=0o777, exist_ok=True)
                os.chmod(folder, 0o777)
                found[v["name"]] = ("bind", folder)
            elif "projected" in v or "secret" in v or "configMap" in v:
                # A projected volume's sources, or the one Secret or ConfigMap: each item's key at its path.
                sources = v["projected"]["sources"] if "projected" in v else [v]
                mode = (v.get("projected") or v.get("secret") or v.get("configMap")).get("defaultMode", 0o644)
                files = {}
                for src in sources:
                    if "secret" in src:
                        ref = src["secret"]
                        name = ref.get("name") or ref.get("secretName")
                        keys = list(((self.named("Secret", name) or {}).get("data") or {}))
                        for item in ref.get("items") or [{"key": k, "path": k} for k in keys]:
                            value = self.secret(name, item["key"])
                            if value is not None:
                                files[item["path"]] = value
                    elif "configMap" in src:
                        data = (self.named("ConfigMap", src["configMap"]["name"]) or {}).get("data") or {}
                        for item in src["configMap"].get("items") or [{"key": k, "path": k} for k in data]:
                            files[item["path"]] = data[item["key"]]
                self.write_files(folder, files, mode, group)
                found[v["name"]] = ("bind", folder)
        return found

    def env(self, container, pod_name):
        """A container's variables as the kubelet sets them: values, the pod's own fields, Secrets' and ConfigMaps'
        keys (a variable whose source has no such key is left out, as an optional one is)."""
        words = []
        for e in container.get("env", []):
            value = e.get("value")
            ref = e.get("valueFrom") or {}
            if "fieldRef" in ref:
                value = {"metadata.namespace": NAMESPACE, "metadata.name": pod_name}.get(ref["fieldRef"]["fieldPath"])
            elif "secretKeyRef" in ref:
                value = self.secret(ref["secretKeyRef"]["name"], ref["secretKeyRef"]["key"])
            elif "configMapKeyRef" in ref:
                value = self.config(ref["configMapKeyRef"]["name"], ref["configMapKeyRef"]["key"])
            if value is not None:
                words += ["-e", f"{e['name']}={value}"]
        return words

    def run_words(self, pod, container, name, volumes, detach, network):
        """docker run's words for one container of a pod: its security context, variables, mounts and command."""
        pod_sc = pod["spec"].get("securityContext") or {}
        sc = container.get("securityContext") or {}
        # The container's own user and group before the pod's.
        user, group = sc.get("runAsUser", pod_sc.get("runAsUser")), sc.get("runAsGroup", pod_sc.get("runAsGroup"))
        words = ["run", "--name", name] + (["-d"] if detach else ["--rm"]) + network
        if user is not None:
            words += ["-u", f"{user}:{group if group is not None else user}"]
        # fsGroup: every container of the pod is in the volumes' group too.
        if pod_sc.get("fsGroup") is not None:
            words += ["--group-add", str(pod_sc["fsGroup"])]
        if sc.get("readOnlyRootFilesystem"):
            words += ["--read-only"]
        if "ALL" in ((sc.get("capabilities") or {}).get("drop") or []):
            words += ["--cap-drop", "ALL"]
        if sc.get("allowPrivilegeEscalation") is False:
            words += ["--security-opt", "no-new-privileges"]
        words += self.env(container, name)
        for m in container.get("volumeMounts", []):
            kind, folder = volumes[m["name"]]
            if kind == "tmpfs":
                # An empty folder each container mounts: anyone may write it, as an emptyDir with fsGroup.
                words += ["--mount", f"type=tmpfs,destination={m['mountPath']},tmpfs-mode=1777"]
            else:
                # A folder of the volume, or a part of it (subPath), read-only when the mount says so.
                host = os.path.join(folder, m["subPath"]) if m.get("subPath") else folder
                os.makedirs(host, exist_ok=True)
                words += ["-v", f"{host}:{m['mountPath']}" + (":ro" if m.get("readOnly") else "")]
        # Kubernetes' command takes the image's entrypoint's place and its args the image's command's.
        command, args = container.get("command") or [], container.get("args") or []
        if command:
            words += ["--entrypoint", command[0], container["image"]] + command[1:] + args
        else:
            words += [container["image"]] + args
        return words

    def start(self, pod, name, detach=True):
        """One pod: its init containers to their end, then its containers (the first one on the network with the
        Services' names, the others in its network, as a pod's containers share one). The exit statuses of what ran to
        its end: the init containers', and the containers' when detach is False (a Job's pod)."""
        spec = pod["spec"]
        volumes = self.volumes(name, spec)
        statuses = []
        for c in spec.get("initContainers", []):
            done = docker(*self.run_words(pod, c, f"{name}-{c['name']}", volumes, False, ["--network", NET]), ok=False)
            statuses.append((c["name"], done.returncode, done.stderr[-300:]))
        first = None
        for c in spec["containers"]:
            if first is None:
                network = ["--network", NET] + sum((["--network-alias", a] for a in self.aliases(pod)), [])
                cname = name
            else:
                network = ["--network", f"container:{first}"]
                cname = f"{name}-{c['name']}"
            if detach:
                self.started.append(cname)
            # A pod that runs on fails here when its container cannot start; one that runs to its end says how it ended.
            done = docker(*self.run_words(pod, c, cname, volumes, detach, network), ok=detach)
            if not detach:
                statuses.append((c["name"], done.returncode, (done.stdout + done.stderr)[-600:]))
            first = first or cname
        return statuses

    def address(self, name):
        """A container's address on the network: the pod's IP, which the kubelet's probes go to."""
        return docker("inspect", "-f", f"{{{{(index .NetworkSettings.Networks \"{NET}\").IPAddress}}}}", name).stdout.strip()


# The kubelet's and a visitor's requests, from a container of the server's image on the same network: PHP's own HTTP
# client, redirects not followed, the status, the headers and the start of the body (bytes that are no UTF-8 replaced).
VISIT = r"""
$a = json_decode($argv[1], true);
$ctx = stream_context_create(["http" => ["method" => $a["method"], "ignore_errors" => true, "follow_location" => 0,
    "timeout" => 10, "header" => $a["headers"], "content" => $a["body"]]]);
$b = @file_get_contents($a["url"], false, $ctx);
$h = $http_response_header ?? [];
echo json_encode(["code" => $h ? (int) explode(" ", $h[0])[1] : 0, "headers" => $h, "body" => substr((string) $b, 0, 4000)],
    JSON_INVALID_UTF8_SUBSTITUTE);
"""


def main():
    run = chart_test()
    work = tempfile.mkdtemp(prefix=f"{PREFIX}-pods-")
    os.chmod(work, 0o755)
    cluster = None
    kubelet = f"{PREFIX}-pods-kubelet"
    # What a run before this one left (KEEP): kept at the end, as this run did not make it.
    before = {"db": exists("container", DATABASE), "twin": exists("container", f"{DATABASE}-tls"),
              "net": exists("network", NET), "php": exists("image", PHP_IMAGE), "tls": os.path.isdir(TLS_DIR)}
    try:
        # The data tests' MariaDB 12.3 and its network, left up for this run.
        up = subprocess.run([os.path.join(ROOT, "tests", "data", "run.sh"), "--up", "--backend", "mariadb123"],
                            capture_output=True, text=True, env=dict(os.environ, KEEP="1", NAME_PREFIX=PREFIX, TAG=TAG))
        url = next((line.split()[1] for line in up.stdout.splitlines() if line.startswith("mariadb123 ")), "")
        check("the data tests' MariaDB answers", bool(url), up.stderr[-300:])
        if not url:
            return 1
        # Its account, password, address and database, as an owner would give them to the chart.
        parsed = urllib.parse.urlsplit(url)
        password = urllib.parse.unquote(parsed.password or "")
        words = ["-f", os.path.join(ROOT, "deploy", "kind", "values.yaml"), "--set", "publicHost=192.168.1.10:8791",
                 "--set", "database.driver=mariadb", "--set", f"database.host={parsed.hostname}",
                 "--set", f"database.user={parsed.username}", "--set", f"database.name={parsed.path.lstrip('/')}",
                 "--set-string", f"database.password={password}",
                 # No app build here (nothing of the game's own), nor a rebuild of the song list at each start.
                 "--set", "builder.enabled=false", "--set", "songs.rebuildOnStart=false"]
        words += image_words("server", SERVER_IMAGE) + image_words("tools", TOOLS_IMAGE)
        text = subprocess.run(["helm", "template", RELEASE, CHART, "--namespace", NAMESPACE, *words], capture_output=True,
                              text=True, check=True).stdout
        objects = run.Reader(work).objects(text)
        # The kind values' data folder: the stand-in game files, as an owner's import leaves them, which the pods'
        # user may write beside.
        data = os.path.join(work, "data")
        os.makedirs(os.path.join(data, "content"))
        os.chmod(data, 0o777)
        os.chmod(os.path.join(data, "content"), 0o777)
        docker("run", "--rm", "-u", "33:33", "-v", f"{data}/content:/content", "-v", f"{ROOT}/tests/ui:/ui:ro",
               "--entrypoint", "php", SERVER_IMAGE, "/ui/make_content.php", "/content")
        cluster = Cluster(objects, work, data)
        # The kubelet's and the visitors' container.
        docker("run", "-d", "--name", kubelet, "--network", NET, "--entrypoint", "sleep", SERVER_IMAGE, "3600")

        def visit(address, method="GET", body="", headers=""):
            """A request from the kubelet's container: {"code", "headers", "body"} (code 0 when nothing answered)."""
            out = docker("exec", kubelet, "php", "-r", VISIT,
                         json.dumps({"url": address, "method": method, "body": body, "headers": headers}), ok=False).stdout
            try:
                return json.loads(out)
            except ValueError:
                return {"code": 0, "headers": [], "body": out[-300:]}

        def tables():
            """The number of tables in the chart's database, as its own account sees them (-1 when it cannot)."""
            out = docker("exec", DATABASE, "mariadb", "-h127.0.0.1", f"-u{parsed.username}", f"-p{password}", "-N", "-e",
                         "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE()",
                         parsed.path.lstrip("/"), ok=False).stdout.strip()
            return int(out) if out.isdigit() else -1

        # The migration Job (Helm's hook before the pods): its pod to its end, then the schema's tables there.
        empty = tables()
        job = cluster.named("Job", f"{RELEASE}-opendmtq-migrate")
        statuses = cluster.start(job["spec"]["template"], f"{PREFIX}-pods-migrate", detach=False)
        check("the migration Job's pod prepares the database", all(code == 0 for _, code, _ in statuses), statuses)
        check(f"the database holds the schema's tables after it ({empty} before)", tables() > 0, tables())

        # The Deployments, the router last (its upstreams' names resolve once their pods are up), as many pods of each
        # as its replicas.
        pods = {}
        deployments = [d for d in cluster.of_kind("Deployment") if d["spec"]["template"]["metadata"]["labels"].get(PART) not in LEFT_OUT]
        deployments.sort(key=lambda d: d["spec"]["template"]["metadata"]["labels"][PART] == "router")
        for d in deployments:
            part = d["spec"]["template"]["metadata"]["labels"][PART]
            for i in range(d["spec"].get("replicas", 1)):
                name = f"{PREFIX}-pods-{part}-{i}"
                statuses = cluster.start(d["spec"]["template"], name)
                bad = [s for s in statuses if s[1] != 0]
                check(f"{part} pod {i}: its init containers end well", not bad, bad)
                pods.setdefault(part, []).append((name, d["spec"]["template"]["spec"]["containers"][0]))

        def probe(name, container, kind):
            """A probe as the kubelet makes it: an HTTP GET of the pod's address and the probe's port (a port's name
            resolved by the container's ports). Its status: the kubelet takes 200 to 399, these checks 200 alone (each
            part's own probes answer 200 when it is so; a redirect is a page's, such as the sign-in's)."""
            p = container.get(kind)
            if not p:
                return None
            get = p["httpGet"]
            port = get["port"]
            if not isinstance(port, int):
                port = next(x["containerPort"] for x in container["ports"] if x["name"] == port)
            return visit(f"http://{cluster.address(name)}:{port}{get['path']}")["code"]

        for part, replicas in pods.items():
            for name, container in replicas:
                # The startup probe first (the kubelet asks nothing else before it passes), then readiness, for up to
                # two minutes; a container that ended is not waited for.
                for _ in range(120):
                    if docker("inspect", "-f", "{{.State.Running}}", name, ok=False).stdout.strip() != "true":
                        break
                    started = probe(name, container, "startupProbe")
                    if started in (None, 200):
                        if probe(name, container, "readinessProbe") == 200:
                            break
                    time.sleep(1)
                logs = docker("logs", "--tail", "15", name, ok=False)
                if container.get("startupProbe"):
                    started = probe(name, container, "startupProbe")
                    check(f"{name}: started by {container['startupProbe']['httpGet']['path']}", started == 200, started)
                ready = probe(name, container, "readinessProbe")
                check(f"{name}: ready by {container['readinessProbe']['httpGet']['path']}", ready == 200,
                      f"{ready}: {(logs.stdout + logs.stderr)[-400:]}")
                alive = probe(name, container, "livenessProbe")
                check(f"{name}: alive by {container['livenessProbe']['httpGet']['path']}", alive == 200, alive)

        # Through the router: its pods' port (its Service's port leads there).
        router = pods["router"][0][0]
        base = f"http://{cluster.address(router)}:8080"
        rpc = visit(base + "/DMQ/rpc", "POST", json.dumps([{"id": 0, "method": "service.getInfo", "params": ["1.3.4", "ANDROID"]}]),
                    "Content-Type: application/json")
        try:
            info = json.loads(rpc["body"])[0]["result"]
        except (ValueError, KeyError, IndexError, TypeError):
            info = {}
        check("the game's request through the router, answered by the game's pods",
              rpc["code"] == 200 and str(info.get("api_url", "")).endswith("/DMQ/rpc"), rpc)
        # Each of the game's pods answers: the router resolves the headless Service's name to every pod.
        for _ in range(24):
            visit(base + "/DMQ/rpc", "POST", "[]", "Content-Type: application/json")
        counts = [docker("logs", name, ok=False).stdout.count("/DMQ/rpc") for name, _ in pods["game"]]
        check(f"the game's requests reach each of its {len(counts)} pods", len(counts) > 1 and all(counts), counts)
        # The players' site: its first page, after the redirect it may answer with (to the visitor's language).
        site = visit(base + "/opendmtq/")
        where = next((h.split(":", 1)[1].strip() for h in site["headers"] if h.lower().startswith("location:")), "")
        if site["code"] in (301, 302, 303) and where.startswith("/opendmtq"):
            site = visit(base + where)
        check("the players' site through the router", site["code"] == 200, (site["code"], where))
        login = visit(base + "/opendmtq/admin/login")
        check("the admin pages through the router and the site's pods", login["code"] == 200 and "<form" in login["body"],
              login["code"])

        def owner_signs_in():
            """What the players' site answers the owner's ID and password (the Secret the chart made): 303 for signed in."""
            return visit(base + "/opendmtq/login.php", "POST",
                         urllib.parse.urlencode({"user": "admin", "next": "/opendmtq/",
                                                 "password": cluster.secret(f"{RELEASE}-opendmtq-admin", "ADMIN_PASSWORD")}),
                         "Content-Type: application/x-www-form-urlencoded")["code"]

        # SVC-091: the owner's ID and password at the site, which reads what the admin pages' pods wrote from the Secret. The
        # worker's pod, which has not got the Secret, starts after them. (Before, its start deleted what they wrote.)
        signed = owner_signs_in()
        check("the owner signs in to the players' site, the worker's pod started after the admin pages'", signed == 303, signed)
        image = visit(base + "/viewImg/eye/fixture1.png")
        check("a game's file through the router, from an asset pod",
              image["code"] == 200 and any(h.lower().startswith("content-type: image/png") for h in image["headers"]),
              (image["code"], image["headers"][:6]))
        live = visit(base + "/live/state")
        site_live = visit(f"http://{cluster.address(pods['site'][0][0])}:8080/live/state")
        check("the live view's path through the router, answered by the live view's pod (the site's own: 404)",
              live["code"] not in (0, 404, 502, 503) and site_live["code"] == 404, (live["code"], site_live["code"]))
        # A part asked for another part's path: 404 (the router never sends one).
        on_site = visit(f"http://{cluster.address(pods['site'][0][0])}:8080/DMQ/rpc", "POST", "[]", "Content-Type: application/json")
        check("the site's pod answers none of the game's paths", on_site["code"] == 404, on_site["code"])
        on_game = visit(f"http://{cluster.address(pods['game'][0][0])}:8080/opendmtq/")
        check("the game's pod answers none of the site's paths", on_game["code"] == 404, on_game["code"])
        # Prometheus' scrape of each part where the ServiceMonitor names it: a pod's own address, from a private address
        # of the cluster's network (the kubelet's container here). The server's parts at :8080/opendmtq/metrics (the
        # site's pods pass the admin pages on, which once made every scrape there a proxied visit: 403), the admin
        # pages' at :8000/opendmtq/admin/metrics, the worker's at :8001/metrics.
        for part, port, path in (("game", 8080, "/opendmtq/metrics"), ("site", 8080, "/opendmtq/metrics"),
                                 ("live", 8080, "/opendmtq/metrics"), ("assets", 8080, "/opendmtq/metrics"),
                                 ("admin", 8000, "/opendmtq/admin/metrics"), ("worker", 8001, "/metrics")):
            if part not in pods:
                continue
            got = visit(f"http://{cluster.address(pods[part][0][0])}:{port}{path}")
            check(f"Prometheus reads the {part}'s figures at its pod's {port}{path}",
                  got["code"] == 200 and "opendmtq_build_info" in got["body"], (got["code"], got["body"][:120]))

        # DB-181: the server's address changed (helm upgrade with another publicHost). The worker's pod is replaced first
        # (Recreate: the old one ends, then the new one takes its work over and renews its lease); a game pod of the new
        # address starts beside the old address's, and the database notes the new one. (Before: it took its own new worker
        # for another server's, refused to start, and so did every one after it.)
        if "worker" in pods:
            moved = subprocess.run(["helm", "template", RELEASE, CHART, "--namespace", NAMESPACE,
                                    *[w.replace("192.168.1.10:8791", "192.168.1.11:8791") for w in words]],
                                   capture_output=True, text=True, check=True).stdout
            again = os.path.join(work, "later")
            os.makedirs(again)
            later = Cluster(run.Reader(again).objects(moved), again, data)
            # One list of what to remove at the end.
            later.started = cluster.started
            template = {d["spec"]["template"]["metadata"]["labels"][PART]: d["spec"]["template"] for d in later.of_kind("Deployment")}
            docker("stop", "-t", "30", pods["worker"][0][0])
            later.start(template["worker"], f"{PREFIX}-pods-worker-later")

            def asked(statement):
                return docker("exec", DATABASE, "mariadb", "-h127.0.0.1", f"-u{parsed.username}", f"-p{password}", "-N", "-e",
                              statement, parsed.path.lstrip("/"), ok=False).stdout.strip()
            for _ in range(60):
                holder = asked("SELECT note FROM Lease WHERE name = 'worker' AND until > UNIX_TIMESTAMP()")
                if holder == "192.168.1.11:8791":
                    break
                time.sleep(1)
            check("after the server's address changed, the new worker's pod holds the work for it", holder == "192.168.1.11:8791", holder)
            signed = owner_signs_in()
            check("and the owner still signs in to the players' site after the new worker's start", signed == 303, signed)
            name = f"{PREFIX}-pods-game-later"
            container = template["game"]["spec"]["containers"][0]
            later.start(template["game"], name)
            for _ in range(60):
                if docker("inspect", "-f", "{{.State.Running}}", name, ok=False).stdout.strip() != "true":
                    break
                if probe(name, container, "readinessProbe") == 200:
                    break
                time.sleep(1)
            logs = docker("logs", "--tail", "5", name, ok=False)
            check("a game pod of the new address starts beside the old address's", probe(name, container, "readinessProbe") == 200,
                  (logs.stdout + logs.stderr)[-400:])
            noted = asked("SELECT value FROM ServerState WHERE name = 'address'")
            check("and the database notes the new address", "192.168.1.11:8791" in noted, noted)
    finally:
        if not os.environ.get("KEEP"):
            # Each container with the unnamed volumes its image made (-v): none is left behind.
            for name in (cluster.started if cluster else []) + [kubelet]:
                docker("rm", "-f", "-v", name, ok=False)
            # What the data tests' run made for this one (and nothing a run before it left): its servers with their
            # data's unnamed volumes, its network, its PHP image, its authority's folder (whose files belong to the
            # servers' users).
            for key, c in (("db", DATABASE), ("twin", f"{DATABASE}-tls")):
                if not before[key]:
                    docker("rm", "-f", "-v", c, ok=False)
            if not before["net"]:
                docker("network", "rm", NET, ok=False)
            if not before["php"]:
                docker("image", "rm", PHP_IMAGE, ok=False)
            if not before["tls"] and os.path.isdir(TLS_DIR):
                as_root(TLS_DIR, "rm -rf /w/* /w/.[!.]*")
                shutil.rmtree(TLS_DIR, ignore_errors=True)
            # What the pods wrote belongs to their users: removed from inside the image.
            as_root(work, "rm -rf /w/* /w/.[!.]*")
            shutil.rmtree(work, ignore_errors=True)
    print(f"{'PASS' if failures == 0 else 'FAIL'} the chart's pods on Docker: {failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
