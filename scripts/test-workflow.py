#!/usr/bin/env python3
"""Tests for .agents/hooks/workflow.py. Usage: python3 scripts/test-workflow.py"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HOOK = Path(__file__).resolve().parents[1] / ".agents" / "hooks" / "workflow.py"


PROJECT = Path(__file__).resolve().parents[1]


class WorkflowTest(unittest.TestCase):
    arguments = ()
    stopped = "ask"
    new_session = "/clear"

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "project"
        self.hook = self.root / ".agents" / "hooks" / "workflow.py"
        self.hook.parent.mkdir(parents=True)
        shutil.copy(HOOK, self.hook)
        self.transcript = Path(temporary.name) / "transcript.jsonl"
        self.tokens(1000)
        self.write("STATUS.md", "# Status\n\n## Work in Progress\n\n## Next Steps\n\n- [ ] Later\n")
        self.write("app.txt", "one")
        self.git("init", "-q")
        self.run_hook("SessionStart", source="startup")

    def git(self, *args):
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
        return subprocess.run(
            ["git", *identity, *args], cwd=self.root, check=True, capture_output=True, text=True
        ).stdout

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def tokens(self, count, extra=()):
        usage = {"input_tokens": 1, "cache_read_input_tokens": count - 1}
        entries = [{"type": "assistant", "message": {"model": "m", "usage": usage}}, *extra]
        self.transcript.write_text("".join(json.dumps(entry) + "\n" for entry in entries))

    def run_hook(self, event, env=None, **data):
        data = {
            "hook_event_name": event,
            "session_id": "s",
            "transcript_path": str(self.transcript),
            **data,
        }
        # The caller's limits must not change the results.
        clean = {key: value for key, value in os.environ.items() if not key.startswith("WORKFLOW_")}
        result = subprocess.run(
            [sys.executable, str(self.hook), *self.arguments],
            input=json.dumps(data),
            env={**clean, **(env or {})},
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout) if result.stdout else {}

    def start(self, agent, agent_id="a"):
        self.run_hook("SubagentStart", agent_id=agent_id, agent_type=agent)

    def stop(self, agent, verdict, agent_id="a"):
        return self.run_hook(
            "SubagentStop", agent_id=agent_id, agent_type=agent, last_assistant_message=verdict
        )

    def check(self, agent, verdict, during=None, agent_id="a"):
        self.start(agent, agent_id)
        if during:
            during()
        return self.stop(agent, verdict, agent_id)

    def commit_output(self, command="git commit -m x", **data):
        output = self.run_hook("PreToolUse", tool_name="Bash", tool_input={"command": command}, **data)
        return output.get("hookSpecificOutput", {})

    def commit_decision(self, command="git commit -m x"):
        return self.commit_output(command).get("permissionDecision")

    def test_review_is_requested_once_per_state(self):
        self.assertEqual(self.run_hook("Stop"), {})
        self.write("app.txt", "two")
        self.assertIn("reviewer", self.run_hook("Stop")["reason"])
        self.assertEqual(self.run_hook("Stop"), {})
        self.write("new.txt", "untracked")
        self.assertIn("reviewer", self.run_hook("Stop")["reason"])

    def test_markdown_needs_no_review(self):
        self.write("docs/notes.md", "text")
        self.assertEqual(self.run_hook("Stop"), {})

    def test_passed_review_allows_commit_and_survives_it(self):
        self.write("app.txt", "two")
        self.assertEqual(self.commit_decision(), self.stopped)
        self.check("reviewer", "Fine.\n\n**VERDICT: PASS**")
        self.assertIsNone(self.commit_decision())
        self.git("add", "-A")
        self.git("commit", "-qm", "x")
        self.assertEqual(self.run_hook("Stop"), {})

    def test_failed_review_blocks_until_fixed_and_passed(self):
        self.write("app.txt", "two")
        self.check("reviewer", "VERDICT: FAIL")
        self.assertEqual(self.commit_decision(), self.stopped)
        self.assertEqual(self.run_hook("Stop"), {})
        self.write("app.txt", "three")
        self.assertIn("reviewer", self.run_hook("Stop")["reason"])
        self.check("reviewer", "VERDICT: PASS")
        self.assertIsNone(self.commit_decision())

    def test_change_during_review_is_not_approved(self):
        self.write("app.txt", "two")
        self.check("reviewer", "VERDICT: PASS", during=lambda: self.write("app.txt", "three"))
        self.assertEqual(self.commit_decision(), self.stopped)

    def test_missing_verdict_is_requested(self):
        self.assertEqual(self.check("reviewer", "Looks good")["decision"], "block")

    def test_open_todos_need_confirmation(self):
        self.assertIsNone(self.commit_decision())
        self.write("STATUS.md", "## Work in Progress\n\n- [ ] A\n\n## Next Steps\n")
        self.assertEqual(self.commit_decision(), self.stopped)
        self.write("STATUS.md", "## Work in Progress\n\n- [x] A\n- [ ] B\n\n## Next Steps\n")
        self.assertEqual(self.commit_decision(), self.stopped)
        self.write("STATUS.md", "## Work in Progress\n\n- [x] A\n- [x] B\n\n## Next Steps\n")
        self.assertEqual(self.commit_decision(), self.stopped)
        self.write("STATUS.md", "## Work in Progress\n\nNone.\n\n## Next Steps\n\n- [ ] Later\n")
        self.assertIsNone(self.commit_decision())

    def test_commit_commands_are_recognized(self):
        self.write("app.txt", "two")
        for command in (
            "git add -A && git commit -m x",
            "git -C /tmp commit",
            "git -c a.b=c --no-pager commit -v",
        ):
            self.assertEqual(self.commit_decision(command), self.stopped, command)
        for command in ("git status", "git log --grep commit", "git commit-tree x", "ls commit"):
            self.assertIsNone(self.commit_decision(command), command)

    def test_commit_text_in_a_heredoc_is_no_commit(self):
        self.write("app.txt", "two")
        body = "<<'EOF'\nrun(\"git commit -m x\")\nEOF\n"
        for command in (f"cat > notes.sh {body}", f"python3 - {body}ls"):
            self.assertIsNone(self.commit_decision(command), command)
        for command in (
            f"cat > a.txt {body}git commit -m x",
            "git commit -F - <<'EOF'\nMessage\nEOF",
            "git commit -m \"$(cat <<'EOF'\nMessage\nEOF\n)\"",
            "bash <<'EOF'\ngit commit -m x\nEOF",
            "/bin/sh -s <<EOF\ngit commit -m x\nEOF",
        ):
            self.assertEqual(self.commit_decision(command), self.stopped, command)

    def test_guardian_runs_when_due_and_code_changed(self):
        due = {"WORKFLOW_GUARDIAN_HOURS": "0"}
        self.assertEqual(self.run_hook("Stop", env=due), {})
        self.write("app.txt", "two")
        self.check("reviewer", "VERDICT: PASS")
        self.assertEqual(self.run_hook("Stop"), {})
        self.assertIn("guardian", self.run_hook("Stop", env=due)["reason"])
        self.check("guardian", "VERDICT: PASS")
        self.assertEqual(self.run_hook("Stop", env=due), {})

    def test_failed_project_check_asks_until_a_new_run_passes(self):
        self.write("app.txt", "two")
        self.check("guardian", "VERDICT: FAIL", agent_id="g1")
        self.check("reviewer", "VERDICT: PASS", agent_id="r1")
        output = self.commit_output()
        self.assertEqual(output["permissionDecision"], self.stopped)
        self.assertIn("project check", output["permissionDecisionReason"])
        self.assertNotIn("reviewer", output["permissionDecisionReason"])
        self.write("app.txt", "three")
        self.check("reviewer", "VERDICT: PASS", agent_id="r2")
        self.run_hook("SessionStart", session_id="other", source="startup")
        self.assertEqual(self.commit_decision(), self.stopped)
        self.stop("guardian", "VERDICT: PASS", agent_id="g1")  # Resumed without a start event.
        self.check("guardian", "VERDICT: PASS", agent_id="g1")  # Resumed with one.
        self.assertEqual(self.commit_decision(), self.stopped)
        self.check("guardian", "VERDICT: PASS", agent_id="g2")
        self.assertIsNone(self.commit_decision())

    def test_project_check_started_before_the_failure_does_not_clear_it(self):
        self.start("guardian", "early")
        self.check("guardian", "VERDICT: FAIL", agent_id="g1")
        self.stop("guardian", "VERDICT: PASS", agent_id="early")
        self.check("guardian", "VERDICT: PASS", agent_id="early")
        self.assertEqual(self.commit_decision(), self.stopped)
        self.check("guardian", "VERDICT: PASS", agent_id="g2")
        self.assertIsNone(self.commit_decision())

    def test_new_project_check_failure_keeps_asking(self):
        self.check("guardian", "VERDICT: FAIL", agent_id="g1")
        self.start("guardian", "g2")
        self.check("guardian", "VERDICT: FAIL", agent_id="g3")
        self.stop("guardian", "VERDICT: PASS", agent_id="g2")  # Started before the new FAIL.
        self.check("guardian", "VERDICT: PASS", agent_id="g1")
        self.assertEqual(self.commit_decision(), self.stopped)
        self.check("guardian", "VERDICT: PASS", agent_id="g4")
        self.assertIsNone(self.commit_decision())

    def test_project_check_failure_without_start_event_counts(self):
        self.stop("guardian", "VERDICT: FAIL", agent_id="g1")
        self.assertEqual(self.commit_decision(), self.stopped)

    def test_project_check_failure_is_named_with_other_problems(self):
        self.write("app.txt", "two")
        self.write("STATUS.md", "## Work in Progress\n\n- [ ] A\n")
        self.check("guardian", "VERDICT: FAIL", agent_id="g1")
        reason = self.commit_output()["permissionDecisionReason"]
        for part in ("reviewer", "project check", "1 open to-do"):
            self.assertIn(part, reason)

    def test_caller_settings_do_not_reach_the_hook(self):
        self.tokens(100_000)
        for hours, limit in (("0", "60000"), ("3h", "many")):
            settings = {"WORKFLOW_GUARDIAN_HOURS": hours, "WORKFLOW_TOKEN_LIMIT": limit}
            with mock.patch.dict(os.environ, settings):
                self.assertEqual(self.run_hook("Stop"), {}, settings)

    def test_invalid_token_limit_falls_back_to_default(self):
        for number, value in enumerate(("60k", "1.5", "nan", "inf", "0", "-5", " ")):
            env = {"WORKFLOW_TOKEN_LIMIT": value}
            session = f"s{number}"
            self.tokens(299_999)
            message = self.run_hook("Stop", env=env, session_id=session)
            self.assertEqual(list(message), ["systemMessage"], value)
            for part in ("WORKFLOW_TOKEN_LIMIT", repr(value), "300,000"):
                self.assertIn(part, message["systemMessage"])
            self.tokens(300_000)
            self.assertEqual(
                self.run_hook("Stop", env=env, session_id=session)["decision"], "block", value
            )

    def test_invalid_guardian_hours_fall_back_to_default(self):
        self.write("app.txt", "two")
        self.check("reviewer", "VERDICT: PASS")
        state = self.root / ".git" / "agent-workflow.json"
        for number, value in enumerate(("3h", "nan", "inf", "-inf", "-1", " ")):
            env = {"WORKFLOW_GUARDIAN_HOURS": value}
            session = f"s{number}"
            output = self.run_hook("Stop", env=env, session_id=session)
            self.assertEqual(list(output), ["systemMessage"], value)
            for part in ("WORKFLOW_GUARDIAN_HOURS", repr(value), "default 3."):
                self.assertIn(part, output["systemMessage"])
        content = json.loads(state.read_text())
        content["guardian"]["time"] = time.time() - 3 * 3600 - 1
        state.write_text(json.dumps(content))
        output = self.run_hook("Stop", env={"WORKFLOW_GUARDIAN_HOURS": "3h"}, session_id="last")
        self.assertIn("guardian", output["reason"])
        self.assertIn("WORKFLOW_GUARDIAN_HOURS", output["systemMessage"])

    def test_empty_and_valid_settings_give_no_warning(self):
        for env in (
            {"WORKFLOW_GUARDIAN_HOURS": "", "WORKFLOW_TOKEN_LIMIT": ""},
            {"WORKFLOW_GUARDIAN_HOURS": "0", "WORKFLOW_TOKEN_LIMIT": "60000"},
            {"WORKFLOW_GUARDIAN_HOURS": "0.5"},
        ):
            self.assertEqual(self.run_hook("Stop", env=env), {}, env)

    def test_invalid_setting_is_reported_once_per_session_and_value(self):
        def message(value, **data):
            env = {"WORKFLOW_GUARDIAN_HOURS": value}
            return self.run_hook("Stop", env=env, **data).get("systemMessage", "")

        self.assertIn("'3h'", message("3h"))  # Became invalid during the session.
        self.assertEqual(message("3h"), "")
        self.assertIn("'4h'", message("4h"))
        self.assertEqual(message("3h"), "")
        self.assertIn("'3h'", message("3h", session_id="other"))

    def test_setting_warning_keeps_other_output(self):
        env = {"WORKFLOW_TOKEN_LIMIT": "many"}
        output = self.run_hook("SessionStart", env=env, session_id="a", source="clear")
        self.assertIn("Later", output["hookSpecificOutput"]["additionalContext"])
        self.assertIn("WORKFLOW_TOKEN_LIMIT", output["systemMessage"])
        self.write("app.txt", "two")
        output = self.run_hook(
            "PreToolUse", env=env, session_id="b", tool_input={"command": "git commit"}
        )
        self.assertEqual(output["hookSpecificOutput"]["permissionDecision"], self.stopped)
        self.assertIn("WORKFLOW_TOKEN_LIMIT", output["systemMessage"])
        self.tokens(300_000)
        self.assertEqual(self.run_hook("Stop", session_id="c")["decision"], "block")
        self.write("STATUS.md", "Saved")
        output = self.run_hook("Stop", env=env, session_id="c")
        self.assertIn(self.new_session, output["systemMessage"])
        self.assertIn("WORKFLOW_TOKEN_LIMIT", output["systemMessage"])

    def test_token_limit_requires_saved_handover(self):
        self.tokens(299_999)
        self.assertEqual(self.run_hook("PostToolUse"), {})
        self.assertEqual(self.run_hook("Stop"), {})
        self.tokens(300_000)
        reminder = self.run_hook("PostToolUse")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("300,000", reminder)
        self.assertEqual(self.run_hook("PostToolUse"), {})
        self.assertEqual(self.run_hook("PostToolUse", agent_id="a"), {})
        self.assertEqual(self.run_hook("Stop")["decision"], "block")
        self.write("STATUS.md", "Saved")
        self.assertIn(self.new_session, self.run_hook("Stop", stop_hook_active=True)["systemMessage"])
        self.tokens(330_000)
        self.assertEqual(self.run_hook("Stop")["decision"], "block")

    def test_token_limit_does_not_block_forever(self):
        self.tokens(300_000)
        self.assertEqual(self.run_hook("Stop")["decision"], "block")
        self.assertEqual(self.run_hook("Stop", stop_hook_active=True)["decision"], "block")
        self.assertIn("not updated", self.run_hook("Stop", stop_hook_active=True)["systemMessage"])

    def test_token_count_ignores_subagents_and_resets_after_compaction(self):
        big = {"cache_read_input_tokens": 400_000}
        self.tokens(1000, [{"type": "assistant", "isSidechain": True, "message": {"usage": big}}])
        self.assertEqual(self.run_hook("Stop"), {})
        self.tokens(400_000, [{"type": "system", "subtype": "compact_boundary"}])
        self.assertEqual(self.run_hook("Stop"), {})

    def test_missing_usage_warns_once(self):
        self.transcript.write_text('{"type": "assistant", "message": {}}\n')
        self.assertIn("not being watched", self.run_hook("Stop")["systemMessage"].replace("\n", " "))
        self.assertEqual(self.run_hook("Stop"), {})

    def test_waits_for_background_agents(self):
        self.write("app.txt", "two")
        running = [{"type": "subagent", "status": "running"}]
        self.assertEqual(self.run_hook("Stop", background_tasks=running), {})
        self.assertIn("reviewer", self.run_hook("Stop")["reason"])
        self.tokens(300_000)
        self.assertEqual(self.run_hook("Stop", background_tasks=running)["decision"], "block")

    def test_session_start_passes_on_status(self):
        self.write("app.txt", "two")
        output = self.run_hook("SessionStart", source="clear")
        text = output["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Later", text)
        self.assertIn("not approved", text)

    def test_kickoff_needs_no_review(self):
        self.write("docs/KICKOFF.md", "")
        self.write("app.txt", "two")
        self.assertEqual(self.run_hook("Stop"), {})
        self.assertIsNone(self.commit_decision())

    def test_kickoff_ignores_a_failed_project_check(self):
        self.write("docs/KICKOFF.md", "")
        self.check("guardian", "VERDICT: FAIL")
        self.assertIsNone(self.commit_decision())

    def test_hook_leaves_repository_untouched(self):
        self.write("app.txt", "two")
        before = self.git("count-objects")
        self.run_hook("Stop")
        self.assertEqual(self.git("count-objects"), before)
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "")

    def test_inactive_inside_another_repository(self):
        shutil.rmtree(self.root / ".git")
        subprocess.run(["git", "init", "-q"], cwd=self.root.parent, check=True)
        self.write("app.txt", "two")
        self.assertEqual(self.run_hook("Stop"), {})


class CodexTest(WorkflowTest):
    """Codex runs the same workflow with its own transcript format and without "ask"."""

    arguments = ("codex",)
    stopped = "deny"
    new_session = "/new"

    def tokens(self, count, extra=(), window=1_000_000):
        usage = {"last_token_usage": {"total_tokens": count}, "model_context_window": window}
        entries = [
            {"type": "response_item", "payload": {"type": "message", "role": "assistant"}},
            {"type": "event_msg", "payload": {"type": "token_count", "info": usage}},
            {"type": "event_msg", "payload": {"type": "token_count", "info": None}},
            *extra,
        ]
        self.transcript.write_text("".join(json.dumps(entry) + "\n" for entry in entries))

    def test_small_context_window_lowers_the_limit(self):
        self.tokens(199_999, window=250_000)
        self.assertEqual(self.run_hook("Stop"), {})
        self.tokens(200_000, window=250_000)
        output = self.run_hook("Stop")
        self.assertEqual(output["decision"], "block")
        self.assertIn("limit is 200,000", output["reason"])
        self.assertIn("/new", output["reason"])

    def test_token_count_ignores_subagents_and_resets_after_compaction(self):
        self.tokens(400_000, [{"type": "compacted", "payload": {}}])
        self.assertEqual(self.run_hook("Stop"), {})

    def test_missing_usage_warns_once(self):
        reply = {"type": "response_item", "payload": {"type": "message", "role": "assistant"}}
        self.transcript.write_text(json.dumps(reply) + "\n")
        self.assertIn("not being watched", self.run_hook("Stop")["systemMessage"])
        self.assertEqual(self.run_hook("Stop"), {})


class ConfigurationTest(unittest.TestCase):
    def test_every_role_is_set_up_for_both_tools(self):
        roles = {path.stem for path in (PROJECT / ".agents" / "roles").glob("*.md")}
        self.assertEqual(roles, {"builder", "reviewer", "guardian"})
        for folder, suffix in ((".claude", ".md"), (".codex", ".toml")):
            files = {path.stem: path for path in (PROJECT / folder / "agents").glob("*" + suffix)}
            self.assertLessEqual(roles, set(files), folder)  # A project may add its own agents.
            for role in roles:
                self.assertIn(f".agents/roles/{role}.md", files[role].read_text(), folder)

    def test_both_tools_run_the_hook_for_the_same_events(self):
        claude = json.loads((PROJECT / ".claude" / "settings.json").read_text())["hooks"]
        codex = json.loads((PROJECT / ".codex" / "hooks.json").read_text())["hooks"]
        self.assertEqual(set(claude), set(codex))


if __name__ == "__main__":
    unittest.main()
