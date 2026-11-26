"""A Story with subtasks: fx ticket reads the subtasks into the brief, filing the plan reuses them (one merge
request each) instead of creating new tickets, and once every child has merged the factory proposes closing
the Story. Run from plugins/factory: python3 -m unittest discover -s tests"""
import json
from unittest import mock

from test_fx import FactoryCase, fx
from test_v2 import main

PLAN = """PLAN: READY
SKILLS: none

## Summary
- Export in three subtasks

## Stories
1. API  2. UI  3. Docs page

```json
{"stories": [
  {"title": "Export API", "description": "CSV endpoint", "spec": "stories/01-api.md", "ticket": "ABC-41",
   "depends_on": []},
  {"title": "Export button", "description": "UI", "spec": "stories/02-ui.md", "depends_on": [0]},
  {"title": "Export help page", "description": "A help page for the export", "depends_on": []}
]}
```
"""


class SubtaskCase(FactoryCase):
    def setUp(self):
        super().setUp()
        cfg = json.loads((self.root / "factory/config.json").read_text())
        cfg["jira"]["transitions"]["parent_done"] = "Done"
        (self.root / "factory/config.json").write_text(json.dumps(cfg))
        t = self.tracker
        t.add("ABC-40", "Audit export", body="Admins export the audit log", labels=(), points=5)
        t.add("ABC-41", "Export API", body="Endpoint returning CSV", labels=(), parent="ABC-40", type_="Sub-task",
              points=2)
        t.add("ABC-42", "Export button", body="Button on the audit page", labels=(), parent="ABC-40",
              type_="Sub-task", points=3)
        t.add("ABC-43", "Spike: CSV library", labels=(), parent="ABC-40", type_="Sub-task", status="Done", done=True)
        self.brief = self.root / "factory/briefs/export"

    def read(self):
        rc, out, err = main("ticket", "ABC-40", "--brief", "export")
        self.assertEqual(rc, 0, err)
        return out

    def plan(self, text=PLAN):
        self.read()
        (self.brief / "stories").mkdir(exist_ok=True)
        (self.brief / "brief.md").write_text("PHASE: review\nTITLE: Audit export\nTICKET: ABC-40\nKEYS: none\n")
        (self.brief / "stories/01-api.md").write_text("SPEC: READY\n\n## Summary\n- api\n")
        (self.brief / "stories/02-ui.md").write_text("SPEC: READY\nTICKET: ABC-42\n\n## Summary\n- ui\n")
        (self.brief / "plan.md").write_text(text)
        self.assertEqual(main("plan", "export", "--approve")[0], 0)

    def merged(self, *keys):
        for k in keys:
            self.jd(k).mkdir(parents=True, exist_ok=True)
            (self.jd(k) / "job.json").write_text(json.dumps({
                "key": k, "stage": "merged", "title": self.tracker.issues[k]["title"], "round": 1,
                "mr": {"iid": 1, "url": f"https://gl/mr/{k}"}, "history": []}))


class TestReadingSubtasks(SubtaskCase):
    def test_subtasks_and_points_are_copied_into_the_brief_as_data(self):
        out = self.read()
        self.assertIn("subtasks: 3 (2 open): ABC-41 Export API, ABC-42 Export button", out)
        text = (self.brief / "ticket.md").read_text()
        data = text[text.index("<<<DATA-"):]
        self.assertIn("Story points: 5", data)
        self.assertIn("## Subtasks", data)
        self.assertIn("### ABC-41: Export API\nSub-task · To Do · 2 points\n\nEndpoint returning CSV", data)
        self.assertIn("### ABC-43: Spike: CSV library\nSub-task · Done · done", data)
        st = json.loads((self.brief / "plan.json").read_text())
        self.assertEqual(st["ticket_type"], "Story")
        self.assertEqual([c["key"] for c in st["subtasks"]], ["ABC-41", "ABC-42", "ABC-43"])
        self.assertTrue(st["subtasks"][2]["done"])

    def test_a_ticket_without_subtasks_reads_as_before(self):
        self.tracker.add("ABC-50", "Lonely", labels=())
        rc, out, _ = main("ticket", "ABC-50")
        self.assertEqual(rc, 0)
        self.assertNotIn("subtasks:", out)
        self.assertNotIn("## Subtasks", (self.root / "factory/briefs/abc-50/ticket.md").read_text())


class TestFilingOntoSubtasks(SubtaskCase):
    def test_existing_subtasks_are_reused_and_queued_and_new_work_becomes_a_subtask(self):
        self.plan()
        rc, out, err = main("plan", "export", "--file")
        self.assertEqual(rc, 0, err)
        self.assertIn("ABC-40 is the parent; its subtasks are built one merge request each", out)
        self.assertIn("queued existing ABC-41, ABC-42", out)
        self.assertIn("NEXT done plan export filed", out)
        self.assertEqual(self.tracker.created, [("ABC-100", "ABC-40")], "only the new story is created")
        self.assertEqual(self.tracker.types["ABC-100"], "Sub-task", "created as the parent's subtask type")
        for k in ("ABC-41", "ABC-42", "ABC-100"):
            self.assertIn("factory", self.tracker.labels_[k])
        self.assertNotIn("factory", self.tracker.labels_["ABC-40"], "the parent is never queued")
        self.assertIn("api", (self.root / "factory/specs/ABC-41.md").read_text())
        self.assertIn("ui", (self.root / "factory/specs/ABC-42.md").read_text())
        deps = json.loads((self.root / "factory/specs/deps.json").read_text())
        self.assertEqual(deps["ABC-42"], ["ABC-41"])
        parent = json.loads((self.root / "factory/specs/ABC-40.epic.json").read_text())
        self.assertEqual(parent["children"], ["ABC-41", "ABC-42", "ABC-100"])
        self.assertTrue(parent["close_when_merged"])
        queue = self.fx().queue()
        self.assertIn("start ABC-41 Export API", queue)
        self.assertIn("blocked ABC-42 (waits on ABC-41)", queue)

    def test_hold_files_without_queueing(self):
        self.plan()
        rc, out, err = main("plan", "export", "--file", "--hold")
        self.assertEqual(rc, 0, err)
        self.assertIn("held existing ABC-41, ABC-42", out)
        self.assertNotIn("factory", self.tracker.labels_["ABC-41"])
        self.assertTrue((self.root / "factory/specs/ABC-41.md").exists())

    def test_one_story_on_a_subtask_makes_the_ticket_its_parent(self):
        one = PLAN.split("```json")[0] + '```json\n{"stories": [{"title": "Export API", "description": "x", ' \
                                         '"spec": "stories/01-api.md", "ticket": "ABC-41"}]}\n```\n'
        self.plan(one)
        rc, out, err = main("plan", "export", "--file")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.tracker.created, [])
        self.assertFalse((self.root / "factory/specs/ABC-40.md").exists(), "the spec goes on the subtask")
        self.assertTrue((self.root / "factory/specs/ABC-41.md").exists())
        self.assertEqual(json.loads((self.root / "factory/specs/ABC-40.epic.json").read_text())["children"],
                         ["ABC-41"])

    def test_refuses_tickets_that_are_not_open_subtasks_of_the_brief(self):
        self.tracker.add("ABC-60", "Someone else's", labels=())
        for ticket, why in (("ABC-60", "is not a subtask of ABC-40"), ("ABC-43", "already done")):
            self.plan(PLAN.replace('"ticket": "ABC-41"', f'"ticket": "{ticket}"'))
            rc, _, err = main("plan", "export", "--file")
            self.assertEqual(rc, 1)
            self.assertIn(why, err)
            self.assertEqual(self.tracker.created, [], "nothing filed")
        (self.brief / "plan.md").write_text(PLAN.replace('"ticket": "ABC-41"', '"ticket": "ABC-42"'))
        rc, _, err = main("plan", "export", "--approve")
        self.assertEqual(rc, 1, "caught when the plan is read")
        self.assertIn("ABC-42 is already story 1", err)

    def test_a_brief_without_a_ticket_cannot_name_one(self):
        self.brief.mkdir(parents=True)
        (self.brief / "stories").mkdir()
        (self.brief / "stories/01-api.md").write_text("SPEC: READY\n\n## Summary\n- api\n")
        (self.brief / "stories/02-ui.md").write_text("SPEC: READY\n\n## Summary\n- ui\n")
        (self.brief / "plan.md").write_text(PLAN)
        main("plan", "export", "--approve")
        rc, _, err = main("plan", "export", "--file")
        self.assertEqual(rc, 1)
        self.assertIn("isn't tied to a ticket", err)


class TestClosingTheParent(SubtaskCase):
    def file(self):
        self.plan()
        self.assertEqual(main("plan", "export", "--file")[0], 0)

    def test_proposes_done_once_every_child_has_merged(self):
        self.file()
        self.merged("ABC-41", "ABC-42")
        queue = self.fx().queue()
        self.assertFalse(any("parent" in line and line.startswith("done") for line in queue), queue)
        self.assertEqual(self.tracker.transitions, [])
        rc, out, _ = main("status")
        self.assertIn("parent       2/3 merged · open · children ABC-41, ABC-42, ABC-100", out)
        self.merged("ABC-100")
        queue = self.fx().queue()
        self.assertIn("done ABC-40 parent (all 3 merged; proposed: Done)", queue)
        self.assertEqual(self.tracker.transitions, [("ABC-40", "parent_done")])
        body = self.tracker.comments_["ABC-40"][-1]["body"]
        self.assertIn("All 3 parts of ABC-40 have merged", body)
        self.assertIn("- ABC-41: Export API", body)
        self.assertIn("https://gl/mr/ABC-100", body)
        self.assertIn("Moving ABC-40 to Done.", body)
        self.assertNotIn("done ABC-40", "\n".join(self.fx().queue()), "proposed once")
        self.assertEqual(len(self.tracker.transitions), 1)
        self.assertIn("3/3 merged · closed", main("status")[1])

    def test_other_open_subtasks_keep_the_parent_open(self):
        self.tracker.add("ABC-44", "Manual QA", labels=(), parent="ABC-40", type_="Sub-task")
        self.file()
        self.merged("ABC-41", "ABC-42", "ABC-100")
        queue = self.fx().queue()
        self.assertIn("done ABC-40 parent (all 3 merged; still open: ABC-44)", queue)
        self.assertEqual(self.tracker.transitions, [], "no Done while a subtask is open")
        body = self.tracker.comments_["ABC-40"][-1]["body"]
        self.assertIn("Still open, outside the factory: ABC-44 (Manual QA)", body)
        parent = json.loads((self.root / "factory/specs/ABC-40.epic.json").read_text())
        self.assertEqual(parent["left_open"], ["ABC-44"])

    def test_parents_filed_before_this_version_are_left_alone(self):
        specs = self.root / "factory/specs"
        specs.mkdir(parents=True, exist_ok=True)
        (specs / "ABC-40.epic.json").write_text(json.dumps({"children": ["ABC-41"]}))
        self.merged("ABC-41")
        self.assertFalse(any(line.startswith("done ABC-40") for line in self.fx().queue()))
        self.assertEqual(self.tracker.transitions, [])

    def test_no_transition_configured_only_comments(self):
        cfg = json.loads((self.root / "factory/config.json").read_text())
        cfg["jira"]["transitions"]["parent_done"] = None
        (self.root / "factory/config.json").write_text(json.dumps(cfg))
        self.file()
        self.merged("ABC-41", "ABC-42", "ABC-100")
        self.assertIn("done ABC-40 parent (all 3 merged)", self.fx().queue())
        self.assertIn("Close ABC-40 when you're ready.", self.tracker.comments_["ABC-40"][-1]["body"])


class TestLocalSubtasks(FactoryCase):
    def setUp(self):
        super().setUp()
        self.p1.stop()
        cfg = json.loads((self.root / "factory/config.json").read_text())
        cfg["tracker"] = "local"
        (self.root / "factory/config.json").write_text(json.dumps(cfg))
        self.p1 = mock.patch.object(fx, "make_tracker", fx.make_tracker)
        self.p1.start()

    def test_local_children_come_from_parent_headers_and_parent_done_moves_the_file(self):
        q = self.root / "factory/queue"
        q.mkdir(parents=True, exist_ok=True)
        (q / "SPEC-1.md").write_text("TITLE: Story\nSTATUS: held\nPOINTS: 3\n\nthe story\n")
        (q / "SPEC-2.md").write_text("TITLE: Part one\nSTATUS: held\nKIND: subtask\nPARENT: SPEC-1\n\nfirst\n")
        (q / "SPEC-3.md").write_text("TITLE: Other\nSTATUS: open\n\nunrelated\n")
        t = self.fx().tk("SPEC-1")
        self.assertEqual([c["key"] for c in t.children("SPEC-1")], ["SPEC-2"])
        self.assertEqual(t.issue("SPEC-1")["points"], "3")
        self.assertTrue(t.transition("SPEC-1", "parent_done"))
        self.assertTrue((q / "done/SPEC-1.md").exists())


class TestSubtasksThroughTheJiraBridge(FactoryCase):
    def setUp(self):
        super().setUp()
        self.p1.stop()
        cfg = json.loads((self.root / "factory/config.json").read_text())
        cfg["tracker"] = "jira-mcp"
        cfg["jira"]["url"] = "https://acme.atlassian.net"
        (self.root / "factory/config.json").write_text(json.dumps(cfg))
        self.p1 = mock.patch.object(fx, "make_tracker", fx.make_tracker)
        self.p1.start()

    def answer(self, rid, data):
        d = self.root / "factory/bridge/responses"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{rid}.json").write_text(json.dumps(data))

    def test_closing_reads_the_subtasks_then_waits_for_approval(self):
        cfg = json.loads((self.root / "factory/config.json").read_text())
        cfg["jira"]["transitions"]["parent_done"] = "Done"
        (self.root / "factory/config.json").write_text(json.dumps(cfg))
        specs = self.root / "factory/specs"
        specs.mkdir(parents=True, exist_ok=True)
        (specs / "ABC-7.epic.json").write_text(json.dumps({"children": ["ABC-8"], "close_when_merged": True}))
        self.jd("ABC-8").mkdir(parents=True)
        (self.jd("ABC-8") / "job.json").write_text(json.dumps({"key": "ABC-8", "stage": "merged", "title": "Part",
                                                              "mr": {"url": "https://gl/mr/8"}, "history": []}))
        rc, out, _ = main("queue")
        self.assertTrue(out.strip().startswith("NEXT sync"), out)
        self.assertIn("children-ABC-7", json.loads((self.root / "factory/bridge/requests.json").read_text()))
        self.answer("children-ABC-7", {"issues": [{"key": "ABC-8", "title": "Part", "done": True}]})
        rc, out, err = main("queue")
        self.assertEqual(rc, 0, err)
        self.assertIn("done ABC-7 parent (all 1 merged; proposed: Done)", out)
        ops = sorted((o["op"], o["status"]) for o in fx.Outbox(self.root).all())
        self.assertEqual(ops, [("comment", "pending"), ("transition", "pending")])
        self.assertIn("pending approval", out)

    def test_subtasks_are_read_in_the_same_reader_trip(self):
        rc, out, _ = main("ticket", "ABC-7")
        self.assertTrue(out.strip().startswith("NEXT sync"), out)
        reqs = json.loads((self.root / "factory/bridge/requests.json").read_text())
        self.assertEqual(reqs["children-ABC-7"]["kind"], "children")
        self.answer("issue-ABC-7", {"key": "ABC-7", "title": "Story", "type": "Story", "points": 8,
                                    "reporter_id": "acc-1", "reporter": "Pat"})
        self.answer("comments-ABC-7", {"comments": []})
        self.answer("myself", {"id": "acc-me"})
        self.answer("children-ABC-7", {"issues": [
            {"key": "ABC-8", "title": "Part one", "status": "To Do", "type": "Subtask", "done": False, "points": 3},
            {"key": "bad key", "title": "dropped"}]})
        rc, out, err = main("ticket", "ABC-7")
        self.assertEqual(rc, 0, err)
        self.assertIn("subtasks: 1 (1 open): ABC-8 Part one", out)
        text = (self.root / "factory/briefs/abc-7/ticket.md").read_text()
        self.assertIn("Story points: 8", text)
        self.assertIn("### ABC-8: Part one\nSubtask · To Do · 3 points", text)
