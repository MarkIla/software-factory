"""The local queue for Jira tickets (jira.queue: local): queueing and holding change factory/queue/jira.json,
no labels are ever written to Jira, and jira.jql only limits which tickets may be queued.
Run from plugins/factory: python3 -m unittest discover -s tests"""
import io
import json
import sys
from unittest import mock

from test_fx import FactoryCase, FakeTracker, fx
from test_ticket import ONE_STORY
from test_v2 import ApprovingTracker, main


class LocalQueueCase(FactoryCase):
    jql = "project = ABC"

    def setUp(self):
        super().setUp()
        self.p1.stop()
        cfg = json.loads((self.root / "factory/config.json").read_text())
        cfg["tracker"] = "jira-mcp"
        cfg["jira"]["queue"] = "local"
        cfg["jira"]["jql"] = self.jql
        (self.root / "factory/config.json").write_text(json.dumps(cfg))
        self.p1 = mock.patch.object(fx, "make_tracker", fx.make_tracker)
        self.p1.start()

    def answer(self, rid, data):
        d = self.root / "factory/bridge/responses"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{rid}.json").write_text(json.dumps(data))

    def queued(self):
        p = self.root / "factory/queue/jira.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def ops(self):
        return fx.Outbox(self.root).all()

    def release(self, key, title="Add subtract"):
        self.answer(f"scope-{key}", {"issues": [{"key": key, "title": title}]})
        rc, out, err = main("release", key)
        self.assertEqual(rc, 0, err)
        return out


class TestLocalQueue(LocalQueueCase):
    def test_the_work_profile_queues_locally_by_default(self):
        self.assertEqual(fx.PROFILES["work"]["jira"]["queue"], "local")
        self.assertEqual(fx.DEFAULTS["jira"]["queue"], "jql", "existing configs keep the label queue")

    def test_queueing_is_local_and_checked_against_the_scope(self):
        rc, out, _ = main("queue")
        self.assertNotIn("NEXT sync", out, "no Jira search to list the queue")
        rc, out, _ = main("release", "ABC-7")
        self.assertTrue(out.strip().startswith("NEXT sync"), out)
        reqs = json.loads((self.root / "factory/bridge/requests.json").read_text())
        self.assertEqual(reqs["scope-ABC-7"]["jql"], "(project = ABC) AND key = ABC-7")
        out = self.release("ABC-7")
        self.assertIn("released ABC-7: the next /factory:run picks it up", out)
        self.assertEqual(self.queued()["ABC-7"]["title"], "Add subtract")
        self.assertIn("start ABC-7 Add subtract", main("queue")[1])
        self.assertEqual(self.ops(), [], "queueing writes nothing to Jira")

        self.answer("scope-XYZ-1", {"issues": []})
        rc, _, err = main("release", "XYZ-1")
        self.assertEqual(rc, 1)
        self.assertIn("outside the factory's Jira scope", err)
        self.assertNotIn("XYZ-1", self.queued())

        rc, out, _ = main("hold", "ABC-7")
        self.assertEqual(rc, 0)
        self.assertIn("held ABC-7", out)
        self.assertNotIn("ABC-7", self.queued())
        self.assertEqual(self.ops(), [])

    def test_an_unqueued_ticket_is_refused(self):
        rc, _, err = main("create", "ABC-8")
        self.assertEqual(rc, 1)
        self.assertIn("queue it first (fx release ABC-8)", err)

    def test_a_run_writes_no_labels_to_jira(self):
        self.release("ABC-7")
        main("queue")
        self.answer("issue-ABC-7", {"key": "ABC-7", "title": "Add subtract", "body": "Please add subtract",
                                    "type": "Story", "status": "To Do", "labels": [],
                                    "reporter_id": "acc-1", "reporter": "Pat"})
        self.answer("comments-ABC-7", {"comments": []})
        self.answer("myself", {"id": "acc-me"})
        rc, out, err = main("create", "ABC-7")
        self.assertIn("ABC-7 created", out, err)
        main("step", "ABC-7")
        self.intake("ABC-7")
        main("step", "ABC-7")
        with mock.patch.object(sys, "stdin", io.StringIO("Not now")):
            main("reject", "ABC-7")
        kinds = {o["op"] for o in self.ops()}
        self.assertNotIn("labels", kinds, "status labels are skipped")
        self.assertIn("comment", kinds, "comments still go through the outbox")
        self.assertNotIn("ABC-7", self.queued(), "a finished job leaves the queue")


class TestLocalQueueWithoutScope(LocalQueueCase):
    jql = ""

    def test_any_ticket_can_be_queued_without_a_reader_trip(self):
        rc, out, err = main("release", "PTB-9")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("NEXT sync", out)
        self.assertIn("PTB-9", self.queued())


class TestLocalQueueCreates(LocalQueueCase):
    def setUp(self):
        super().setUp()
        self.p1.stop()
        self.raw = ApprovingTracker(fx.deep_merge(fx.DEFAULTS, json.loads((self.root / "factory/config.json").read_text())))
        self.p1 = mock.patch.object(fx, "make_tracker", lambda cfg, root, home=None: fx.LocalJiraQueue(
            fx.Outboxed(self.raw, fx.Outbox(self.root), auto=False), cfg, self.root))
        self.p1.start()

    def test_new_tickets_carry_no_factory_labels_and_join_the_queue_once_created(self):
        spec = self.root / "spec.md"
        spec.write_text("SPEC: READY\n\n## Summary\n- export\n")
        main("file", "--title", "Add export", "--spec", str(spec))
        main("file", "--title", "Later", "--spec", str(spec), "--hold")
        creates = [o for o in self.ops() if o["op"] == "create"]
        self.assertEqual([o["args"]["labels"] for o in creates], [[], []])
        main("outbox", "approve", "all")
        keys = {title: key for key, title in ((k, self.raw.issues[k]["title"]) for k in self.raw.issues)}
        self.assertIn(keys["Add export"], self.queued())
        self.assertNotIn(keys["Later"], self.queued(), "held: created, not queued")
        self.assertTrue(all(not lbs for lbs in self.raw.labels_.values()), "no labels on the Jira tickets")


class TestFilingOntoATicketLocally(FactoryCase):
    def setUp(self):
        super().setUp()
        self.p1.stop()
        cfg = json.loads((self.root / "factory/config.json").read_text())
        cfg["jira"]["queue"], cfg["jira"]["jql"] = "local", ""
        (self.root / "factory/config.json").write_text(json.dumps(cfg))
        self.p1 = mock.patch.object(fx, "make_tracker", lambda cfg, root, home=None: fx.LocalJiraQueue(
            self.tracker, cfg, self.root))
        self.p1.start()

    def test_vision_brief_on_a_ticket_queues_it_locally(self):
        self.tracker.add("PTB-5", "Dark mode", labels=())
        d = self.root / "factory/briefs/dark-mode"
        main("ticket", "PTB-5", "--brief", "dark-mode")
        (d / "brief.md").write_text("PHASE: review\nTITLE: Dark mode\nTICKET: PTB-5\nKEYS: none\n")
        (d / "spec.md").write_text("SPEC: READY\n\n## Summary\n- dark mode\n")
        (d / "plan.md").write_text(ONE_STORY)
        main("plan", "dark-mode", "--approve")
        rc, out, err = main("plan", "dark-mode", "--file")
        self.assertEqual(rc, 0, err)
        queued = json.loads((self.root / "factory/queue/jira.json").read_text())
        self.assertIn("PTB-5", queued)
        self.assertEqual(self.tracker.labels_["PTB-5"], set(), "the ticket's labels are untouched")
        self.assertIn("start PTB-5", "\n".join(self.fx().queue()))
