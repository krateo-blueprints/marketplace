"""python3 hack/test_build_index.py: rules of the catalogue that must not break. No network."""
import copy
import importlib.util
import pathlib
import unittest

spec = importlib.util.spec_from_file_location("build_index", pathlib.Path(__file__).with_name("build-index.py"))
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
spec = importlib.util.spec_from_file_location("check_size", pathlib.Path(__file__).with_name("check_size.py"))
size = importlib.util.module_from_spec(spec)
spec.loader.exec_module(size)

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
        marked = {**RECORD, "marks": {"kind": "operator", "display-name": "Demo operator", "settings-chart": "demo-config"}}
        self.assertEqual(entry({}, marked)["krateo.io/kind"], "operator")
        self.assertEqual(entry({}, marked)["krateo.io/display-name"], "Demo operator")
        self.assertEqual(entry({}, marked)["krateo.io/settings-chart"], "demo-config")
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
