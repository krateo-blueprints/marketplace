"""python3 hack/check_size.py: renders the chart as it would be published and counts what its ConfigMap holds.

Kubernetes refuses a ConfigMap with more than 1 MiB of data, and a customer would only notice when the catalogue is installed. This counts the
rendered object, so it also catches a list that was changed by hand. It needs helm and PyYAML. It fails above the limit of build-index.py.
"""
import importlib.util
import pathlib
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = pathlib.Path(__file__).resolve().parent
CHART = HERE.parent / "krateo-marketplace-catalog"

spec = importlib.util.spec_from_file_location("build_index", HERE / "build-index.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


def sizes(rendered):
    """The bytes of data in each ConfigMap, counted as Kubernetes does: the keys and the values."""
    return {d["metadata"]["name"]: sum(len(k.encode()) + len(v.encode()) for k, v in (d.get("data") or {}).items())
            for d in yaml.safe_load_all(rendered) if d and d.get("kind") == "ConfigMap"}


def check(found):
    if not found:
        raise SystemExit("the chart renders no ConfigMap, so nothing was checked")
    for name, size in found.items():
        print(f"{name}: {size} of {build.LIMIT} bytes, {100 * size / build.LIMIT:.1f}%; {build.LIMIT - size} left; this check stops at {build.STOP_AT}")
    if max(found.values()) > build.STOP_AT:
        raise SystemExit("too large to publish: split the catalogue or drop fields that the portal doesn't read")


def render():
    with tempfile.TemporaryDirectory() as tmp:
        chart = pathlib.Path(tmp) / CHART.name
        shutil.copytree(CHART, chart)
        meta = chart / "Chart.yaml"
        meta.write_text(meta.read_text(encoding="utf-8").replace("CHART_VERSION", "0.0.0"), encoding="utf-8")
        return subprocess.run(["helm", "template", "size", str(chart)], check=True, stdout=subprocess.PIPE).stdout.decode()


if __name__ == "__main__":
    sys.exit(check(sizes(render())))
