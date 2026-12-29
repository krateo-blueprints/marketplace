#!/usr/bin/env python3
"""Regenerate the bundled catalog indexes.

Fetches the two live Helm-repo indexes (blueprints + operators), CURATES out the platform-component
leftovers that are not installable blueprints, and writes them as compact JSON into
`krateo-marketplace-catalog/files/{blueprints,operators}-index.json`.

WHY JSON (not the raw YAML): the installer bootstrap wave copies these files verbatim into a
ConfigMap, and the portal reads `.data["<name>-index.json"] | fromjson` over the k8s API — snowplow
does NOT YAML->JSON an in-cluster ConfigMap read (that path is external-endpointRef only), and jq has
no fromyaml. So the catalog must be stored as JSON.

WHY as-is urls: entries keep their own `urls[]` (mostly the krateo-blueprints Helm repo); per-chart
OCI pullability is not uniform, so we do NOT rewrite urls[] to oci://. Air-gap mirrorability is handled
downstream by the installer's registries[] source->mirror base-rewrite, not by assuming pullable OCI.

Run from the repo root:  python3 hack/build-index.py
"""
import datetime
import json
import os
import re
import urllib.request

import yaml  # PyYAML

BASE = os.environ.get("CATALOG_BASE", "https://krateo-blueprints.github.io/charts")
OUT = os.path.join(os.path.dirname(__file__), "..", "krateo-marketplace-catalog", "files")

# Platform components that live in the same Helm repo but are NOT installable blueprints — they are
# the platform's own charts (engine, portal, agents, operators). They must not appear as marketplace
# tiles. Keep this list in sync if platform charts are (de)published to the blueprints repo.
PLATFORM_LEAVES = {
    "clickhouse-mcp-server", "clickhouse-operator", "fetch-mcp-server", "hyperdx-provider", "installer",
    "kagent", "krateo-ansible-to-operator-agent", "krateo-authn", "krateo-authn-crd", "krateo-autopilot",
    "krateo-code-analysis-agent", "krateo-core-provider", "krateo-core-provider-crd", "krateo-frontend",
    "krateo-frontend-crd", "krateo-oasgen-provider", "krateo-oasgen-provider-crd", "krateo-snowplow",
    "krateo-snowplow-crd", "krateo-tf-provider-to-operator-agent", "krateo-tf-to-helm-agent",
    "mongodb-operator", "portal",
}


# Charts that are given up, waiting for their removal from the index. A platform without internet access shows only this
# copy, so they have to be gone from here before their downloads are deleted.
RETIRED = {
    "aws-elasticsearchservice-elasticsearchdomain", "clickhouse-operator", "elasticsearchservice-chart",
    "krateo-aws-ack-elasticsearchservice", "krateo-aws-ack-elasticsearchservice-crds",
    "otel-collector-daemonset", "otel-collector-deployment", "rancher-installer",
}

# What the portal never reads. The whole copy has to fit into one ConfigMap, so nothing unread is kept.
DROP_FIELDS = {"icon"}
DROP_ANNOTATIONS = "org.opencontainers.image."

# Kubernetes refuses a ConfigMap whose data is larger than 1 MiB. Stop earlier, so that a few more charts still fit.
LIMIT = 1024 * 1024
WARN_AT = LIMIT * 70 // 100
STOP_AT = LIMIT * 85 // 100  # the other fields of the ConfigMap count too

# The passed test runs. Only a chart with a record here gets into the catalogue, and its level comes from here, not from the label in the
# chart. A record is valid for 90 days from its run. After that the chart stays, and the portal shows its test as expired; a chart whose repeated
# test fails has to be taken out of levels.json.
LEVELS = os.path.join(os.path.dirname(__file__), "levels.json")
VALID_DAYS = 90


def load_levels(today=None):
    """{channel: {chart: record}}. Names expired records. Stops on a record that is incomplete or dated in the future."""
    today = today or datetime.datetime.now(datetime.timezone.utc).date()
    with open(LEVELS, encoding="utf-8") as f:
        levels = json.load(f)
    if set(levels) != {"blueprints", "operators"}:
        raise SystemExit("levels.json needs exactly the two lists blueprints and operators")
    out = {}
    for channel, records in levels.items():
        out[channel] = {}
        for name, r in records.items():
            if r.get("level") not in ("alpha", "beta", "stable") or not semver({"version": r.get("version")}) or not r.get("tested") \
                    or not re.fullmatch(r"[0-9a-f]{64}", r.get("digest") or ""):
                raise SystemExit(f"levels.json, {name}: needs level (alpha, beta or stable), version, digest and tested")
            age = (today - datetime.date.fromisoformat(r["date"])).days
            if age < 0:
                raise SystemExit(f"levels.json, {name}: the date is in the future")
            if age > VALID_DAYS:
                print(f"  EXPIRED: {name}, tested {age} days ago; it stays, shown as expired")
            out[channel][name] = r
    return out


def semver(entry):
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:\+.*)?", str(entry.get("version")))
    return tuple(int(x) for x in m.groups()) if m else None


def shorten(entry):
    out = {k: v for k, v in entry.items() if k not in DROP_FIELDS}
    if out.get("annotations"):
        out["annotations"] = {k: v for k, v in out["annotations"].items() if not k.startswith(DROP_ANNOTATIONS)}
    out["urls"] = (out.get("urls") or [])[:1]  # the portal reads the first address only
    return out


UNPROVEN = re.compile(r"\b(not|never|un)[ -]?(yet )?(been )?(yet )?(proven|tested)\b", re.I)
# The portal shows an entry of the operators list only with krateo.io/kind: operator, and only then says "already installed" instead of offering
# a second one. A package released before these marks existed gets them from its record. They never replace what the package says itself.
MARKS = {"kind": {"operator", "definitions"}, "display-name": None, "manages": None, "provides-component": None, "definitions-chart": None}
OUR_STATEMENTS = {"krateo.io/certified", "krateo.io/maturity", "krateo.io/tested-on", "krateo.io/tested-until"}


def curate(idx, levels):
    """The tested version of every tested chart, with the level its test earned. Returns the index and how many were left out."""
    left_out, entries = [], {}
    unknown = sorted(set(levels) - set(idx.get("entries") or {}))
    if unknown:
        raise SystemExit(f"levels.json names charts the index doesn't have: {', '.join(unknown)}")
    for name, versions in (idx.get("entries") or {}).items():
        released = [v for v in versions if semver(v)]
        if name in PLATFORM_LEAVES or name in RETIRED or not released:
            left_out.append(name)
            continue
        if name not in levels:
            left_out.append(name)
            continue
        record = levels[name]
        if record.get("hold"):  # tested, and still not offered; the reason is in the record
            print(f"  HELD BACK: {name} {record['version']}: {record['hold']}")
            left_out.append(name)
            continue
        tested = next((v for v in released if v["version"] == record["version"]), None)
        if tested is None:
            raise SystemExit(f"{name}: the index doesn't have the tested version {record['version']}")
        if tested.get("digest") != record["digest"]:
            raise SystemExit(f"{name} {record['version']}: the package in the index isn't the tested one (digest)")
        newest = max(released, key=semver)["version"]
        if newest != record["version"]:
            print(f"  NOT TESTED YET: {name} {newest}; the catalogue keeps {record['version']}")
        entry = shorten(tested)
        # What we say about a chart never comes from the chart: an author could write "certified" or a test date into their own package.
        # A package tested after it was released can still say "not yet proven" about itself. The record then carries the corrected text.
        entry["description"] = record.get("description") or entry.get("description") or ""
        if UNPROVEN.search(entry["description"]):
            raise SystemExit(f"{name} {record['version']} is tested, but its description says it isn't: put a corrected description into its record")
        entry.pop("certified", None)  # the portal's "Krateo certified" badge; nothing in this list has earned it yet
        entry["annotations"] = {k: v for k, v in (entry.get("annotations") or {}).items() if k not in OUR_STATEMENTS}
        entry["annotations"] = {**entry["annotations"], "krateo.io/maturity": record["level"], "krateo.io/tested-on": record["date"],
                                "krateo.io/tested-until": (datetime.date.fromisoformat(record["date"]) + datetime.timedelta(VALID_DAYS)).isoformat()}
        for mark, value in (record.get("marks") or {}).items():
            if mark not in MARKS or not isinstance(value, str) or not value or (MARKS[mark] and value not in MARKS[mark]):
                raise SystemExit(f"levels.json, {name}: the mark {mark}: {value!r} isn't allowed")
            if entry["annotations"].setdefault(f"krateo.io/{mark}", value) != value:
                raise SystemExit(f"{name} {record['version']}: its package says {mark} itself, and something else; take the mark out of its record")
        entries[name] = [entry]
    return {**idx, "entries": entries}, sorted(left_out)


def with_repository(index, channel):
    """The address the portal installs from. Without repoBase it takes the folder of the package, and a GitHub release has no index.yaml there."""
    for versions in index["entries"].values():
        for v in versions:
            v["repoBase"] = f"{BASE}/{channel}"
    return index


def main():
    total, files, levels = 0, {}, load_levels()
    for sub in ("blueprints", "operators"):
        with urllib.request.urlopen(f"{BASE}/{sub}/index.yaml", timeout=60) as r:
            idx = yaml.load(r.read(), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
        out, left_out = curate(idx, levels[sub])
        with_repository(out, sub)
        files[sub] = json.dumps(out, separators=(",", ":"), sort_keys=True, default=str, ensure_ascii=False)
        size = len(files[sub].encode())
        total += size
        print(f"  {sub}: {len(idx['entries'])} -> {len(out['entries'])} charts, {size} bytes; {len(left_out)} left out")
    unmarked = [n for n, v in json.loads(files["operators"])["entries"].items() if "krateo.io/kind" not in v[0]["annotations"]]
    print(f"  NOT SHOWN by the portal, because they have no krateo.io/kind: {', '.join(unmarked) or 'none'}")
    print(f"  together: {total} bytes, {100 * total // LIMIT}% of what one ConfigMap holds")
    if not json.loads(files["blueprints"])["entries"]:
        raise SystemExit("no tested blueprint: refusing to write an empty catalogue")
    if total > WARN_AT:
        print(f"  WARNING: more than {WARN_AT} bytes; the build stops at {STOP_AT}")
    if total > STOP_AT:
        raise SystemExit(f"more than {STOP_AT} bytes: drop another field or split the catalogue. Nothing was written")
    os.makedirs(OUT, exist_ok=True)
    for sub, text in files.items():
        with open(os.path.join(OUT, f"{sub}-index.json"), "w", encoding="utf-8") as f:
            f.write(text)


if __name__ == "__main__":
    main()
