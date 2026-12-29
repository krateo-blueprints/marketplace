# krateo-blueprints/marketplace

The Krateo marketplace **catalog** — the curated blueprint + operator index, packaged as an OCI Helm
chart that **renders a ConfigMap** the portal reads in-cluster, with **no external GitHub-Pages fetch**
at portal runtime.

## What this is (and is not)
- **Is:** `krateo-marketplace-catalog/` — a tiny, image-less Helm chart installed as a normal Krateo
  composition. Its one template (`templates/configmap.yaml`) materializes the two curated indexes
  (`files/{blueprints,operators}-index.json`, Helm v1 repo indexes stored as compact JSON) into a
  ConfigMap (`blueprints-catalog-index`) in the platform namespace. The engine installs it like any
  component — no hook Job, no kubectl/helm image, no extra RBAC.
- **Is not:** the blueprint *content*. The charts themselves live in `krateo-blueprints/*` and are
  published to `oci://ghcr.io/krateo-blueprints/charts` + the `krateo-blueprints.github.io/charts` Helm
  repo. This repo only indexes them.

## Why JSON, why in-cluster
The installer pins this chart as a portal-feature component; the engine installs it and the ConfigMap
appears. The portal reads `.data["<name>-index.json"] | fromjson` over the k8s API. snowplow does **not**
YAML→JSON an in-cluster ConfigMap read (that conversion is external-`endpointRef` only) and jq has no
`fromyaml`, so the catalog is stored as **JSON**. Serving from a ConfigMap removes the runtime dependency
on an external Pages host and makes the marketplace work behind a mirror.

## Curation
`hack/build-index.py` regenerates the two JSON files from the live indexes. It keeps the **tested version of every tested chart** and
leaves out:
- every chart without a record in `hack/levels.json` (see "Levels")
- the platform's own charts, which share the index but aren't installed from the Marketplace (`PLATFORM_LEAVES`)
- charts that are given up (`RETIRED`)
- what the portal never reads (`DROP_FIELDS`, `DROP_ANNOTATIONS`, and every address after the first), because the whole copy has to
  fit into one ConfigMap of at most 1 MiB. The script writes nothing when the result gets too close to that.
  `hack/check_size.py` counts the rendered ConfigMap again on every pull request and before every release.

Every entry gets `repoBase`, the chart repository it is installed from: the portal's Install button registers a chart by repository, name and
version. Without it the portal takes the folder of the package, and a GitHub release has no `index.yaml` there.
`hack/release-preflight` follows both addresses of every entry before every release.

All `krateo.io/*` annotations stay: the portal walks them by name. The first address stays **as it is**; for mirrors, the installer's
`registries[]` rewrites it.

## Levels
A chart is in the catalogue only if a test run is recorded for it in `hack/levels.json`: `level`, `version`, `digest`,
`date` and what was `tested`. The level belongs to that exact package: a newer version has none until it's tested.
- **alpha:** the automatic checks passed, and the published package was installed through Krateo and removed again in a test cluster. Nothing
  may be left except what the chart's README names as kept on purpose, such as the resource definitions of an operator
- **beta:** also created, used and deleted once on the real cloud; without a cloud: its result was really used in the test cluster
- **stable:** the real run is repeated for every new version, started by someone other than the author

The portal shows an entry of the operators list only if it carries `krateo.io/kind: operator`. For a package released without that mark, the
record can add it, with a readable name and what it manages (`marks`). It never replaces what the package says itself.

A record counts for 90 days. After that the chart stays in the catalogue and the portal shows its test as expired, without a level. If a
repeated test fails, take the record out. The script writes the level into `krateo.io/maturity`,
whatever label the chart itself carries, and adds `krateo.io/tested-on` and
`krateo.io/tested-until`. It stops if the package in the index has another digest. Add a record only together with a
passed run.

## Regenerate
```
python3 hack/build-index.py        # needs PyYAML; fetches the live indexes and rewrites the two JSON files
```
Do this right before every release. The portal adds newer *blueprints* from the live index by itself, but takes *operators* from
this copy only, so an operator published later is missing until the next release.

## Release
Before anything is published, `hack/release-preflight` downloads every package of the catalogue without a login and compares it with its
digest. One that's missing or differs stops the release. Run it by hand to check the current list (about a minute).

Tag a semver (`X.Y.Z`); `.github/workflows/release-tag.yaml` stamps the `CHART_VERSION` placeholder and
publishes `oci://ghcr.io/krateo-blueprints/charts/krateo-marketplace-catalog:X.Y.Z`. The installer pins
that version and pulls it via the same `registries[]` credential it already uses for krateo-blueprints.
