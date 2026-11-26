import json
import unittest
from pathlib import Path

from tests.support import GalleryTestCase, record


def load_paper_fixture():
    path = Path(__file__).with_name("samples") / "paper-walk.json"
    return json.loads(path.read_text(encoding="utf-8"))


class PaperFixtureTest(GalleryTestCase):
    def test_original_arrivals_after_new_issue(self):
        fixture = load_paper_fixture()
        original = self.publish(self.proof(self.save(fixture["map"])))
        original_id = original.id_for("guide")
        self.assertEqual(original.itinerary()["stations"], ["S", "J", "K", "T"])
        walk = self.start(self.receive(original_id))
        walk_id = walk.id_for("walk")
        for ordinal, station in enumerate(("J", "K", "T"), start=1):
            walk = self.arrive(walk, station, ordinal)
        expected = record(original_id, "complete", ["S", "J", "K", "T"])
        self.assertEqual(walk.walk(), expected)

        revised = self.publish(self.proof(self.save(fixture["new_map"])))
        self.assertEqual(revised.itinerary()["stations"], ["S", "T"])
        self.assertNotEqual(revised.id_for("guide"), original_id)
        current_id = int(self.browser.get("/guides").by_id["current-guide"]["data-id"])
        self.assertEqual(current_id, revised.id_for("guide"))
        observed = self.read_walk(walk_id).walk()
        self.assertEqual(observed, expected)
        print(json.dumps({"walk_id": walk_id, "original": observed, "current_guide": current_id}, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main(verbosity=2)
