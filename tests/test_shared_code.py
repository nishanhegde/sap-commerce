"""Each skill folder is self-contained, so shared code is copied per skill: keep the copies identical."""
import filecmp
import os
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills")
SKILLS = ["sap-commerce-logs", "sap-commerce-hac", "sap-commerce-dynatrace"]
SHARED = ["scripts/config.py", "scripts/chrome_session"]
# What each skill copies from SKILLS[0]; a skill without a browser needs only config.py.
SHARED_BY_SKILL = {"sap-commerce-hac": SHARED, "sap-commerce-dynatrace": ["scripts/config.py"]}


def files(rel):
    base = os.path.join(ROOT, SKILLS[0], rel)
    if os.path.isfile(base):
        return [rel]
    return sorted(os.path.join(rel, f) for f in os.listdir(base) if f.endswith(".py"))


class SharedCodeTest(unittest.TestCase):
    def test_copies_identical(self):
        for skill in SKILLS[1:]:
            for rel in SHARED_BY_SKILL[skill]:
                for f in files(rel):
                    other = os.path.join(ROOT, skill, f)
                    self.assertTrue(os.path.isfile(other), "%s missing in %s" % (f, skill))
                    self.assertTrue(filecmp.cmp(os.path.join(ROOT, SKILLS[0], f), other, shallow=False),
                                    "%s differs between %s and %s: copy it over" % (f, SKILLS[0], skill))

    def test_no_extra_files_in_copies(self):
        for skill in SKILLS[1:]:
            d = os.path.join(ROOT, skill, "scripts", "chrome_session")
            if "scripts/chrome_session" not in SHARED_BY_SKILL[skill]:
                self.assertFalse(os.path.exists(d), "%s does not use the browser code" % skill)
                continue
            extra = set(f for f in os.listdir(d) if f.endswith(".py")) - \
                set(os.path.basename(f) for f in files("scripts/chrome_session"))
            self.assertEqual(extra, set())

    def test_config_logging_url_rule_matches_browser_code(self):
        import sys
        sys.path.insert(0, os.path.join(ROOT, SKILLS[0], "scripts"))
        import config
        from chrome_session import tabs
        for url in ["https://a.cloud.logs.services.eu10.hana.ondemand.com/app", "http://a.hana.ondemand.com",
                    "https://a.hana.ondemand.com.evil.example", "https://evil.example/x.hana.ondemand.com",
                    "https://a.hana.ondemand.com:99999/", "https://u@a.hana.ondemand.com"]:
            for match in ("", "cloud.logs"):
                self.assertEqual(config.is_logging_url(url, match), tabs.is_logging_url(url, match), (url, match))


if __name__ == "__main__":
    unittest.main()
