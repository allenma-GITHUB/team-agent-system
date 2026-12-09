#!/usr/bin/env python3
"""
`_handle_workflow_approve`/`_handle_process`/`_handle_agent_run` each used
to read a yes/no request field with `bool(body.get(key, default))`.
Python's `bool()` on any non-empty string - including the string
"false" - is `True`: a caller that sent the JSON string `"false"`
instead of the JSON boolean `false` got silently treated as `"true"`.

For `/api/workflow/approve`'s `approved` field this is the project's
signature bug shape wearing a different hat: a rejection sent as the
string `"false"` actually approved the step, and the response reported
a clean "approved by <agent>" success - the same fabricated-confidence
gap as checkpoints 27/28/34, via a type-trust gap instead of a
status-field gap. `sequential`/`full_output` on `/api/process`/
`/api/agent-run` have the identical defect, lower stakes.

Confirmed live before touching anything, via the real
`DashboardRequestHandler` running on an ephemeral port inside an
isolated temp directory, with a real "tech_lead" approver registered
(the bug_fix template's `verify` step names its approval_role by exact
agent_id, same as test_web_server.py's own approval test) and a real
workflow step genuinely awaiting approval: posting
`{"approved": "false", ...}` returned HTTP 200 with
`step_statuses["verify"] == "approved"` and `"approved by tech_lead"`
in the log - the opposite of what was asked, reported as success.

Fix: `_parse_bool()` now requires the value already be a real Python
bool (what a real JSON `true`/`false` decodes to) and raises ValueError
- turned into a 400 by each handler - for anything else, including the
string `"false"`, `"true"`, `0`, `1`, or `None` sent explicitly. A
missing key still falls back to the handler's own True/False default,
which is already a real bool, so existing callers that omit the field
are unaffected.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import shutil
import tempfile
import threading
import urllib.error
import urllib.request

import web_server
from agent_state import agent_registry, AgentProfile
from http.server import ThreadingHTTPServer

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # tests/ -> repo root


def print_section(title: str):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}\n")


class RunningServer:
    """Same isolated-cwd/ephemeral-port harness test_web_server.py uses."""

    def __enter__(self):
        self._original_cwd = os.getcwd()
        self._tmpdir = tempfile.mkdtemp()
        shutil.copy(os.path.join(REPO_ROOT, "config.json"), self._tmpdir)
        os.chdir(self._tmpdir)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web_server.DashboardRequestHandler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=10)
        os.chdir(self._original_cwd)
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def get(self, path: str):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def post(self, path: str, body: dict):
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data,
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())


def _advance_to_awaiting_approval(server):
    """Drives a fresh bug_fix workflow instance to its `verify` step,
    which requires approval - same sequence test_web_server.py's own
    approval test uses."""
    _, started = server.post("/api/workflow/start", {"template_id": "bug_fix"})
    instance_id = started["instance"]["instance_id"]
    server.post("/api/workflow/next", {"instance_id": instance_id})
    server.post("/api/workflow/complete", {"instance_id": instance_id, "step_id": "triage"})
    server.post("/api/workflow/next", {"instance_id": instance_id})
    server.post("/api/workflow/complete", {"instance_id": instance_id, "step_id": "fix"})
    _, body = server.post("/api/workflow/next", {"instance_id": instance_id})  # -> verify
    _, body = server.post("/api/workflow/complete", {"instance_id": instance_id, "step_id": "verify"})
    assert body["instance"]["step_statuses"]["verify"] == "awaiting_approval"
    return instance_id


def test_approved_as_the_string_false_is_rejected_not_silently_approved():
    """The headline bug: `{"approved": "false"}` must NOT approve the step."""
    print_section("1. /api/workflow/approve Rejects The String 'false' Instead Of Approving")

    with RunningServer() as server:
        if agent_registry.get("tech_lead") is None:
            agent_registry.register(AgentProfile(
                agent_id="tech_lead", name="tech_lead", agent_type="SpecialistAgent",
                department="engineering", expertise_areas=[], skill_level=5,
                capabilities=[], constraints=[],
            ))
        instance_id = _advance_to_awaiting_approval(server)

        status, body = server.post("/api/workflow/approve", {
            "instance_id": instance_id, "step_id": "verify", "approver_id": "tech_lead",
            "approved": "false",
        })
        print(f"  approved='false' (string) -> status={status} body={body}")
        assert status == 400
        assert "approved" in body["error"]
        assert "boolean" in body["error"]

        # Must still be sitting at awaiting_approval - not flipped to
        # approved - the rejected bad input changed nothing.
        status, instances = server.get("/api/workflows")
        instance = next(i for i in instances if i["instance_id"] == instance_id)
        print(f"  instance state after rejected bad input -> {instance['step_statuses']}")
        assert instance["step_statuses"]["verify"] == "awaiting_approval"


def test_approved_as_a_real_bool_still_works_both_ways():
    """Sanity: real JSON booleans (what every actual client sends) are
    unaffected by the stricter check, in both directions."""
    print_section("2. /api/workflow/approve Still Works With Real Booleans")

    with RunningServer() as server:
        if agent_registry.get("tech_lead") is None:
            agent_registry.register(AgentProfile(
                agent_id="tech_lead", name="tech_lead", agent_type="SpecialistAgent",
                department="engineering", expertise_areas=[], skill_level=5,
                capabilities=[], constraints=[],
            ))

        # Real False actually rejects.
        instance_id = _advance_to_awaiting_approval(server)
        status, body = server.post("/api/workflow/approve", {
            "instance_id": instance_id, "step_id": "verify", "approver_id": "tech_lead",
            "approved": False,
        })
        print(f"  approved=False (real bool) -> status={status} step_statuses={body['instance']['step_statuses']}")
        assert status == 200
        assert body["instance"]["step_statuses"]["verify"] != "approved"

        # Real True actually approves.
        instance_id = _advance_to_awaiting_approval(server)
        status, body = server.post("/api/workflow/approve", {
            "instance_id": instance_id, "step_id": "verify", "approver_id": "tech_lead",
            "approved": True,
        })
        print(f"  approved=True (real bool) -> status={status} step_statuses={body['instance']['step_statuses']}")
        assert status == 200
        assert body["instance"]["step_statuses"]["verify"] == "approved"

        # Omitted entirely still falls back to the documented default (True).
        instance_id = _advance_to_awaiting_approval(server)
        status, body = server.post("/api/workflow/approve", {
            "instance_id": instance_id, "step_id": "verify", "approver_id": "tech_lead",
        })
        print(f"  approved omitted -> status={status} step_statuses={body['instance']['step_statuses']}")
        assert status == 200
        assert body["instance"]["step_statuses"]["verify"] == "approved"


def test_process_sequential_rejects_non_boolean_strings():
    """/api/process's `sequential` flag has the identical defect, lower
    stakes (it only picks parallel vs. serial execution) - same fix,
    same proof."""
    print_section("3. /api/process Rejects Non-Boolean `sequential`")

    with RunningServer() as server:
        status, body = server.post("/api/process", {"sequential": "false"})
        print(f"  sequential='false' (string) -> status={status} body={body}")
        assert status == 400
        assert "sequential" in body["error"]
        assert "boolean" in body["error"]

        status, body = server.post("/api/process", {"sequential": False})
        print(f"  sequential=False (real bool) -> status={status}")
        assert status == 200

        status, body = server.post("/api/process", {})
        print(f"  sequential omitted -> status={status}")
        assert status == 200


def test_agent_run_full_output_rejects_non_boolean_strings():
    """/api/agent-run's `full_output` flag has the identical defect."""
    print_section("4. /api/agent-run Rejects Non-Boolean `full_output`")

    with RunningServer() as server:
        status, body = server.post("/api/agent-run", {
            "question": "What is engineering's budget?", "full_output": "false",
        })
        print(f"  full_output='false' (string) -> status={status} body={body}")
        assert status == 400
        assert "full_output" in body["error"]
        assert "boolean" in body["error"]


def main():
    print("\n" + "=" * 60)
    print("  WEB API BOOLEAN-FIELD COERCION REGRESSION TEST")
    print("=" * 60)

    for _ in range(2):  # run twice back-to-back: no hidden cross-run state
        test_approved_as_the_string_false_is_rejected_not_silently_approved()
        test_approved_as_a_real_bool_still_works_both_ways()
        test_process_sequential_rejects_non_boolean_strings()
        test_agent_run_full_output_rejects_non_boolean_strings()

    print("\n✅ All web API boolean-field coercion tests passed!\n")


if __name__ == "__main__":
    main()
