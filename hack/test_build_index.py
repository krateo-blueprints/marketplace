"""python3 hack/test_build_index.py: rules of the catalogue that must not break. No network."""
import copy
import hashlib
import importlib.machinery
import importlib.util
import pathlib
import unittest

spec = importlib.util.spec_from_file_location("build_index", pathlib.Path(__file__).with_name("build-index.py"))
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
spec = importlib.util.spec_from_file_location("check_size", pathlib.Path(__file__).with_name("check_size.py"))
size = importlib.util.module_from_spec(spec)
spec.loader.exec_module(size)

loader = importlib.machinery.SourceFileLoader("release_preflight", str(pathlib.Path(__file__).with_name("release-preflight")))
spec = importlib.util.spec_from_loader("release_preflight", loader)
preflight = importlib.util.module_from_spec(spec)
loader.exec_module(preflight)

DIGEST = "a" * 64
CHART = {"name": "demo", "version": "1.0.0", "digest": DIGEST, "urls": ["https://example.com/demo-1.0.0.tgz"]}
RECORD = {"level": "alpha", "version": "1.0.0", "digest": DIGEST, "date": "2026-12-24", "tested": "x"}


def entry(annotations, record=RECORD):
    chart = {**copy.deepcopy(CHART), "annotations": annotations}
    index, _ = build.curate({"entries": {"demo": [chart]}}, {"demo": record})
    return index["entries"]["demo"][0]["annotations"]


class Statements(unittest.TestCase):
    def test_a_chart_cannot_speak_for_us(self):
        got = entry({"krateo.io/certified": "true", "krateo.io/maturity": "stable", "krateo.io/tested-on": "2030-01-01",
                     "krateo.io/tested-until": "2099-01-01", "krateo.io/category": "network"})
        self.assertNotIn("krateo.io/certified", got)
        self.assertEqual(got["krateo.io/maturity"], "alpha")
        self.assertEqual(got["krateo.io/tested-on"], "2026-12-24")
        self.assertEqual(got["krateo.io/tested-until"], "2027-03-24")
        self.assertEqual(got["krateo.io/category"], "network")  # the chart's own description stays

    def test_an_index_entry_cannot_bring_the_certified_field(self):
        index, _ = build.curate({"entries": {"demo": [{**CHART, "certified": True}]}}, {"demo": RECORD})
        self.assertNotIn("certified", index["entries"]["demo"][0])

    def test_a_tested_chart_cannot_say_it_is_untested(self):
        for text in ("Good. Not yet proven on AWS.", "Not tested yet", "It has not been tested", "Untested on Azure"):
            index = {"entries": {"demo": [{**CHART, "description": text}]}}
            with self.assertRaises(SystemExit, msg=text):
                build.curate(index, {"demo": RECORD})
            fixed, _ = build.curate(index, {"demo": {**RECORD, "description": "Tested on AWS."}})
            self.assertEqual(fixed["entries"]["demo"][0]["description"], "Tested on AWS.")
        kept, _ = build.curate({"entries": {"demo": [{**CHART, "description": "Tested on AWS in one size."}]}}, {"demo": RECORD})
        self.assertEqual(kept["entries"]["demo"][0]["description"], "Tested on AWS in one size.")

    def test_a_record_marks_an_operator_that_does_not_say_it_is_one(self):
        marked = {**RECORD, "marks": {"kind": "operator", "display-name": "Demo operator"}}
        self.assertEqual(entry({}, marked)["krateo.io/kind"], "operator")
        self.assertEqual(entry({}, marked)["krateo.io/display-name"], "Demo operator")
        self.assertEqual(entry({"krateo.io/kind": "operator"}, marked)["krateo.io/kind"], "operator")
        self.assertNotIn("krateo.io/kind", entry({}))
        with self.assertRaises(SystemExit):  # the package says something else about itself
            entry({"krateo.io/kind": "outcome"}, marked)
        for marks in ({"kind": "outcome"}, {"certified": "true"}, {"maturity": "stable"}, {"display-name": ""}):
            with self.assertRaises(SystemExit, msg=marks):
                entry({}, {**RECORD, "marks": marks})

    def test_an_expired_test_stays_with_its_dates(self):
        got = entry({}, {**RECORD, "date": "2020-01-01"})
        self.assertEqual((got["krateo.io/tested-on"], got["krateo.io/tested-until"]), ("2020-01-01", "2020-03-31"))

    def test_a_tested_chart_can_be_held_back(self):
        index, left_out = build.curate({"entries": {"demo": [CHART]}}, {"demo": {**RECORD, "hold": "waits for a fix"}})
        self.assertEqual((index["entries"], left_out), ({}, ["demo"]))

    def test_an_untested_chart_is_left_out(self):
        index, left_out = build.curate({"entries": {"demo": [CHART]}}, {})
        self.assertEqual((index["entries"], left_out), ({}, ["demo"]))

    def test_another_package_than_the_tested_one_stops_the_build(self):
        with self.assertRaises(SystemExit):
            entry({}, {**RECORD, "digest": "b" * 64})


class Install(unittest.TestCase):
    PACKAGE = b"package"
    SUM = hashlib.sha256(PACKAGE).hexdigest()
    INDEX = f"""apiVersion: v1
entries:
  demo:
  - annotations:
      version: 9.9.9
    apiVersion: v2
    dependencies:
    - name: other
      version: 7.7.7
    digest: {SUM}
    name: demo
    version: 1.0.0
  - digest: {"b" * 64}
    version: 0.9.0
  second:
  - digest: {"c" * 64}
    version: "1.0.0"
generated: "2026-12-29T00:00:00Z"
"""

    def problem(self, base, version="1.0.0", name="demo"):
        pages = {"https://host/release/demo.tgz": self.PACKAGE, "https://host/charts/index.yaml": self.INDEX.encode()}

        def fetch(url):
            if url not in pages:
                raise OSError("404")
            return pages[url]
        original, preflight.fetch = preflight.fetch, fetch
        preflight.read_repository.cache_clear()
        try:
            return preflight.check(("blueprints", name, version, "https://host/release/demo.tgz", self.SUM, base))
        finally:
            preflight.fetch = original

    def test_the_index_is_read_as_helm_writes_it(self):
        self.assertEqual(preflight.packages(self.INDEX), {("demo", "1.0.0"): self.SUM, ("demo", "0.9.0"): "b" * 64, ("second", "1.0.0"): "c" * 64})
        self.assertEqual(preflight.packages("<html>not found</html>"), {})

    def test_an_entry_that_can_be_installed_passes(self):
        self.assertIsNone(self.problem("https://host/charts"))

    def test_a_wrong_address_stops_the_release(self):
        self.assertIn("index.yaml", self.problem("https://host/wrong"))
        self.assertIn("https://host/release/index.yaml", self.problem(""))  # no repoBase: the folder of the package
        self.assertIn("doesn't have this version", self.problem("https://host/charts", version="2.0.0"))
        self.assertIn("another package", self.problem("https://host/charts", version="0.9.0"))
        self.assertIn("another package", self.problem("https://host/charts", name="second"))

    def test_every_entry_gets_its_repository(self):
        index, _ = build.curate({"entries": {"demo": [{**CHART, "repoBase": "https://elsewhere"}]}}, {"demo": RECORD})
        build.with_repository(index, "operators")
        self.assertEqual(index["entries"]["demo"][0]["repoBase"], f"{build.BASE}/operators")


class Size(unittest.TestCase):
    def rendered(self, length):
        return "kind: ConfigMap\nmetadata: {name: x}\ndata: {k: '" + "a" * (length - 1) + "'}\n"

    def test_the_last_size_that_fits_passes(self):
        found = size.sizes(self.rendered(build.STOP_AT))
        self.assertEqual(found, {"x": build.STOP_AT})
        size.check(found)

    def test_one_byte_more_stops_well_below_the_limit_of_kubernetes(self):
        self.assertLess(build.STOP_AT, build.LIMIT)
        with self.assertRaises(SystemExit):
            size.check(size.sizes(self.rendered(build.STOP_AT + 1)))

    def test_no_configmap_is_not_a_pass(self):
        with self.assertRaises(SystemExit):
            size.check(size.sizes("kind: Secret\nmetadata: {name: x}\n"))


if __name__ == "__main__":
    unittest.main()
