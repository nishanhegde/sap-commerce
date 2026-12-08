"""Each skill folder is self-contained, so shared code is copied per skill: keep the copies identical."""
import filecmp
import os
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills")
SKILLS = ["sap-commerce-logs", "sap-commerce-hac"]
SHARED = ["scripts/config.py", "scripts/chrome_session"]


def files(rel):
    base = os.path.join(ROOT, SKILLS[0], rel)
    if os.path.isfile(base):
        return [rel]
    return sorted(os.path.join(rel, f) for f in os.listdir(base) if f.endswith(".py"))


class SharedCodeTest(unittest.TestCase):
    def test_copies_identical(self):
        for rel in SHARED:
            for f in files(rel):
                for skill in SKILLS[1:]:
                    other = os.path.join(ROOT, skill, f)
                    self.assertTrue(os.path.isfile(other), "%s missing in %s" % (f, skill))
                    self.assertTrue(filecmp.cmp(os.path.join(ROOT, SKILLS[0], f), other, shallow=False),
                                    "%s differs between %s and %s: copy it over" % (f, SKILLS[0], skill))

    def test_no_extra_files_in_copies(self):
        for skill in SKILLS[1:]:
            d = os.path.join(ROOT, skill, "scripts", "chrome_session")
            extra = set(f for f in os.listdir(d) if f.endswith(".py")) - \
                set(os.path.basename(f) for f in files("scripts/chrome_session"))
            self.assertEqual(extra, set())


if __name__ == "__main__":
    unittest.main()
