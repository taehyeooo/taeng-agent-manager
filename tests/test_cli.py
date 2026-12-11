"""python -m unittest discover -s tests (from repo root)"""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from am import cli, review as R, state as S  # noqa: E402


def setUpModule():
    # 작업을 done으로 바꿀 때 GitHub에서 병합 시각을 읽는다(gh) — 테스트에서는 부르지 않는다
    gh = patch.object(R, "gh_json", return_value=None)
    gh.start()
    unittest.addModuleCleanup(gh.stop)

# 이 기기의 실제 사용자 설정(~/.config/agent-manager/guard.json, auto_gates)이 결과를 바꾸지 않게
S.USER_GUARD_FILE = Path(tempfile.mkdtemp()) / "agent-manager" / "guard.json"


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def am(self, *args):
        out = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                cli.main(["--root", self.root, *args])
            except SystemExit as e:
                code = e.code or 0
        return code, out.getvalue()

    def test_new_and_list(self):
        self.assertEqual(self.am("new", "todo-app", "--idea", "할 일 앱")[0], 0)
        code, out = self.am("list")
        self.assertIn("todo-app", out)
        self.assertIn("planning", out)

    def test_task_set_branch_uses_review_rule(self):
        """T24: --branch는 am review score와 같은 규칙 — `타입/#이슈-설명`은 받고 refspec을 깨는 이름은 거절."""
        self.am("new", "app1", "--idea", "x")
        self.am("task", "add", "app1", "작업", "--agent", "codex")
        self.assertEqual(self.am("task", "set", "app1", "T1", "--branch", "chore/#631-review-risk")[0], 0)
        self.assertEqual(S.load("app1", self.root)["tasks"][0]["branch"], "chore/#631-review-risk")
        for bad in ("a:b", "a b", "-x", "a..b", "feat/a.lock"):
            with self.subTest(bad=bad):
                code, out = self.am("task", "set", "app1", "T1", f"--branch={bad}")
                self.assertEqual(code, 2, out)
                self.assertIn("브랜치 이름", out)
        self.assertEqual(S.load("app1", self.root)["tasks"][0]["branch"], "chore/#631-review-risk")

    def test_bad_slug_and_duplicate(self):
        self.assertEqual(self.am("new", "Bad Slug", "--idea", "x")[0], 2)
        self.am("new", "app1", "--idea", "x")
        self.assertEqual(self.am("new", "app1", "--idea", "x")[0], 2)

    def test_phase_gate_requires_approval(self):
        self.am("new", "app1", "--idea", "x")
        code, out = self.am("phase", "app1", "spec_ready")
        self.assertEqual(code, 2)
        self.assertIn("spec", out)
        self.am("approve", "app1", "spec", "--note", "사용자 확정")
        self.assertEqual(self.am("phase", "app1", "spec_ready")[0], 0)
        # repo_ready needs both approval and a recorded repo
        self.assertEqual(self.am("phase", "app1", "repo_ready")[0], 2)
        self.am("approve", "app1", "repo_create")
        self.assertEqual(self.am("phase", "app1", "repo_ready")[0], 2)
        self.am("set", "app1", "--repo", "owner/app1")
        self.assertEqual(self.am("phase", "app1", "repo_ready")[0], 0)

    def test_repo_ready_accepts_approval_for_that_repo_only(self):
        self.am("new", "app1", "--idea", "x")
        self.am("approve", "app1", "spec")
        self.am("phase", "app1", "spec_ready")
        self.am("set", "app1", "--repo", "Owner/App1")
        self.am("approve", "app1", "repo_create", "--ref", "owner/other")
        self.assertEqual(self.am("phase", "app1", "repo_ready")[0], 2)  # 다른 저장소 승인
        self.am("approve", "app1", "repo_create", "--ref", "owner/app1")
        self.assertEqual(self.am("phase", "app1", "repo_ready")[0], 0)

    def test_require_with_ref(self):
        self.am("new", "app1", "--idea", "x")
        self.assertEqual(self.am("require", "app1", "merge_main", "--ref", "PR#1")[0], 1)
        self.am("approve", "app1", "merge_main", "--ref", "PR#1")
        self.assertEqual(self.am("require", "app1", "merge_main", "--ref", "PR#1")[0], 0)
        self.assertEqual(self.am("require", "app1", "merge_main", "--ref", "PR#2")[0], 1)

    def test_tasks_and_next_action(self):
        self.am("new", "app1", "--idea", "x")
        self.am("task", "add", "app1", "로그인 API", "--agent", "codex")
        self.am("task", "set", "app1", "T1", "--status", "dispatched", "--dispatch", "d_1")
        p = S.load("app1", self.root)
        p["phase"] = "developing"
        self.assertIn("d_1", S.next_action(p))
        self.assertEqual(self.am("task", "set", "app1", "T9", "--status", "done")[0], 2)
        code, out = self.am("status", "app1")
        self.assertIn("[dispatched", out)

    def test_state_is_utf8_json_and_local_paths_separate(self):
        self.am("new", "app1", "--idea", "한글 아이디어")
        self.am("set", "app1", "--local-path", self.root)
        raw = (Path(self.root) / "projects/app1/project.json").read_text(encoding="utf-8")
        self.assertIn("한글 아이디어", raw)
        self.assertNotIn(self.root.replace("\\", "\\\\"), raw)  # machine path not in shared state
        self.assertIn("app1", json.loads((Path(self.root) / ".am/local.json").read_text(encoding="utf-8"))["paths"])

    def test_restore_dry_run(self):
        self.am("new", "app1", "--idea", "x")
        self.am("set", "app1", "--repo", "owner/app1")
        self.assertEqual(self.am("restore")[0], 1)  # no workspace yet
        code, out = self.am("restore", "--workspace", self.root)
        self.assertEqual(code, 0)
        self.assertIn("gh repo clone owner/app1", out)
        self.assertIn("--apply", out)

    # --- am redact: 이미 기록된 개인정보 글자 가리기
    SECRET = "someone@example.com"

    def _redact_fixture(self):
        self.am("new", "app1", "--idea", "x")
        self.am("task", "add", "app1", f"{self.SECRET} 계정 연동", "--agent", "codex")
        self.am("task", "set", "app1", "T1", "--note", f"연락: {self.SECRET}")
        self.am("approve", "app1", "credentials", "--ref", f"login:{self.SECRET}", "--note", f"{self.SECRET} 승인")
        self.am("approve", "app1", "merge_main", "--ref", "PR#3")
        self.am("request", "app1", "push", "--cmd", f"git push {self.SECRET}", "--impact", "x", "--risk", "y")
        return S.project_file("app1", self.root)

    def test_redact_masks_titles_events_and_approval_refs(self):
        f = self._redact_fixture()
        self.assertIn(self.SECRET, f.read_text(encoding="utf-8"))
        code, out = self.am("redact", "app1", self.SECRET)
        self.assertEqual(code, 0, out)
        self.assertNotIn(self.SECRET, out)
        text = f.read_text(encoding="utf-8")
        self.assertNotIn(self.SECRET, text)
        p = S.load("app1", self.root)
        self.assertEqual(p["tasks"][0]["title"], "[가림] 계정 연동")
        self.assertEqual(p["tasks"][0]["note"], "연락: [가림]")
        cred = next(a for a in p["approvals"] if a["gate"] == "credentials")
        self.assertEqual((cred["ref"], cred["note"]), ("login:[가림]", "[가림] 승인"))
        self.assertTrue(any("[가림]" in h["event"] for h in p["history"]))
        self.assertEqual(p["history"][-1]["event"], "개인정보 가림: 8곳")
        # 구조 값(slug·gate·작업 id 등)은 그대로, 다른 승인 검사도 그대로
        self.assertEqual((p["slug"], p["tasks"][0]["id"]), ("app1", "T1"))
        self.assertEqual(self.am("require", "app1", "merge_main", "--ref", "PR#3")[0], 0)
        # 가린 ref는 과거 기록일 뿐 — 원래 ref도, 가림 표시도 승인으로 넓어지지 않는다
        self.assertFalse(S.has_approval(p, "credentials", f"login:{self.SECRET}"))
        self.assertFalse(S.has_approval(p, "credentials", "login:other@example.com"))
        self.assertFalse(S.has_approval(p, "credentials"))

    def test_redact_custom_mask(self):
        self._redact_fixture()
        self.assertEqual(self.am("redact", "app1", self.SECRET, "--mask", "***")[0], 0)
        self.assertEqual(S.load("app1", self.root)["tasks"][0]["title"], "*** 계정 연동")

    def test_redact_dry_run_writes_nothing_and_prints_paths_only(self):
        f = self._redact_fixture()
        before = f.read_bytes()
        code, out = self.am("redact", "app1", self.SECRET, "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertEqual(f.read_bytes(), before)
        self.assertNotIn(self.SECRET, out)
        self.assertNotIn("example", out)
        self.assertIn("8곳", out)
        self.assertIn("$.tasks[0].title", out)
        self.assertIn("$.approvals[0].ref", out)

    def test_redact_rejects_short_needle(self):
        f = self._redact_fixture()
        before = f.read_bytes()
        code, out = self.am("redact", "app1", "abc")
        self.assertEqual(code, 2)
        self.assertIn("4자", out)
        self.assertEqual(f.read_bytes(), before)

    def test_redact_rejects_mask_that_keeps_the_needle(self):
        f = self._redact_fixture()
        before = f.read_bytes()
        code, out = self.am("redact", "app1", self.SECRET, "--mask", f"<{self.SECRET}>")
        self.assertEqual(code, 2)
        self.assertNotIn(self.SECRET, out)
        self.assertEqual(f.read_bytes(), before)

    def test_redact_zero_matches_writes_nothing(self):
        f = self._redact_fixture()
        before = f.read_bytes()
        code, out = self.am("redact", "app1", "nobody@nowhere.test")
        self.assertEqual(code, 0)
        self.assertIn("0곳", out)
        self.assertNotIn("nowhere", out)
        self.assertEqual(f.read_bytes(), before)

    def test_redact_keeps_structural_values(self):
        self.am("new", "app1", "--idea", "x")
        self.am("task", "add", "app1", "codex 작업", "--agent", "codex")
        code, out = self.am("redact", "app1", "codex")
        self.assertEqual(code, 0, out)
        p = S.load("app1", self.root)
        self.assertEqual(p["tasks"][0]["agent"], "codex")  # 구조 값은 가리지 않는다
        self.assertEqual(p["tasks"][0]["title"], "[가림] 작업")
        self.assertIn("구조 값", out)

    def test_redact_cannot_turn_a_ref_into_blanket_branch_approval(self):
        self.am("new", "app1", "--idea", "x")
        self.am("approve", "app1", "push", "--ref", "work-someone")
        code, out = self.am("redact", "app1", "someone", "--mask", "branches")
        self.assertEqual(code, 2)
        self.assertFalse(S.has_approval(S.load("app1", self.root), "push", "feat/x"))


class HookCommandTest(unittest.TestCase):
    def test_install_updates_in_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '.claude/settings.json'
            path.parent.mkdir()
            cfg = {'permissions': {'allow': ['Read']}, **cli.guard_settings(), 'other': True}
            hooks = cfg['hooks']['PreToolUse'][0]['hooks']
            hooks[0]['command'] = 'python /old/am/guard.py claude'
            hooks.append({'type': 'command', 'command': 'echo other'})
            path.write_text(json.dumps(cfg), encoding='utf-8')
            self.assertEqual(cli.install_guard(tmp)[1], 'updated')
            updated = json.loads(path.read_text(encoding='utf-8'))
            hooks[0]['command'] = cli.HOOK_CMD.format(agent='claude')
            self.assertEqual(updated, cfg)
            self.assertEqual(list(updated), list(cfg))
            before = path.read_bytes()
            self.assertEqual(cli.install_guard(tmp)[1], 'current')
            self.assertEqual(path.read_bytes(), before)

    def test_repo_hook_matches_current_command(self):
        cfg = json.loads((Path(__file__).resolve().parent.parent / '.claude/settings.json').read_text(encoding='utf-8'))
        hooks = [h for entry in cfg['hooks']['PreToolUse'] for h in entry['hooks']
                 if 'am/guard.py' in h.get('command', '')]
        self.assertEqual([h['command'] for h in hooks], [cli.HOOK_CMD.format(agent='claude')])

    def test_repo_allows_bash_without_prompt(self):
        # 사용자 지시(2026-11-20): 이 레포에서는 Bash 확인 창을 띄우지 않는다. 가드 훅은 그대로 먼저 돈다.
        cfg = json.loads((Path(__file__).resolve().parent.parent / '.claude/settings.json').read_text(encoding='utf-8'))
        self.assertIn('Bash', cfg['permissions']['allow'])

    def test_install_refreshes_matcher_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '.claude/settings.json'
            path.parent.mkdir()
            guard = {'type': 'command', 'command': 'python /old/am/guard.py claude'}
            other = {'type': 'command', 'command': 'echo other'}
            cfg = {'permissions': {}, 'hooks': {'PreToolUse': [
                {'matcher': 'Bash', 'hooks': [dict(guard), dict(guard)]},
                {'matcher': 'Write', 'hooks': [dict(guard), other]},
            ]}, 'other': True}
            path.write_text(json.dumps(cfg), encoding='utf-8')
            self.assertEqual(cli.install_guard(tmp)[1], 'updated')
            updated = json.loads(path.read_text(encoding='utf-8'))
            entries = updated['hooks']['PreToolUse']
            self.assertEqual(entries[0]['matcher'], cli.HOOK_MATCHER)
            self.assertEqual(entries[1], {'matcher': 'Write', 'hooks': [other]})
            self.assertEqual(sum('am/guard.py' in h.get('command', '') for e in entries for h in e['hooks']), 1)
            self.assertEqual(list(updated), list(cfg))
            self.assertEqual(cli.install_guard(tmp)[1], 'current')

    def test_probe_preserves_stdin_and_rejects_old_python(self):
        import os
        import shutil
        import subprocess
        shell = shutil.which('sh')
        if os.name == 'nt' or not shell:
            self.skipTest('POSIX shell executable/symlink fixture; Windows execution not covered here')
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            pointer = home / '.config/agent-manager/home'
            pointer.parent.mkdir(parents=True)
            pointer.write_text(tmp, encoding='utf-8')
            (home / 'am').mkdir()
            payload = '{"tool_name":"Bash","tool_input":{"command":"git push origin main"}}'
            (home / 'am/guard.py').write_text(
                'import sys; sys.exit(2 if sys.stdin.read() else 0)', encoding='utf-8')
            (home / 'cat').symlink_to(shutil.which('cat'))
            shim = home / 'python3'
            # This shim reads all probe input before forwarding to real Python.
            shim.write_text('#!/bin/sh\nif [ "$1" = -c ]; then while IFS= read -r x; do :; done; fi\n'
                            + 'exec "' + sys.executable + '" "$@"\n', encoding='utf-8')
            shim.chmod(0o755)
            def run():
                return subprocess.run([shell, '-c', cli.HOOK_CMD.format(agent='claude')],
                                      env=dict(os.environ, HOME=tmp, PATH=tmp),
                                      input=payload + '\n', capture_output=True, text=True)
            self.assertEqual(run().returncode, 2)
            shim.write_text('#!/bin/sh\nif [ "$1" = -c ]; then case "$2" in *version_info*) exit 1;; *) exit 0;; esac; fi\nexit 0\n', encoding='utf-8')
            self.assertEqual(run().returncode, 2)
            (home / 'python').symlink_to(sys.executable)
            self.assertEqual(run().returncode, 2)
            self.assertEqual(run().stderr, '')

    def test_hook_python_selection(self):
        import os
        import shutil
        import subprocess
        shell = shutil.which('sh')
        if os.name == 'nt' or not shell:
            self.skipTest('POSIX executable/symlink fixture; Windows interpreter fallback is not exercised')
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            pointer = home / '.config/agent-manager/home'
            pointer.parent.mkdir(parents=True)
            pointer.write_text(tmp, encoding='utf-8')
            (home / 'am').mkdir()
            (home / 'am/guard.py').write_text('import sys; sys.exit(2)', encoding='utf-8')
            (home / 'cat').symlink_to(shutil.which('cat'))
            env = dict(os.environ, HOME=tmp, PATH=tmp)
            def run():
                return subprocess.run([shell, '-c', cli.HOOK_CMD.format(agent='claude')],
                                      env=env, capture_output=True, text=True)
            self.assertEqual(run().returncode, 2)
            self.assertIn('Python', run().stderr)
            py3 = home / 'python3'
            py3.symlink_to(sys.executable)
            self.assertEqual(run().returncode, 2)
            self.assertEqual(run().stderr, '')
            py3.unlink()
            py3.write_text('#!/bin/sh\nexit 127\n', encoding='utf-8')
            py3.chmod(0o755)
            (home / 'python').symlink_to(sys.executable)
            self.assertEqual(run().returncode, 2)
            self.assertEqual(run().stderr, '')
            (home / 'python').unlink()
            self.assertEqual(run().returncode, 2)
            pointer.unlink()
            # 가드 위치 기록(home)이 없으면 조용히 통과하지 않는다 — 지우는 것만으로 가드가 꺼지지 않게
            self.assertEqual(run().returncode, 2)
            self.assertIn('am setup', run().stderr)

    def test_hook_without_pointer_blocks_all_but_first_setup_and_never_runs_a_local_guard(self):
        import os
        import shutil
        import subprocess
        shell = shutil.which('sh')
        if os.name == 'nt' or not shell:
            self.skipTest('POSIX shell fixture')
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home, mgr, project = base / 'home', base / 'mgr', base / 'project'
            for d in (home, mgr, project):
                d.mkdir()
            for repo in (mgr, project):
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            (mgr / 'am').mkdir()
            (mgr / 'am/cli.py').write_text('', encoding='utf-8')
            (mgr / 'sub').mkdir()
            # 위조 가드: 실행되면 표시를 남기고 모두 허용 — home이 없을 때 지금 폴더의 가드는 절대 실행하지 않는다
            ran = base / 'forged-guard-ran'
            for repo in (mgr, project):
                (repo / 'am').mkdir(exist_ok=True)
                (repo / 'am/guard.py').write_text(f'open({str(ran)!r}, "w").write("x")', encoding='utf-8')
            env = dict(os.environ, HOME=str(home))
            def run(cwd, command, tool='Bash', spaced=False):
                sep = ': ' if spaced else ':'
                payload = '{"tool_name"' + sep + json.dumps(tool) + ',"tool_input"' + sep + '{"command"' + sep \
                    + json.dumps(command) + '},"cwd"' + sep + json.dumps(str(cwd)) + '}'
                return subprocess.run([shell, '-c', cli.HOOK_CMD.format(agent='claude')], cwd=cwd, env=env,
                                      input=payload, capture_output=True, text=True, encoding='utf-8')
            # 통과: 매니저 레포 루트에서 정확히 `python -m am setup` / `python3 -m am setup` (JSON 공백 형식 무관)
            for command, spaced in (('python -m am setup', False), ('python3 -m am setup', True)):
                with self.subTest(allowed=command, spaced=spaced):
                    self.assertEqual(run(mgr, command, spaced=spaced).returncode, 0)
            # 그 밖은 모두 막고 setup 안내
            cases = [(mgr, 'ls'), (mgr, 'python -m am setup --install ../project'), (mgr, 'python -m am setup && rm -rf ~'),
                     (mgr, 'python -m am setup" && rm -rf ~ && echo "'), (mgr, 'python -m am setup\nrm -rf ~'),
                     (mgr, 'python -m am setup; true'), (mgr, ' python -m am setup'),
                     (mgr / 'sub', 'python -m am setup'), (project, 'python -m am setup'), (base, 'python -m am setup')]
            for cwd, command in cases:
                with self.subTest(cwd=cwd.name, command=command):
                    r = run(cwd, command)
                    self.assertEqual(r.returncode, 2)
                    self.assertIn('am setup', r.stderr)
            with self.subTest(tool='Write'):
                self.assertEqual(run(mgr, 'python -m am setup', tool='Write').returncode, 2)
            self.assertFalse(ran.exists(), '위조 가드가 실행됨')


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


class ReviewCliTest(unittest.TestCase):
    """T19: am review score·log·flag·calibrate와 am status의 관찰 기간."""
    am = CliTest.am
    tearDown = CliTest.tearDown

    def setUp(self):
        CliTest.setUp(self)
        base = Path(self.root)
        self.origin, self.repo = base / "origin.git", base / "repo"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True, capture_output=True)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.repo)], check=True, capture_output=True)
        _git(self.repo, "checkout", "-q", "-b", "main")
        (self.repo / "README.md").write_text("hi\n", encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "init")
        _git(self.repo, "push", "-q", "-u", "origin", "main")
        _git(self.repo, "checkout", "-q", "-b", "feat/a")
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "a.md").write_text("doc\n", encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "docs")
        _git(self.repo, "push", "-q", "origin", "feat/a")
        _git(self.repo, "checkout", "-q", "main")
        self.am("new", "app", "--idea", "x")
        self.am("set", "app", "--repo", "me/app", "--local-path", str(self.repo))
        self.am("task", "add", "app", "문서", "--agent", "codex")
        # GitHub의 PR 정보(gh pr view) — 기본은 PR #5가 feat/a의 지금 head, main 대상
        self.pr_info = {"headRefName": "feat/a", "headRefOid": _git(self.repo, "rev-parse", "feat/a"), "baseRefName": "main"}
        self.gh_calls = []
        gh = patch.object(R, "gh_json", side_effect=lambda args, cwd=None: self.gh_calls.append(args) or (
            dict(self.pr_info) if self.pr_info and "headRefOid" in ",".join(args) else None))
        gh.start()
        self.addCleanup(gh.stop)

    def test_score_checks_the_pr_head(self):
        """지적 1: 판정은 PR의 실제 head에 묶는다 — --pr 오타·올리지 않은 커밋·main이 아닌 대상이면 기록하지 않는다."""
        head = self.pr_info["headRefOid"]
        self.am("task", "set", "app", "T1", "--branch", "feat/a", "--pr", "5")
        cases = (({"headRefName": "feat/other"}, "브랜치"), ({"headRefOid": "9" * 40}, "head 커밋"),
                 ({"baseRefName": "develop"}, "main"))
        for change, word in cases:
            with self.subTest(change=change):
                self.pr_info = {"headRefName": "feat/a", "headRefOid": head, "baseRefName": "main", **change}
                code, out = self.am("review", "score", "app", "T1")
                self.assertEqual(code, 2, out)
                self.assertIn(word, out)
                self.assertNotIn("review_verdict", S.load("app", self.root)["tasks"][0])
        self.pr_info = None  # gh가 실패(읽지 못함)
        self.assertEqual(self.am("review", "score", "app", "T1")[0], 2)
        self.assertNotIn("review_verdict", S.load("app", self.root)["tasks"][0])
        self.assertEqual(self.gh_calls[-1][:3], ["pr", "view", "5"])
        self.assertIn("me/app", self.gh_calls[-1])
        # 올리지 않은 커밋: 로컬 브랜치가 GitHub보다 앞서면 판정하지 않는다
        self.pr_info = {"headRefName": "feat/a", "headRefOid": head, "baseRefName": "main"}
        _git(self.repo, "checkout", "-q", "feat/a")
        _git(self.repo, "commit", "-q", "--allow-empty", "-m", "not pushed")
        _git(self.repo, "checkout", "-q", "main")
        code, out = self.am("review", "score", "app", "T1")
        self.assertEqual(code, 2, out)
        self.assertIn("올리지 않은 커밋", out)
        self.assertNotIn("review_verdict", S.load("app", self.root)["tasks"][0])
        # GitHub에 없는 브랜치
        self.am("task", "set", "app", "T1", "--branch", "feat/never-pushed")
        self.assertEqual(self.am("review", "score", "app", "T1")[0], 2)

    def test_score_without_pr_records_no_pr(self):
        self.am("task", "set", "app", "T1", "--branch", "feat/a")
        code, out = self.am("review", "score", "app", "T1")
        self.assertEqual(code, 0, out)
        self.assertIn("PR 번호 없음", out)
        self.assertIsNone(S.load("app", self.root)["tasks"][0]["review_verdict"]["pr"])
        self.assertEqual(self.gh_calls, [])

    def test_score_records_verdict_and_has_no_score_argument(self):
        code, out = self.am("review", "score", "app", "T1")
        self.assertEqual(code, 2, out)  # 브랜치가 없으면 오류
        self.assertIn("브랜치", out)
        self.am("task", "set", "app", "T1", "--branch", "feat/a", "--pr", "5")
        code, out = self.am("review", "score", "app", "T1")
        self.assertEqual(code, 0, out)
        self.assertIn("green", out)
        # T22 8: 위험 점수만으로는 자동 병합하지 않으므로 병합 명령을 안내하지 않는다(검증 판정 뒤에만 — record 테스트)
        printed = f"gh pr merge 5 -R me/app --match-head-commit {self.pr_info['headRefOid']}"
        self.assertNotIn("gh pr merge", out)
        self.assertNotIn("자동 병합 명령", out)
        from am import guard as G
        f = [x for x in G._analyze_gh(printed.split()[1:], printed, self.repo) if x.get("gate") == "merge_main"][0]
        self.assertEqual((f["match_head"], f.get("repo"), f.get("ref")), (self.pr_info["headRefOid"], "me/app", "PR#5"))
        v = S.load("app", self.root)["tasks"][0]["review_verdict"]
        self.assertEqual((v["grade"], v["score"], v["kind"], v["source"], v["pr"]), ("green", 5, "docs", "risk-only", "PR#5"))
        self.assertEqual(v["head_sha"], _git(self.repo, "rev-parse", "feat/a"))
        self.assertEqual(v["base_sha"], _git(self.repo, "rev-parse", "origin/main"))
        self.assertTrue(v["at"])
        for extra in (["--score", "0"], ["--grade", "green"], ["0"]):
            with self.subTest(extra=extra):
                self.assertEqual(self.am("review", "score", "app", "T1", *extra)[0], 2)
        options = {o for a in cli.build_parser()._subparsers._group_actions[0].choices["review"]
                   ._subparsers._group_actions[0].choices["score"]._actions for o in a.option_strings}
        self.assertEqual(options, {"-h", "--help"})
        self.assertIn("🟢", self.am("report", "app")[1])

    def test_log_flag_calibrate(self):
        self.am("task", "set", "app", "T1", "--branch", "feat/a", "--pr", "5")
        self.am("review", "score", "app", "T1")
        code, out = self.am("review", "flag", "app", "--ref", "PR#5", "--note", "문서인데 설정이 바뀜")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.am("review", "flag", "app", "--ref", "PR#9", "--note", "x")[0], 2)
        code, out = self.am("review", "log")
        self.assertEqual(code, 0)
        for part in ("| app | T1 | PR#5 | 🟢 | 5 | docs | 아니오 | 문서인데 설정이 바뀜 |", "관찰 기간 0/10"):
            self.assertIn(part, out)
        self.assertIn("PR#5", self.am("review", "log", "--slug", "app")[1])
        _git(self.repo, "merge", "-q", "--no-ff", "feat/a", "-m", "Merge pull request #5 from me/feat/a")
        _git(self.repo, "push", "-q", "origin", "main")
        for args in (["app"], ["--path", str(self.repo), "--name", "me/app", "--last", "5"]):
            with self.subTest(args=args):
                code, out = self.am("review", "calibrate", *args)
                self.assertEqual(code, 0, out)
                for part in ("표 1", "표 2", "표 3", "| me/app | 1 | 1 | 0 | 0 | 0% | 0 |"):
                    self.assertIn(part, out)
        self.assertEqual(self.am("review", "calibrate")[0], 2)
        self.assertEqual(self.am("review", "calibrate", "app", "--path", str(self.repo))[0], 2)

    # ---- T21 2단계: am review record·show, am task round ----
    BY = "claude:ctx_beef01"

    def write_review(self, head=None, findings=(), grades=None, name="review.json", where=None, **over):
        doc = {"version": 1, "pr": 5, "head_sha": head or self.pr_info["headRefOid"], "reviewer": self.BY,
               "intent": "문서 a.md를 더한다", "architecture": "코드 구조 변화 없음",
               "assessments": {k: {"grade": (grades or {}).get(k, "green"), "reason": f"{k} 이유"}
                               for k in ("intent", "architecture", "tests")},
               "findings": list(findings), "dropped": 0}
        doc.update(over)
        f = Path(where or self.repo) / ".am-review" / name  # T22 7: 프로젝트 레포(또는 그 작업 폴더)의 .am-review/ 아래만
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        return f

    def record(self, f, head=None, by=None, tests="pass", security="pass", *extra):
        return self.am("review", "record", "app", "T1", "--review-json", str(f), "--by", by or self.BY,
                       "--head", head or self.pr_info["headRefOid"], "--tests", tests, "--security", security, *extra)

    HIGH = {"severity": "높음", "lens": "정확성", "location": "src/y.py:9", "summary": "널 참조", "scenario": "빈 목록"}

    def state_bytes(self):
        return S.project_file("app", self.root).read_bytes()

    def test_record_prints_merge_command_only_after_review_verdict(self):
        """T22 8: 병합 명령은 검증 판정(🟢/🟠, 검증 통과) 뒤에만 — 가드가 자동 병합으로 인정하는 형태 그대로."""
        self.ready()
        code, out = self.record(self.write_review())
        self.assertEqual(code, 0, out)
        printed = f"gh pr merge 5 -R me/app --match-head-commit {self.pr_info['headRefOid']}"
        self.assertIn(printed, out)
        from am import guard as G
        f = [x for x in G._analyze_gh(printed.split()[1:], printed, self.repo) if x.get("gate") == "merge_main"][0]
        self.assertEqual((f["match_head"], f.get("repo"), f.get("ref")), (self.pr_info["headRefOid"], "me/app", "PR#5"))
        code, out = self.record(self.write_review(findings=[self.HIGH], name="red.json"))
        self.assertEqual(code, 0, out)
        self.assertNotIn("gh pr merge", out)

    def test_score_keeps_review_verdict_on_same_head(self):
        """T22 1: 같은 head면 am review score가 검증 판정을 덮어쓰지 않는다 — head가 바뀌면 새 판정, 예전 것은 무효 표시."""
        self.ready()
        self.assertEqual(self.record(self.write_review(findings=[self.HIGH]))[0], 0)
        code, out = self.am("review", "score", "app", "T1")
        self.assertEqual(code, 0, out)
        self.assertIn("그대로 둡니다", out)
        t = S.load("app", self.root)["tasks"][0]
        self.assertEqual((t["review_verdict"]["source"], t["review_verdict"]["red_cause"]), ("review", "review"))
        self.assertEqual(self.am("review", "show", "app", "T1")[0], 0)
        code, out = self.am("task", "verify", "app", "T1", "--by", self.BY, "--tests", "pass", "--review", "pass",
                            "--security", "pass")
        self.assertEqual(code, 2, out)  # 검증 내용 🔴 거절이 풀리지 않는다
        old = self.pr_info["headRefOid"]
        self.push_branch({"docs/b.md": "b\n"})
        code, out = self.am("review", "score", "app", "T1")
        self.assertEqual(code, 0, out)
        self.assertIn("무효", out)
        v = S.load("app", self.root)["tasks"][0]["review_verdict"]
        self.assertEqual((v["source"], v["head_sha"]), ("risk-only", self.pr_info["headRefOid"]))
        self.assertEqual((v["superseded_review"]["invalid"], v["superseded_review"]["head_sha"]), (True, old))

    def test_score_supersedes_review_verdict_when_main_rules_make_it_worse(self):
        """T22 수정 1: 같은 head라도 main에 규칙(CLAUDE.md 불러오기)이 더해져 위험 점수가 🔴로 나빠지면 🟢 검증 판정은 무효 — 사람 병합."""
        self.ready()
        self.assertEqual(self.record(self.write_review())[0], 0)
        self.assertEqual(S.load("app", self.root)["tasks"][0]["review_verdict"]["grade"], "green")
        _git(self.repo, "checkout", "-q", "main")
        (self.repo / "CLAUDE.md").write_text("@docs/a.md\n", encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "rules")
        _git(self.repo, "push", "-q", "origin", "main")
        code, out = self.am("review", "score", "app", "T1")
        self.assertEqual(code, 0, out)
        self.assertIn("더 나빠짐", out)
        v = S.load("app", self.root)["tasks"][0]["review_verdict"]
        self.assertEqual((v["source"], v["grade"], v["head_sha"]), ("risk-only", "red", self.pr_info["headRefOid"]))
        self.assertEqual((v["superseded_review"]["grade"], v["superseded_review"]["invalid"]), ("green", True))

    def test_record_dry_run_green_prints_no_merge_command(self):
        """T22 수정 6: --dry-run이 🟢/🟠이면 기록하지 않은 판정이라 병합 명령을 출력하지 않고 '기록 후 안내'만."""
        self.ready()
        before = self.state_bytes()
        code, out = self.record(self.write_review(), None, None, "pass", "pass", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("리뷰 판정 T1: 🟢 green", out)
        self.assertIn("기록 후 안내", out)
        self.assertNotIn("gh pr merge", out)
        self.assertEqual(self.state_bytes(), before)

    def test_record_dry_run_writes_nothing(self):
        """T22 4: --dry-run은 모든 검사와 판정 계산을 하고 결과만 출력 — 상태 파일·복사본에 아무것도 쓰지 않는다."""
        self.ready()
        before = self.state_bytes()
        code, out = self.record(self.write_review(findings=[self.HIGH]), None, None, "fail", "pass", "--dry-run")
        self.assertEqual(code, 0, out)
        for part in ("미리 보기", "리뷰 판정 T1: 🔴 red", "검증 기록: tests=fail review=fail"):
            self.assertIn(part, out)
        self.assertEqual(self.state_bytes(), before)
        self.assertFalse((Path(self.root) / "projects/app/reviews").exists())
        # 검사는 그대로 한다 — 어긋나면 미리 보기도 거절
        code, out = self.record(self.write_review(pr=6, name="bad.json"), None, None, "pass", "pass", "--dry-run")
        self.assertEqual(code, 2, out)
        self.assertEqual(self.state_bytes(), before)

    def test_record_review_json_must_be_under_repo_am_review(self):
        """T22 7: --review-json은 그 프로젝트 레포(또는 그 레포의 git worktree)의 .am-review/ 아래 파일만."""
        self.ready()
        outside = self.write_review(where=self.root)  # 매니저 상태 폴더 — 프로젝트 레포 밖
        loose = self.repo / "review.json"  # 레포 안이지만 .am-review 밖
        loose.write_bytes(outside.read_bytes())
        other = Path(self.root) / "other"
        subprocess.run(["git", "init", "-q", str(other)], check=True, capture_output=True)
        elsewhere = self.write_review(where=other)  # 다른 레포의 .am-review
        for f in (outside, loose, elsewhere, self.repo / ".am-review" / "none.json"):
            with self.subTest(f=str(f)):
                code, out = self.record(f)
                self.assertEqual(code, 2, out)
                self.assertNotIn("review_verdict", S.load("app", self.root)["tasks"][0])
        self.assertIn(".am-review", self.record(outside)[1])
        # 검증 워커 작업 폴더(같은 레포의 git worktree)는 받는다
        wt = Path(self.root) / "wt"
        _git(self.repo, "worktree", "add", "-q", "--detach", str(wt), "origin/feat/a")
        code, out = self.record(self.write_review(where=wt))
        self.assertEqual(code, 0, out)
        # .am-review 안의 링크가 밖을 가리키면 거절
        link = self.repo / ".am-review" / "link.json"
        link.parent.mkdir(exist_ok=True)
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError) as e:
            self.skipTest(f"이 기기에서 심볼릭 링크를 만들 수 없음: {e}")
        code, out = self.record(link)
        self.assertEqual(code, 2, out)
        self.assertIn(".am-review", out)

    def test_record_skip_and_same_result_do_not_count_rounds(self):
        """T22 5: skip만으로 pass가 아닌 경우·같은 head에 같은 결과를 다시 기록한 경우는 수정 루프를 더하지 않는다."""
        self.ready()
        f = self.write_review()
        rounds = lambda: S.load("app", self.root)["tasks"][0].get("fix_rounds", 0)  # noqa: E731
        self.assertEqual(self.record(f, None, None, "skip")[0], 0)
        self.assertEqual(rounds(), 0)
        self.assertFalse(S.verified(S.load("app", self.root)["tasks"][0]))
        self.assertEqual(self.record(f, None, None, "fail")[0], 0)
        self.assertEqual(rounds(), 1)
        self.assertEqual(self.record(f, None, None, "fail")[0], 0)
        self.assertEqual(rounds(), 1)  # 같은 head·같은 결과
        self.push_branch({"docs/b.md": "b\n"})
        self.assertEqual(self.record(self.write_review(name="2.json"), None, None, "fail")[0], 0)
        self.assertEqual(rounds(), 2)  # 새 커밋에서 다시 실패

    def test_record_failure_after_verdict_leaves_nothing(self):
        """T21 검증에서 빠진 테스트: 판정을 메모리에 남긴 뒤 검증 기록이 실패해도 상태 파일·복사본에 부분 기록이 없다."""
        self.ready()
        before = self.state_bytes()
        with patch.object(S, "verify_task", side_effect=S.StateError("검증 기록 실패")):
            code, out = self.record(self.write_review())
        self.assertEqual(code, 2, out)
        self.assertIn("검증 기록 실패", out)
        self.assertEqual(self.state_bytes(), before)
        self.assertFalse((Path(self.root) / "projects/app/reviews").exists())

    def test_record_front_rejections(self):
        """T21 검증에서 빠진 테스트: 병합된 작업·브랜치/PR 없음·로컬 레포 없음은 review.json을 보기 전에 거절."""
        self.ready()
        f = self.write_review()
        before = self.state_bytes()
        p = S.load("app", self.root)
        p["tasks"][0]["pr"] = None
        S.save(p, self.root)
        code, out = self.record(f)
        self.assertEqual(code, 2, out)
        self.assertIn("PR 번호", out)
        p["tasks"][0]["pr"] = "5"
        p["tasks"][0]["status"] = "done"
        S.save(p, self.root)
        code, out = self.record(f)
        self.assertEqual(code, 2, out)
        self.assertIn("병합된", out)
        p["tasks"][0]["status"] = "dispatched"
        S.save(p, self.root)
        cfg = S.load_local(self.root)
        cfg["paths"]["app"] = str(Path(self.root) / "gone")
        S.save_local(cfg, self.root)
        code, out = self.record(f)
        self.assertEqual(code, 2, out)
        self.assertIn("로컬 레포", out)
        t = S.load("app", self.root)["tasks"][0]
        self.assertNotIn("review_verdict", t)
        self.assertNotIn("verification", t)
        self.assertNotEqual(before, b"")

    def ready(self):
        self.am("task", "set", "app", "T1", "--branch", "feat/a", "--pr", "5", "--dispatch", "ctx_1111")
        p = S.load("app", self.root)
        p["phase"] = "developing"  # am status '다음:' 줄을 보려고 (단계 승인은 이 테스트의 관심 밖)
        S.save(p, self.root)

    def push_branch(self, files, branch="feat/a"):
        _git(self.repo, "checkout", "-q", branch)
        for rel, text in files.items():
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / rel).write_text(text, encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "more")
        _git(self.repo, "push", "-q", "origin", branch)
        _git(self.repo, "checkout", "-q", "main")
        self.pr_info["headRefOid"] = _git(self.repo, "rev-parse", branch)

    def test_record_writes_verdict_verification_and_copy(self):
        self.ready()
        f = self.write_review(findings=[{"severity": "낮음", "lens": "정확성", "location": "docs/a.md:1", "summary": "오타",
                                          "scenario": ""}])
        code, out = self.record(f)
        self.assertEqual(code, 0, out)
        t = S.load("app", self.root)["tasks"][0]
        v, ver = t["review_verdict"], t["verification"]
        self.assertEqual((v["source"], v["grade"], v["risk_grade"], v["review_grade"], v["red_cause"]),
                         ("review", "green", "green", "green", None))
        self.assertEqual((v["finding_counts"], v["reviewer"], v["head_sha"], v["pr"]),
                         ({"높음": 0, "중간": 0, "낮음": 1}, self.BY, self.pr_info["headRefOid"], "PR#5"))
        self.assertEqual(v["review_json"]["copy"], "projects/app/reviews/T1-1.json")
        copy = Path(self.root) / v["review_json"]["copy"]
        self.assertEqual(copy.read_bytes(), f.read_bytes())
        import hashlib
        self.assertEqual(v["review_json"]["sha256"], hashlib.sha256(f.read_bytes()).hexdigest())
        self.assertEqual((ver["tests"], ver["review"], ver["security"], ver["by"], ver["head_sha"]),
                         ("pass", "pass", "pass", self.BY, self.pr_info["headRefOid"]))
        self.assertEqual(t.get("fix_rounds", 0), 0)
        # 같은 작업을 다시 기록하면 다음 회차 복사본
        self.assertEqual(self.record(f)[0], 0)
        self.assertTrue((Path(self.root) / "projects/app/reviews/T1-2.json").exists())
        # 자동 병합 판단: 검증 판정(source review)이라 대상이 된다
        S.USER_GUARD_FILE.parent.mkdir(parents=True, exist_ok=True)
        S.USER_GUARD_FILE.write_text(json.dumps({"auto_gates": ["merge_main"]}), encoding="utf-8")
        self.addCleanup(S.USER_GUARD_FILE.unlink)
        self.assertTrue(S.merge_auto_ok(S.load("app", self.root), "PR#5", self.root))

    # ---- T23: 점수 복사본 버전 확인·Actions 라벨 비교 ----
    def put_main(self, rel, text):
        (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / rel).write_text(text, encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", f"main {rel}")
        _git(self.repo, "push", "-q", "origin", "main")

    def test_merge_auto_needs_matching_score_copy(self):
        """T23: 복사본이 있는 레포는 main의 복사본이 지금 export와 같아야 자동 병합 — 다르면 사람. 없으면 지금처럼."""
        self.ready()
        S.USER_GUARD_FILE.parent.mkdir(parents=True, exist_ok=True)
        S.USER_GUARD_FILE.write_text(json.dumps({"auto_gates": ["merge_main"]}), encoding="utf-8")
        self.addCleanup(S.USER_GUARD_FILE.unlink)
        code, out = self.am("review", "copy-check", "app")
        self.assertEqual(code, 0, out)
        self.assertIn("없음", out)
        self.assertEqual(self.record(self.write_review())[0], 0)
        self.assertTrue(S.merge_auto_ok(S.load("app", self.root), "PR#5", self.root))  # 복사본 없음 → 지금처럼
        text = R.export_text()
        self.put_main(R.COPY_PATH, text.replace('"code": 25', '"code": 1'))  # 손으로 고친(버전 다른) 복사본
        code, out = self.am("review", "copy-check", "app")
        self.assertEqual(code, 1, out)
        self.assertIn("다름", out)
        self.assertIn(R.COPY_DIFFERENT, out)
        self.assertFalse(S.merge_auto_ok(S.load("app", self.root), "PR#5", self.root))
        code, out = self.record(self.write_review(name="2.json"))
        self.assertEqual(code, 0, out)
        self.assertIn(R.COPY_DIFFERENT, out)
        self.assertNotIn("gh pr merge", out)
        self.put_main(R.COPY_PATH, text)
        code, out = self.am("review", "copy-check", "app")
        self.assertEqual(code, 0, out)
        self.assertIn("같음", out)
        self.assertTrue(S.merge_auto_ok(S.load("app", self.root), "PR#5", self.root))

    def test_merge_auto_refuses_unreadable_score_copy(self):
        """T23 수정 2: 복사본을 읽지 못하면(git 오류 등) '같음'·'없음'처럼 통과시키지 않는다 — 모름, 자동 병합 안 함."""
        self.ready()
        S.USER_GUARD_FILE.parent.mkdir(parents=True, exist_ok=True)
        S.USER_GUARD_FILE.write_text(json.dumps({"auto_gates": ["merge_main"]}), encoding="utf-8")
        self.addCleanup(S.USER_GUARD_FILE.unlink)
        self.assertEqual(self.record(self.write_review())[0], 0)
        self.assertTrue(S.merge_auto_ok(S.load("app", self.root), "PR#5", self.root))
        unknown = {"status": "unknown", "reason": "읽기 실패", "found": None, "want": None}
        with patch.object(R, "copy_status", return_value=unknown):
            self.assertFalse(S.merge_auto_ok(S.load("app", self.root), "PR#5", self.root))
            code, out = self.record(self.write_review(name="2.json"))
            self.assertEqual(code, 0, out)
            self.assertIn(R.COPY_UNKNOWN, out)
            self.assertNotIn("gh pr merge", out)
            code, out = self.am("review", "copy-check", "app")
            self.assertEqual(code, 1, out)
            self.assertIn("모름", out)

    def labels_gh(self, names):
        def fake(args, cwd=None):
            self.gh_calls.append(args)
            if "labels" in args:
                return {"labels": [{"name": n} for n in names]}
            return dict(self.pr_info) if "headRefOid" in ",".join(args) else None
        return patch.object(R, "gh_json", side_effect=fake)

    def test_actions_label_higher_wins_and_both_recorded(self):
        """T23: PR의 risk:* 라벨이 매니저 위험 등급보다 높으면 높은 쪽 — 기록에 둘 다. 낮거나 같으면 매니저 값, 없으면 경고 한 줄."""
        self.ready()
        code, out = self.am("review", "score", "app", "T1")
        self.assertEqual(code, 0, out)
        self.assertIn("경고: PR에 risk:* 라벨이 없어", out)
        v = S.load("app", self.root)["tasks"][0]["review_verdict"]
        self.assertEqual((v["grade"], v["manager_grade"], v["actions_grade"]), ("green", "green", None))
        with self.labels_gh(["risk:low", "bug"]):
            code, out = self.am("review", "score", "app", "T1")
        self.assertNotIn("경고", out)
        v = S.load("app", self.root)["tasks"][0]["review_verdict"]
        self.assertEqual((v["grade"], v["actions_grade"]), ("green", "green"))
        with self.labels_gh(["risk:medium", "risk:high"]):
            code, out = self.am("review", "score", "app", "T1")
            self.assertEqual(code, 0, out)
            self.assertIn("Actions 라벨 risk:high", out)
            v = S.load("app", self.root)["tasks"][0]["review_verdict"]
            self.assertEqual((v["grade"], v["manager_grade"], v["actions_grade"], v["score"]), ("red", "green", "red", 5))
            code, out = self.record(self.write_review())
            self.assertEqual(code, 0, out)
        v = S.load("app", self.root)["tasks"][0]["review_verdict"]
        self.assertEqual((v["source"], v["grade"], v["risk_grade"], v["red_cause"], v["manager_grade"], v["actions_grade"]),
                         ("review", "red", "red", "risk", "green", "red"))
        self.assertNotIn("gh pr merge", out)

    def test_record_red_by_findings_fails_review_and_counts_round(self):
        self.ready()
        f = self.write_review(findings=[{"severity": "높음", "lens": "보안", "location": "src/x.py:1", "summary": "토큰 노출",
                                          "scenario": "로그에 남음"}])
        code, out = self.record(f)
        self.assertEqual(code, 0, out)
        self.assertIn("검증 내용", out)
        t = S.load("app", self.root)["tasks"][0]
        self.assertEqual((t["review_verdict"]["grade"], t["review_verdict"]["red_cause"]), ("red", "review"))
        self.assertEqual((t["verification"]["review"], t["verification"]["security"]), ("fail", "fail"))  # 보안 높음 → fail 강제
        self.assertEqual(t["fix_rounds"], 1)
        self.assertIn("am review show", self.am("status", "app")[1])
        self.assertIn("검증 내용", self.am("status", "app")[1])
        # --review pass 직접 입력은 검증 내용으로 🔴이면 거절
        code, out = self.am("task", "verify", "app", "T1", "--by", self.BY, "--tests", "pass", "--review", "pass",
                            "--security", "pass")
        self.assertEqual(code, 2, out)
        self.assertIn("--review pass", out)
        # 중간 지적은 🟠 — review pass
        f = self.write_review(findings=[{"severity": "중간", "lens": "테스트", "location": "tests/x.py:1", "summary": "빠짐"}])
        self.assertEqual(self.record(f)[0], 0)
        t = S.load("app", self.root)["tasks"][0]
        self.assertEqual((t["review_verdict"]["grade"], t["verification"]["review"], t["fix_rounds"]), ("orange", "pass", 1))

    def test_record_red_by_risk_only_passes_review_but_needs_a_person(self):
        """매니저 결정(2026-12-10 A): 위험 점수만으로 🔴이면 review=pass, 수정 루프 안 셈, 판정 🔴 그대로(사람 병합)."""
        self.ready()
        self.push_branch({".github/workflows/ci.yml": "on: push\n"})
        code, out = self.record(self.write_review())
        self.assertEqual(code, 0, out)
        self.assertIn("위험 점수만", out)
        t = S.load("app", self.root)["tasks"][0]
        self.assertEqual((t["review_verdict"]["grade"], t["review_verdict"]["red_cause"]), ("red", "risk"))
        self.assertEqual((t["verification"]["review"], t.get("fix_rounds", 0)), ("pass", 0))
        self.assertTrue(S.verified(t))
        S.USER_GUARD_FILE.parent.mkdir(parents=True, exist_ok=True)
        S.USER_GUARD_FILE.write_text(json.dumps({"auto_gates": ["merge_main"]}), encoding="utf-8")
        self.addCleanup(S.USER_GUARD_FILE.unlink)
        self.assertFalse(S.merge_auto_ok(S.load("app", self.root), "PR#5", self.root))
        self.assertIn("위험 점수만", self.am("status", "app")[1])
        # 위험 점수만으로 🔴인 판정에서는 --review pass 직접 입력도 거절하지 않는다
        code, out = self.am("task", "verify", "app", "T1", "--by", self.BY, "--tests", "pass", "--review", "pass",
                            "--security", "pass")
        self.assertEqual(code, 0, out)

    def test_record_rejects_mismatches(self):
        self.ready()
        head = self.pr_info["headRefOid"]
        other = "b" * 40
        cases = {
            "review.json head ≠ --head": (self.write_review(head=other, name="1.json"), {}, "head_sha"),
            "--head ≠ GitHub head": (self.write_review(head=other, name="2.json"), {"head": other}, "GitHub"),
            "pr 다름": (self.write_review(pr=6, name="3.json"), {}, "pr"),
            "reviewer ≠ --by": (self.write_review(name="4.json"), {"by": "claude:ctx_0f0f"}, "reviewer"),
            "리뷰어 = 구현 세션": (self.write_review(reviewer="claude:ctx_1111", name="5.json"), {"by": "claude:ctx_1111"}, "구현"),
            "리뷰어 = 구현 모델": (self.write_review(reviewer="codex:ctx_2222", name="6.json"), {"by": "codex:ctx_2222"},
                             "다른 에이전트"),
            "형식 오류": (self.write_review(findings=[{"severity": "치명"}], name="7.json"), {}, "형식 오류"),
        }
        for name, (f, kw, word) in cases.items():
            with self.subTest(name=name):
                code, out = self.record(f, **kw)
                self.assertEqual(code, 2, out)
                self.assertIn(word, out)
                t = S.load("app", self.root)["tasks"][0]
                self.assertNotIn("review_verdict", t)
                self.assertNotIn("verification", t)
        self.assertFalse((Path(self.root) / "projects/app/reviews").exists())
        self.assertEqual(head, self.pr_info["headRefOid"])
        self.assertEqual(self.am("review", "record", "app", "T1", "--review-json", "x", "--by", self.BY, "--head", "x",
                                 "--tests", "pass", "--security", "pass")[0], 2)

    def test_show(self):
        self.ready()
        self.assertEqual(self.am("review", "show", "app", "T1")[0], 2)  # 검증 판정 없음
        f = self.write_review(grades={"architecture": "red"}, findings=[
            {"severity": "중간", "lens": "테스트", "location": "tests/x.py:1", "summary": "a|b", "scenario": "줄\n바꿈"},
            {"severity": "높음", "lens": "정확성", "location": "src/y.py:9", "summary": "널 참조", "scenario": "빈 목록이면 죽음"}])
        self.record(f)
        code, out = self.am("review", "show", "app", "T1")
        self.assertEqual(code, 0, out)
        for part in ("### 의도", "문서 a.md를 더한다", "### 아키텍처", "코드 구조 변화 없음", "🔴 이유: 검증 내용",
                     "아키텍처 평가 🔴: architecture 이유", "지적 높음 1 · 중간 1 · 낮음 0", "수정 루프: 1/3",
                     "| 심각도 | 관점 | 위치 | 내용 | 실패 상황 |", "| 높음 | 정확성 | src/y.py:9 | 널 참조 | 빈 목록이면 죽음 |",
                     "| 중간 | 테스트 | tests/x.py:1 | a/b | 줄 바꿈 |", "위험 점수 🟢 5점 (docs)"):
            self.assertIn(part, out)
        self.assertLess(out.index("| 높음 |"), out.index("| 중간 |"))

    def test_round_limit_survives_agent_change(self):
        self.ready()
        code, out = self.am("task", "round", "app", "T1")
        self.assertEqual(code, 0, out)
        self.assertIn("0/3", out)
        by = "claude:ctx_9999"
        for i in range(3):
            if i == 1:  # 에이전트를 바꿔도 횟수는 이어진다
                self.assertEqual(self.am("task", "set", "app", "T1", "--agent", "claude", "--dispatch", "ctx_3333")[0], 0)
                by = "codex:ctx_9999"
            self.assertEqual(self.am("task", "round", "app", "T1")[0], 0)
            code, out = self.am("task", "verify", "app", "T1", "--by", by, "--tests", "fail",
                                "--review", "pass", "--security", "pass")
            self.assertEqual(code, 0, out)
            self.assertIn(f"수정 루프 {i + 1}/3", out)
        code, out = self.am("task", "round", "app", "T1")
        self.assertEqual(code, 1, out)
        self.assertIn("사용자에게 보고", out)
        self.assertIn("한도", self.am("status", "app")[1])
        self.assertEqual(S.load("app", self.root)["tasks"][0]["fix_rounds"], 3)

    def test_verify_without_head_and_without_review_prints_guidance(self):
        """T20 검증에서 빠진 테스트: --head 없이 기록하면 CLI가 자동 병합에 못 쓴다고 안내한다."""
        self.ready()
        code, out = self.am("task", "verify", "app", "T1", "--by", self.BY, "--tests", "pass", "--review", "pass",
                            "--security", "pass")
        self.assertEqual(code, 0, out)
        self.assertIn("검증한 커밋(--head)이 없어 자동 병합에는 쓰지 못합니다", out)
        self.assertIn("검증 판정(am review record) 없이", out)

    def test_verify_head_errors_name_the_cause(self):
        """T20 검증에서 빠진 테스트: --head 확인에서 로컬 레포 없음·GitHub 브랜치 없음은 이유를 말하고 거절."""
        self.ready()
        head = self.pr_info["headRefOid"]
        args = ["task", "verify", "app", "T1", "--by", self.BY, "--tests", "pass", "--review", "pass", "--security", "pass",
                "--head", head]
        self.am("task", "set", "app", "T1", "--branch", "feat/never-pushed")
        code, out = self.am(*args)
        self.assertEqual(code, 2, out)
        self.assertIn("feat/never-pushed", out)
        self.am("task", "set", "app", "T1", "--branch", "feat/a")
        cfg = S.load_local(self.root)
        cfg["paths"]["app"] = str(Path(self.root) / "gone")
        S.save_local(cfg, self.root)
        code, out = self.am(*args)
        self.assertEqual(code, 2, out)
        self.assertIn("로컬 레포가 없어", out)
        self.assertNotIn("verification", S.load("app", self.root)["tasks"][0])

    def done_task(self, p, tid, kind, verdict_at, merged_at):
        p["tasks"].append({"id": tid, "title": tid, "agent": "codex", "kind": "general", "status": "done", "pr": tid,
                           "merged_at": merged_at, "review_verdict": {"grade": "green", "score": 5, "kind": kind, "at": verdict_at}})

    def test_observation_counts_merged_code_prs_only(self):
        p = S.load("app", self.root)
        self.done_task(p, "D1", "docs", "2026-12-09T10:00", "2026-12-09T11:00")  # 문서 PR은 세지 않는다
        self.done_task(p, "C1", "code", "2026-12-09T10:00", "2026-12-09T11:00")
        self.done_task(p, "C2", "code-small-tested", "2026-12-09T10:00", "2026-12-09T11:00")
        self.done_task(p, "C3", "code", "2026-12-09T12:00", "2026-12-09T11:00")  # 병합 뒤에 매긴 판정은 세지 않는다
        p["tasks"].append({"id": "C4", "title": "C4", "agent": "codex", "kind": "general", "status": "review", "pr": "C4",
                           "review_verdict": {"grade": "green", "score": 5, "kind": "code", "at": "2026-12-09T10:00"}})
        S.save(p, self.root)
        self.assertEqual(S.observation(self.root), (2, 10))
        self.assertIn("관찰 기간 2/10", self.am("status", "app")[1])
        S.new_project("other", "other", "x", self.root)  # 모든 프로젝트 합산
        q = S.load("other", self.root)
        for i in range(8):
            self.done_task(q, f"O{i}", "sensitive", "2026-12-09T10:00", "2026-12-09T11:00")
        S.save(q, self.root)
        out = self.am("status", "app")[1]
        self.assertIn("관찰 기간 끝(10/10)", out)
        self.assertIn("am review log", out)


class GraphqlOtherHostNegativeTest(unittest.TestCase):
    """T21 검증에서 빠진 테스트: 다른 호스트 판정(other_host)의 음성 사례 — github.com 절대 주소의 무관한 변경과
    --hostname의 읽기 query는 main 병합(merge_main)이 아니다."""

    def gates(self, cmd):
        from am import guard as G
        with tempfile.TemporaryDirectory() as d:
            return [f.get("gate") for f in G.classify_command(cmd, d, d)]

    def test_negative_cases(self):
        q = "mutation { addComment(input: {}) { clientMutationId } }"
        for cmd in (f"gh api https://api.github.com/graphql -f query='{q}'",
                    "gh api --hostname ghes.example.com graphql -f query='query { viewer { login } }'",
                    "gh --hostname ghes.example.com api graphql -f query='query { viewer { login } }'"):
            with self.subTest(cmd=cmd):
                self.assertNotIn("merge_main", self.gates(cmd))
        # 대조: 같은 변경을 다른 호스트로 보내면 main 병합으로 본다
        self.assertIn("merge_main", self.gates(f"gh api --hostname ghes.example.com graphql -f query='{q}'"))


HEAD = "a" * 40
REVIEW_MD = ("# REVIEW.md\n\n## 규칙\n\n| ID | 규칙 | 왜 |\n|---|---|---|\n| R-01 | 하나 | 이유 |\n| R-07 | 일곱 | 이유 |\n\n"
             "## 있었던 일\n\n| 날짜 | PR | 무슨 일 | 배운 것 |\n|---|---|---|---|\n| 2026-12-01 | PR#3 | x | R-09 참고 |\n")


class LearnCliTest(unittest.TestCase):
    """T25 LEARN: am review learn·learn-set, log의 '배울 것' 칸·🔴 비율, status 줄."""
    am = CliTest.am
    tearDown = CliTest.tearDown

    def setUp(self):
        CliTest.setUp(self)
        base = Path(self.root)
        self.origin, self.repo = base / "origin.git", base / "repo"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True, capture_output=True)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.repo)], check=True, capture_output=True)
        _git(self.repo, "checkout", "-q", "-b", "main")
        (self.repo / "REVIEW.md").write_text(REVIEW_MD, encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "init")
        _git(self.repo, "push", "-q", "-u", "origin", "main")
        self.am("new", "app", "--idea", "x")
        self.am("set", "app", "--repo", "me/app", "--local-path", str(self.repo))
        self.am("task", "add", "app", "기능", "--agent", "codex")

    def put(self, grade="green", cause=None, findings=(), status="review", fix_rounds=0, flags=(), source="review",
            merged_at=None):
        """T1에 판정(review_verdict)과 review.json 복사본을 직접 넣는다."""
        p = S.load("app", self.root)
        t = p["tasks"][0]
        copy = "projects/app/reviews/T1-1.json"
        doc = {"version": 1, "pr": 5, "head_sha": HEAD, "reviewer": "claude:ctx_beef01", "intent": "의도", "architecture": "구조",
               "assessments": {k: {"grade": "green", "reason": "좋음"} for k in ("intent", "architecture", "tests")},
               "findings": list(findings), "dropped": 0}
        f = Path(self.root) / copy
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        t.update(pr="5", status=status, fix_rounds=fix_rounds, review_verdict={
            "version": R.REVIEW_VERSION, "grade": grade, "red_cause": cause, "source": source, "score": 40, "kind": "code",
            "head_sha": HEAD, "pr": "PR#5", "at": "2026-12-10T10:00:00+09:00", "assessments": {"intent": "green"},
            "review_json": {"copy": copy}})
        if flags:
            t["review_flags"] = [{"note": n, "at": "2026-12-11T10:00"} for n in flags]
        if merged_at:
            t["merged_at"] = merged_at
        S.save(p, self.root)

    def learn(self):
        return S.load("app", self.root)["tasks"][0].get("learn", [])

    HIGH = {"severity": "높음", "lens": "보안", "location": "src/auth.py:3", "summary": "토큰을 로그에 남김", "scenario": "s"}
    MID = {"severity": "중간", "lens": "테스트", "location": "tests/x.py", "summary": "실패 경로 테스트 없음"}
    LOW = {"severity": "낮음", "lens": "정확성", "location": "a.py", "summary": "이름이 모호함"}

    def test_no_verdict_is_rejected(self):
        code, out = self.am("review", "learn", "app", "T1")
        self.assertEqual(code, 1, out)
        self.assertIn("먼저 am review record", out)
        self.assertEqual(self.learn(), [])

    def test_red_trigger_output_and_record(self):
        self.put("red", "review", [self.LOW, self.MID, self.HIGH])
        code, out = self.am("review", "learn", "app", "T1")
        self.assertEqual(code, 0, out)
        for part in ("## 배울 것 제안 — app T1 (PR#5)", "🔴 검증 내용", "| 날짜 | PR | 무슨 일 | 배운 것 |",
                     "토큰을 로그에 남김; 실패 경로 테스트 없음", "### 규칙 제안 초안 — R-08", "| R-08 | 보안 — 토큰을 로그에 남김",
                     "| 높음 | 보안 | src/auth.py:3 | 토큰을 로그에 남김 |", "am review learn-set app T1 1 --status approved"):
            self.assertIn(part, out)
        self.assertNotIn("이름이 모호함", out)  # 낮음은 대표 지적·근거에 넣지 않는다
        self.assertNotIn("> ", out)
        (e,) = self.learn()
        self.assertEqual((e["n"], e["trigger"], e["status"], e["head_sha"], e["pr"], e["rule"]["id"]),
                         (1, "red", "proposed", HEAD, "PR#5", "R-08"))
        self.assertEqual(len(e["rule"]["evidence"]), 2)
        self.assertTrue(e["incident"]["learned"].startswith("R-08:"))
        self.assertIn("배울 것 제안 대기 1건", self.am("status", "app")[1])

    def test_idempotent_same_head_same_trigger(self):
        self.put("red", "review", [self.HIGH])
        self.am("review", "learn", "app", "T1")
        code, out = self.am("review", "learn", "app", "T1")
        self.assertEqual(code, 0, out)
        self.assertIn("이미 기록된 제안", out)
        self.assertEqual(len(self.learn()), 1)
        # 다음 번호는 대기 중인 제안 번호와 겹치지 않는다
        p = S.load("app", self.root)
        self.assertEqual(R.next_rule_id(str(self.repo), R._pending_rule_ids(p))[0], "R-09")

    def test_dry_run_records_nothing(self):
        self.put("red", "review", [self.HIGH])
        code, out = self.am("review", "learn", "app", "T1", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("미리 보기", out)
        self.assertIn("R-08", out)
        self.assertEqual(self.learn(), [])
        code, out = self.am("review", "learn", "app", "T1", "--rejected", "--note", "안 합침", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertNotIn("review_rejections", S.load("app", self.root)["tasks"][0])

    def test_flag_trigger_uses_note_and_overrides(self):
        self.put("green", flags=["병합 뒤 로그인이 깨짐"], status="review")
        code, out = self.am("review", "learn", "app", "T1", "--rule", "로그인 흐름은 화면 테스트와 함께", "--why", "롤백함")
        self.assertEqual(code, 0, out)
        self.assertIn("사용자가 문제를 제기함: 병합 뒤 로그인이 깨짐", out)
        self.assertIn("| R-08 | 로그인 흐름은 화면 테스트와 함께 | 롤백함 |", out)
        self.assertIn("근거 지적: 없음", out)
        self.assertEqual(self.learn()[0]["trigger"], "flag")

    def test_rejected_trigger(self):
        self.put("orange", findings=[self.MID])
        self.assertEqual(self.am("review", "learn", "app", "T1", "--rejected")[0], 2)  # --note 없음
        self.assertEqual(self.am("review", "learn", "app", "T1", "--note", "x")[0], 2)  # --rejected 없음
        code, out = self.am("review", "learn", "app", "T1", "--rejected", "--note", "설계가 마음에 안 듦")
        self.assertEqual(code, 0, out)
        self.assertIn("사용자가 병합을 반려함", out)
        self.assertIn("R-08", out)
        t = S.load("app", self.root)["tasks"][0]
        self.assertEqual((t["review_rejections"][0]["note"], t["review_rejections"][0]["head_sha"]), ("설계가 마음에 안 듦", HEAD))
        self.assertEqual(t["learn"][0]["trigger"], "rejected")
        self.am("review", "learn", "app", "T1", "--rejected", "--note", "설계가 마음에 안 듦")
        t = S.load("app", self.root)["tasks"][0]
        self.assertEqual((len(t["review_rejections"]), len(t["learn"])), (1, 1))

    def test_fixed_trigger_has_no_rule(self):
        self.put("green", findings=[self.MID], status="done", fix_rounds=2, merged_at="2026-12-09T11:00:00+09:00")
        self.assertEqual(self.am("review", "learn", "app", "T1", "--rule", "x")[0], 2)  # 규칙 제안 없는 계기
        code, out = self.am("review", "learn", "app", "T1")
        self.assertEqual(code, 0, out)
        self.assertIn("| 2026-12-09 | PR#5 | 수정 루프 2회 뒤 병합: 실패 경로 테스트 없음 |", out)
        self.assertNotIn("규칙 제안 초안", out)
        self.assertIsNone(self.learn()[0]["rule"])

    def test_nothing_to_learn_records_nothing(self):
        for kw in ({"grade": "green", "status": "done", "merged_at": "2026-12-09T11:00"},
                   {"grade": "orange", "findings": [self.LOW]},
                   {"grade": "red", "cause": "risk"},  # 위험 점수만으로 🔴은 계기가 아니다
                   {"grade": "green", "fix_rounds": 1, "status": "review"}):  # 수정 루프는 병합된 뒤에만
            with self.subTest(kw=kw):
                self.put(**kw)
                code, out = self.am("review", "learn", "app", "T1")
                self.assertEqual(code, 0, out)
                self.assertIn("배울 것 없음", out)
                self.assertEqual(self.learn(), [])
                self.assertNotIn("배울 것", self.am("status", "app")[1].replace("배울 것 없음", ""))

    def test_learn_set_transitions(self):
        self.put("red", "review", [self.HIGH])
        self.am("review", "learn", "app", "T1")
        bad = (["--status", "applied", "--ref", "PR#3"],  # proposed → applied 거절
               ["--status", "approved"])  # note 없음
        for args in bad:
            with self.subTest(args=args):
                self.assertEqual(self.am("review", "learn-set", "app", "T1", "1", *args)[0], 2)
                self.assertEqual(self.learn()[0]["status"], "proposed")
        self.assertEqual(self.am("review", "learn-set", "app", "T1", "9", "--status", "dropped", "--note", "x")[0], 2)
        code, out = self.am("review", "learn-set", "app", "T1", "1", "--status", "approved", "--note", "승인 12/11")
        self.assertEqual(code, 0, out)
        self.assertIn("반영 PR 필요 1건", self.am("status", "app")[1])
        self.assertIn("R-08 승인", self.am("review", "log")[1])
        self.assertEqual(self.am("review", "learn-set", "app", "T1", "1", "--status", "applied")[0], 2)  # ref 없음
        code, out = self.am("review", "learn-set", "app", "T1", "1", "--status", "applied", "--ref", "12")
        self.assertEqual(code, 0, out)
        e = self.learn()[0]
        self.assertEqual((e["status"], e["ref"], [c["status"] for c in e["changes"]]), ("applied", "PR#12", ["approved", "applied"]))
        self.assertIn("R-08 반영", self.am("review", "log")[1])
        status = self.am("status", "app")[1]
        self.assertNotIn("반영 PR 필요", status)
        self.assertNotIn("제안 대기", status)
        for st in ("dropped", "approved"):  # 끝난 제안은 바꿀 수 없다
            self.assertEqual(self.am("review", "learn-set", "app", "T1", "1", "--status", st, "--note", "x")[0], 2)

    def test_dropped_is_final(self):
        p = S.load("app", self.root)
        entry = {"trigger": "fixed", "head_sha": HEAD, "pr": "PR#5", "rule": None,
                 "incident": {"date": "d", "pr": "PR#5", "what": "w", "learned": "l"}}
        self.assertTrue(S.add_learn(p, "T1", dict(entry))[1])
        self.assertFalse(S.add_learn(p, "T1", dict(entry))[1])  # 같은 head·같은 계기는 한 번만
        self.assertTrue(S.add_learn(p, "T1", {**entry, "head_sha": "b" * 40})[1])  # head가 바뀌면 새 제안
        self.assertEqual([e["n"] for e in p["tasks"][0]["learn"]], [1, 2])
        p["tasks"][0]["learn"].pop()
        S.set_learn(p, "T1", 1, "dropped", note="필요 없음")
        for st in ("approved", "applied"):
            with self.subTest(st=st), self.assertRaises(S.StateError):
                S.set_learn(p, "T1", 1, st, ref="PR#1", note="x")
        self.assertEqual(S.learn_label(p["tasks"][0]), "있었던 일 버림")

    def test_log_column_and_red_ratio(self):
        self.put("red", "review", [self.HIGH])
        code, out = self.am("review", "log")
        self.assertIn("| 배울 것 |", out)
        self.assertIn("| - |", out)
        self.assertIn("🔴 비율 1/1 (100%, 목표 10~25%) — 기준 조정 검토", out)
        self.am("review", "learn", "app", "T1")
        self.assertIn("| R-08 제안 |", self.am("review", "log")[1])
        p = S.load("app", self.root)
        for i in range(4):
            p["tasks"].append({"id": f"G{i}", "title": "g", "agent": "codex", "kind": "general", "status": "review",
                               "review_verdict": {"grade": "green", "score": 5, "kind": "docs"}})
        S.save(p, self.root)
        out = self.am("review", "log")[1]
        self.assertIn("🔴 비율 1/5 (20%, 목표 10~25%)", out)
        self.assertNotIn("기준 조정 검토", out)
        self.assertIn("관찰 기간", out)

    def test_rule_number_reading(self):
        self.assertEqual(R.next_rule_id(str(self.repo)), ("R-08", None))  # 표 있음 — '있었던 일'의 R-09는 세지 않음
        self.assertEqual(R.next_rule_id(str(self.repo), ["R-11", None, "x"])[0], "R-12")
        (self.repo / "REVIEW.md").write_text("# REVIEW.md\n\n## 규칙\n\n(아직 없음)\n", encoding="utf-8")
        _git(self.repo, "commit", "-q", "-am", "empty")
        _git(self.repo, "push", "-q", "origin", "main")
        self.assertEqual(R.next_rule_id(str(self.repo)), ("R-01", None))  # 표 없음
        _git(self.repo, "rm", "-q", "REVIEW.md")
        _git(self.repo, "commit", "-q", "-m", "rm")
        _git(self.repo, "push", "-q", "origin", "main")
        rid, warn = R.next_rule_id(str(self.repo))
        self.assertEqual(rid, "R-??")
        self.assertIn("REVIEW.md", warn)
        rid, warn = R.next_rule_id(str(Path(self.root) / "nowhere"))  # 못 읽음(로컬 레포 없음)
        self.assertEqual(rid, "R-??")
        self.assertTrue(warn)
        self.put("red", "review", [self.HIGH])
        code, out = self.am("review", "learn", "app", "T1")
        self.assertIn("경고:", out)
        self.assertIn("R-??", out)


if __name__ == "__main__":
    unittest.main()
