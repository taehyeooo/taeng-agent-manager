"""Execution-time guard: real git repos in a temp dir, payloads shaped like Claude Code / Codex hooks."""
import contextlib
import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from am import cli, guard as G, report, review as R, state as S  # noqa: E402

# 이 기기의 실제 사용자 설정(~/.config/agent-manager/guard.json)이 결과를 바꾸지 않게 — 테스트마다 따로(GuardTest.setUp)
_NO_USER_GUARD = Path(tempfile.mkdtemp()) / "agent-manager" / "guard.json"
S.USER_GUARD_FILE = _NO_USER_GUARD


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


def fetched_baseline(repo):
    """origin/main as `git fetch origin` leaves it (network origin + fetch reflog entry), without a network."""
    if subprocess.run(["git", "-C", str(repo), "remote", "get-url", "origin"], capture_output=True).returncode:
        git(repo, "remote", "add", "origin", "https://github.com/me/app.git")
    git(repo, "update-ref", "-m", "fetch origin: fast-forward", "refs/remotes/origin/main", "HEAD")


def put_verdict(root, slug, pr, repo, branch, grade="green", head=None, verified=True, verdict_pr=None, source="review"):
    """그 PR 작업에 위험 판정(review_verdict)을 남긴다 — head는 지금 브랜치 커밋(T19: 자동 병합은 판정이 있어야).
    판정에는 PR 번호도 남고, 작업은 검증 통과(verified)로 둔다. → 판정 head
    source: 기본은 검증 판정(review, T21 2단계 — 자동 병합 대상). "risk-only"는 위험 점수만(자동 병합 아님)."""
    from am import review as R
    p = S.load(slug, root)
    t = S.task_for_pr(p, pr)
    if not t:
        t = S.add_task(p, f"PR {pr}", "codex", task_id=f"P{pr}", root=root)
        t["pr"] = str(pr)
    t["branch"] = branch
    head = head or R.rev(repo, f"refs/heads/{branch}")
    if verified:  # 검증도 판정과 같은 커밋에서 (verification.head_sha)
        t["verification"] = {"tests": "pass", "review": "pass", "security": "pass", "by": "claude:reviewflow", "head_sha": head}
    else:
        t.pop("verification", None)
    S.record_verdict(p, t["id"], {"version": R.REVIEW_VERSION, "grade": grade, "score": {"green": 5, "orange": 30, "red": 100}[grade],
                                  "kind": "code", "head_sha": head, "pr": S.pr_ref(verdict_pr or pr), "at": S.now(),
                                  "source": source})
    S.save(p, root)
    return head


def setUpModule():
    # 작업을 done으로 바꿀 때 GitHub에서 병합 시각을 읽는다(gh) — 테스트에서는 부르지 않는다(기록 시각으로 표시)
    gh = patch.object(R, "gh_json", return_value=None)
    gh.start()
    unittest.addModuleCleanup(gh.stop)


_FIXTURES = {}  # repos built once per test run, copied for each test — starting git is the slow part on Windows


class GuardTest(unittest.TestCase):
    @classmethod
    def build(cls, base):
        """app (feat/x with a fetched origin/main) and other, the way every test starts."""
        app, other = base / "app", base / "other"
        for repo in (app, other):
            repo.mkdir(parents=True)
            git(repo, "init", "-q", "-b", "main")
            git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init")
        git(app, "checkout", "-q", "-b", "feat/x")
        (app / "package.json").write_text(json.dumps({"scripts": {"test": "vitest run"}}), encoding="utf-8")
        git(app, "add", ".")
        git(app, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "baseline")
        fetched_baseline(app)

    def setUp(self):
        # Tests model a human terminal unless the case explicitly supplies a worker.
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        for name in ("ORCA_TERMINAL_HANDLE", "NAME", "B", "S", "f", "R", "file", "folder"):
            os.environ.pop(name, None)
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = str(base / "mgr")
        self.app = base / "app"
        self.other = base / "other"
        key = type(self).build.__qualname__
        if key not in _FIXTURES:
            _FIXTURES[key] = tempfile.TemporaryDirectory()
            type(self).build(Path(_FIXTURES[key].name))
        for name in ("app", "other"):
            shutil.copytree(Path(_FIXTURES[key].name) / name, base / name, symlinks=True)
        # 사용자 전용 설정(레포 밖)은 테스트마다 임시 home 아래 — 실제 ~/.config는 건드리지 않는다
        self.home = base / "home"
        S.USER_GUARD_FILE = self.home / ".config" / "agent-manager" / "guard.json"
        # 기존 회귀 검사는 ask 스위치에서도 예전 보호 동작이 유지되는지 확인한다.
        config = Path(self.root) / "config"
        config.mkdir(parents=True)
        (config / "guard.json").write_text('{"opaque": "ask"}', encoding="utf-8")
        S.new_project("app", "app", "x", self.root)
        cfg = S.load_local(self.root)
        cfg["paths"]["app"] = str(self.app)
        S.save_local(cfg, self.root)

    def tearDown(self):
        S.USER_GUARD_FILE = _NO_USER_GUARD
        self.tmp.cleanup()

    def bash(self, cmd, cwd=None, agent="claude"):
        return G.decide({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(cwd or self.app)}, agent, self.root)

    def tool(self, name, path, cwd=None):
        return G.decide({"tool_name": name, "tool_input": {"file_path": str(path)}, "cwd": str(cwd or self.app)}, "claude", self.root)

    def approve(self, gate, ref=None):
        p = S.load("app", self.root)
        S.approve(p, gate, ref)
        S.save(p, self.root)

    # --- allowed without asking
    def test_safe_work_is_allowed(self):
        for cmd in ("python -m unittest", "npm test", "git status", "git commit -m 'feat: x'", "git diff projects/a/project.json 2>&1",
                    "rm -rf node_modules dist", "git push --help | head"):
            if "push" in cmd:
                continue
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)
        self.assertEqual(self.tool("Edit", self.app / "src" / "a.py")[0], "allow")
        self.assertEqual(self.tool("Read", self.app / ".env.example")[0], "allow")

    # --- forbidden even with approvals
    def test_forbidden_always_denied(self):
        for gate in S.GATES:
            self.approve(gate)
        for cmd in ("claude --dangerously-skip-permissions", "codex --dangerously-bypass-approvals-and-sandbox exec x",
                    "git commit --no-verify -m x", "gh auth token", "echo $GITHUB_TOKEN", "git push --force origin main",
                    f"echo '{{}}' > projects/app/project.json", "sed -i s/a/b/ .am/local.json"):
            d, msg = self.bash(cmd, cwd=self.root if "project" in cmd or ".am" in cmd else None)
            self.assertEqual(d, "deny", cmd)
            self.assertIn("금지", msg)
        self.assertEqual(self.bash("git push --force-with-lease origin feat/x")[0], "allow")

    def test_state_files_and_outside_paths_denied_for_write_tools(self):
        self.assertEqual(self.tool("Write", Path(self.root) / "projects/app/project.json", cwd=self.root)[0], "deny")
        self.assertEqual(self.tool("Edit", self.other / "main.py")[0], "deny")  # 관련 없는 프로젝트
        self.assertEqual(self.tool("Write", Path(tempfile.gettempdir()) / "brief.md")[0], "allow")

    # --- gated: blocked until approved, request recorded with command/impact/risk
    def test_push_requires_matching_approval(self):
        d, msg = self.bash("git push -u origin feat/x")
        self.assertEqual(d, "deny")
        for part in ("명령: git push -u origin feat/x", "영향 범위", "위험", "python -m am approve app push --ref feat/x"):
            self.assertIn(part, msg)
        req = S.pending_requests(S.load("app", self.root))
        self.assertEqual((req[0]["gate"], req[0]["ref"]), ("push", "feat/x"))
        self.approve("push", "other-branch")
        self.assertEqual(self.bash("git push -u origin feat/x")[0], "deny")
        self.approve("push", "feat/x")
        self.assertEqual(self.bash("git push -u origin feat/x")[0], "allow")
        self.assertEqual(self.bash("git push")[0], "allow")  # current branch = feat/x
        self.assertEqual(S.pending_requests(S.load("app", self.root)), [])
        self.assertIn("승인된 작업 실행", S.load("app", self.root)["history"][-1]["event"])

    def test_merge_is_per_pr(self):
        self.approve("merge_main", "PR#3")
        self.assertEqual(self.bash("gh pr merge 3 --squash")[0], "allow")
        self.assertEqual(self.bash("gh pr merge 4 --squash")[0], "deny")

    def test_gates_detected(self):
        cases = {"gh repo create me/x --private": "repo_create", "gh repo edit --visibility public": "repo_create",
                 "rm -rf src": "destructive_delete", "Remove-Item -Recurse -Force src": "destructive_delete",
                 "git reset --hard HEAD~1": "destructive_delete", "git push origin --delete feat/x": "destructive_delete",
                 "vercel --prod": "deploy", "npx prisma migrate reset": "db_change", "npm install -g foo": "system_permission",
                 "Set-ExecutionPolicy RemoteSigned": "system_permission", "cat .env": "credentials"}
        for cmd, gate in cases.items():
            d, msg = self.bash(cmd)
            self.assertEqual(d, "deny", cmd)
            self.assertIn(gate, msg, cmd)
        self.assertNotIn("■ push", self.bash("git push origin --delete feat/x")[1])
        self.assertEqual(self.tool("Read", self.app / ".env.local")[0], "deny")
        self.assertIn("architecture_policy", self.tool("Write", self.app / "knowledge-base/decisions/0017-x.md")[1])

    def test_git_merge_on_main_is_gated(self):
        git(self.app, "checkout", "-q", "main")
        self.assertEqual(self.bash("git merge feat/x")[0], "deny")

    def test_chained_commands_each_checked(self):
        self.assertEqual(self.bash("python -m unittest && git push origin feat/x")[0], "deny")

    # --- approvals can't be self-served
    def test_approve_needs_human(self):
        self.assertEqual(self.bash("python -m am approve app push")[0], "ask")
        self.assertEqual(self.bash("python -m am approve app push", agent="codex")[0], "deny")

    def test_unmanaged_repo(self):
        self.assertEqual(self.bash("git push", cwd=self.other)[0], "ask")
        self.assertEqual(self.bash("git push", cwd=self.other, agent="codex")[0], "deny")
        self.assertEqual(self.bash("git status", cwd=self.other)[0], "allow")

    def test_worktree_resolves_to_project(self):
        wt = Path(self.tmp.name) / "wt"
        git(self.app, "worktree", "add", "-q", "-b", "feat/y", str(wt))
        self.assertEqual(G.resolve_project(wt, self.root), "app")
        self.approve("push", "feat/y")
        self.assertEqual(self.bash("git push origin feat/y", cwd=wt)[0], "allow")

    @unittest.skipUnless(sys.platform == "win32", "Windows 8.3 short names")
    def test_windows_short_path_names(self):
        """GitHub Actions Windows: temp is C:\\Users\\RUNNER~1\\… while git answers with the long name."""
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        if not ctypes.windll.kernel32.GetShortPathNameW(str(self.app), buf, 1024) or buf.value == str(self.app):
            self.skipTest("8.3 short names are off on this volume")
        short = buf.value
        self.assertEqual(G.resolve_project(short, self.root), "app")
        self.assertEqual(self.bash("rm -rf node_modules dist", cwd=short)[0], "allow")

    # --- hook protocol
    def test_main_exit_codes(self):
        def run(payload, agent="claude"):
            out, err = io.StringIO(), io.StringIO()
            old = sys.stdin
            sys.stdin = io.StringIO(json.dumps(payload))
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = G.main([agent])
            finally:
                sys.stdin = old
            return code, out.getvalue(), err.getvalue()
        code, _, err = run({"tool_name": "Bash", "tool_input": {"command": "gh auth token"}, "cwd": str(self.app)})
        self.assertEqual(code, 2)
        self.assertIn("인증정보", err)
        code, out, _ = run({"tool_name": "Bash", "tool_input": {"command": "python -m am approve x spec"}, "cwd": str(self.other)})
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "ask")
        code, out, err = run({"tool_name": "shell", "tool_input": {"command": ["bash", "-lc", "ls"]}, "cwd": str(self.other)}, "codex")
        self.assertEqual((code, out, err), (0, "", ""))


class VerifierFindingsTest(GuardTest):
    """Regression tests for the codex cross-verification report (ctx_ea5039169e86) — each bypass it found."""

    def test_quotes_options_and_wrappers_dont_hide_push(self):
        for cmd in ('"git" "push" origin main', "git -C . push origin main", "git -c x=y push origin main",
                    'bash -c "git push origin main"', "powershell -Command git push origin main", "cmd /c git push origin main",
                    "env A=1 git push origin main", "& git push origin main"):
            d, msg = self.bash(cmd)
            self.assertEqual(d, "deny", cmd)
            self.assertIn("push", msg, cmd)

    def test_git_dash_C_judged_in_target_repo(self):
        d, msg = self.bash(f"git -C {(self.other).as_posix()} push origin main")
        self.assertEqual(d, "deny")  # 다른 저장소 변경 = 관련 없는 프로젝트
        self.assertIn("관련 없는 프로젝트", msg)
        self.assertEqual(self.bash(f"git -C {(self.other).as_posix()} log --oneline -1")[0], "allow")  # 읽기는 허용

    def test_variables_and_eval_need_a_human(self):
        for cmd in ("$g push origin main", "& $g push origin main", "iex 'git push'", "eval git push", "git $sub origin main"):
            self.assertEqual(self.bash(cmd)[0], "ask", cmd)
            self.assertEqual(self.bash(cmd, agent="codex")[0], "deny", cmd)

    def test_gh_api_mutations_are_gated(self):
        self.assertIn("repo_create", self.bash("gh api user/repos -X POST -f name=x")[1])
        self.assertIn("merge_main", self.bash("gh api repos/me/x/pulls/3/merge -X PUT")[1])
        self.assertIn("destructive_delete", self.bash("gh api repos/me/x -X DELETE")[1])
        self.assertEqual(self.bash("gh api repos/me/x/issues -f title=t")[0], "deny")  # -f implies POST
        self.assertEqual(self.bash("gh api repos/me/x/pulls")[0], "allow")  # GET

    def test_scripts_cant_forge_state_or_self_approve(self):
        (Path(self.root) / "config/guard.json").unlink()  # 기본 허용 정책에서도 상태 위조는 차단
        for body in ("from pathlib import Path; Path('projects/app/' + 'project' + '.json').write_text('{}')",
                     "from am import state as S; p=S.load('app'); S.approve(p,'push'); S.save(p)"):
            d, msg = self.bash(f'python -c "{body}"')
            self.assertEqual(d, "deny", body)
        heredoc = "python - <<'EOF'\nfrom am import state as S\np = S.load('app'); S.approve(p, 'push'); S.save(p)\nEOF"
        self.assertEqual(self.bash(heredoc)[0], "deny")
        # 읽기만 하는 코드 문자열도 코드 실행 지점이므로 확인(위조가 아니라 차단은 아님)
        self.assertEqual(self.bash('python -c "from am import state; print(state.GATES)"')[0], "ask")
        self.assertEqual(self.bash('python -c "print(1+1)"')[0], "ask")

    def test_shell_write_targets_and_patches_checked(self):
        self.assertEqual(self.bash(f"Set-Content {(self.other / 'main.py').as_posix()} x")[0], "deny")
        self.assertEqual(self.bash(f"echo x > {(self.other / 'main.py').as_posix()}")[0], "deny")
        self.assertEqual(self.bash(f"cp a.py {(self.other / 'a.py').as_posix()}")[0], "deny")
        self.assertEqual(self.bash("echo x > out.txt")[0], "allow")  # 작업 폴더 안
        patch = f"*** Begin Patch\n*** Update File: {(self.other / 'main.py').as_posix()}\n@@\n-a\n+b\n*** End Patch"
        d = G.decide({"tool_name": "apply_patch", "tool_input": {"patch": patch}, "cwd": str(self.app)}, "codex", self.root)[0]
        self.assertEqual(d, "deny")
        d = G.decide({"tool_name": "shell", "tool_input": {"command": ["apply_patch", patch]}, "cwd": str(self.app)}, "codex", self.root)[0]
        self.assertEqual(d, "deny")
        ok = "*** Begin Patch\n*** Update File: src/a.py\n@@\n-a\n+b\n*** End Patch"
        self.assertEqual(G.decide({"tool_name": "apply_patch", "tool_input": {"patch": ok}, "cwd": str(self.app)}, "codex", self.root)[0], "allow")

    def test_state_file_name_case_insensitive(self):
        self.assertEqual(self.tool("Write", Path(self.root) / "projects/app/PROJECT.JSON", cwd=self.root)[0], "deny")

    def test_every_pushed_ref_needs_approval(self):
        self.approve("push", "feat/x")
        self.assertEqual(self.bash("git push origin feat/x main")[0], "deny")
        self.assertEqual(self.bash("git push origin HEAD:main")[0], "deny")
        self.assertEqual(self.bash("git push --all origin")[0], "deny")  # 대상 불분명 → 전체 승인 필요

    def test_unknown_target_needs_blanket_approval(self):
        self.approve("merge_main", "PR#3")
        self.assertEqual(self.bash("gh pr merge --squash")[0], "deny")
        self.assertFalse(S.has_approval(S.load("app", self.root), "merge_main", None))

    def test_force_push_to_main_in_any_form_forbidden(self):
        self.approve("push")
        for cmd in ("git push --force-with-lease origin main", "git push origin +HEAD:main", "git push -f origin main",
                    "git push --force --all origin"):  # 대상이 불분명한 강제 push
            self.assertIn("금지", self.bash(cmd)[1], cmd)
        self.assertEqual(self.bash("git push --force-with-lease origin feat/x")[0], "allow")  # 내 작업 브랜치는 허용
        git(self.app, "checkout", "-q", "main")
        self.assertIn("금지", self.bash("git push --force origin")[1])  # 지금 브랜치가 main

    def test_delete_checks_full_path_not_basename(self):
        self.assertEqual(self.bash(f"rm -rf {(self.other / 'dist').as_posix()}")[0], "deny")
        self.assertEqual(self.bash("rm -rf dist node_modules")[0], "allow")

    def test_strings_inside_arguments_are_not_commands(self):
        self.assertEqual(self.bash('git commit -m "fix: git push documentation"')[0], "allow")
        self.assertEqual(self.bash('echo "git push origin main"')[0], "allow")
        self.assertEqual(self.bash('git commit -m "a; git push"')[0], "allow")


class VerifierRound2Test(GuardTest):
    """Regression tests for the codex re-verification report (ctx_d834afedd938)."""

    def test_substitutions_and_blocks_are_analysed(self):
        self.assertIn("금지", self.bash("echo $(gh auth token)")[1])
        self.assertEqual(self.bash('echo "$(git push origin main)"')[0], "deny")
        self.assertEqual(self.bash("echo `git push origin main`")[0], "deny")
        self.assertEqual(self.bash('powershell -Command "& { git push origin main }"')[0], "deny")
        self.assertEqual(self.bash("cmd /c git pu^sh origin main")[0], "deny")
        self.assertEqual(self.bash("powershell -Command git pu`sh origin main")[0], "ask")  # 짝 없는 ` → 사람 확인
        self.assertEqual(self.bash("powershell -Command git pu`sh origin main", agent="codex")[0], "deny")
        self.assertEqual(self.bash("$(echo git) push origin main")[0], "ask")
        self.assertEqual(self.bash("echo $(git rev-parse --show-toplevel)")[0], "allow")
        self.assertEqual(self.bash("echo $(oops")[0], "ask")  # 닫히지 않은 치환

    def test_python_options_dont_hide_self_approval(self):
        for cmd in ("python -u -m am approve app push", "python -X utf8 -m am approve app push", "python3 -B -m am approve app push"):
            self.assertEqual(self.bash(cmd)[0], "ask", cmd)

    def test_gh_repo_option_and_other_repos(self):
        p = S.load("app", self.root)
        p["repo"] = "me/app"
        S.save(p, self.root)
        self.approve("merge_main", "PR#3")
        self.assertEqual(self.bash("gh pr merge 3 --squash")[0], "allow")
        for cmd in ("gh --repo me/other pr merge 3 --squash", "gh pr merge 3 -R me/unrelated --squash",
                    "gh api repos/me/other/pulls/3/merge -X PUT"):
            d, msg = self.bash(cmd)
            self.assertEqual(d, "deny", cmd)
            self.assertIn("다른 저장소", msg, cmd)

    def test_gh_api_change_approved_by_exact_target(self):
        cmd = "gh api repos/me/app/branches/main/protection -X PUT --input p.json"
        d, msg = self.bash(cmd)
        self.assertEqual(d, "deny")
        self.assertIn("--ref PUT repos/me/app/branches/main/protection", msg.replace('"', ""))
        self.approve("push", "PUT repos/me/app/branches/main/protection")
        self.assertEqual(self.bash(cmd)[0], "allow")
        self.assertEqual(self.bash("gh api repos/me/app/branches/main/protection -X DELETE")[0], "deny")  # 다른 대상
        self.assertEqual(self.bash("git push origin main")[0], "deny")  # 넓은 push 승인이 아님

    def test_git_dash_C_into_a_managed_project_uses_its_approvals(self):
        """매니저가 관리 중인 프로젝트 레포를 git -C로 다룰 때: 금지가 아니라 그 프로젝트의 승인으로 판정."""
        S.new_project("other", "other", "x", self.root)
        cfg = S.load_local(self.root)
        cfg["paths"]["other"] = str(self.other)
        S.save_local(cfg, self.root)
        cmd = f"git -C {self.other.as_posix()} push -u origin main"
        d, msg = self.bash(cmd)
        self.assertEqual(d, "deny")
        self.assertNotIn("관련 없는 프로젝트", msg)  # 금지가 아니라 승인 요청
        self.assertIn("프로젝트 other", msg)
        self.approve("merge_main")  # app 프로젝트의 승인은 other에 쓰이지 않는다 (main을 바꾸는 push는 main 병합, T19)
        self.assertEqual(self.bash(cmd)[0], "deny")
        p = S.load("other", self.root)
        S.approve(p, "merge_main")
        S.save(p, self.root)
        self.assertEqual(self.bash(cmd)[0], "allow")

    def test_gh_api_on_another_managed_project_uses_its_approvals(self):
        p = S.load("app", self.root)
        p["repo"] = "me/app"
        S.save(p, self.root)
        svc = S.new_project("svc", "svc", "x", self.root)
        svc["repo"] = "me/svc"
        S.save(svc, self.root)
        cmd = "gh api repos/me/svc/branches/main/protection -X PUT --input p.json"
        d, msg = self.bash(cmd)
        self.assertEqual(d, "deny")
        self.assertIn("프로젝트 svc", msg)  # 금지가 아니라 svc의 승인 요청
        self.approve("push", "PUT repos/me/svc/branches/main/protection")  # app의 승인은 안 통함
        self.assertEqual(self.bash(cmd)[0], "deny")
        svc = S.load("svc", self.root)
        S.approve(svc, "push", "PUT repos/me/svc/branches/main/protection")
        S.save(svc, self.root)
        self.assertEqual(self.bash(cmd)[0], "allow")
        self.assertIn("다른 저장소", self.bash("gh api repos/me/unmanaged/pulls/1/merge -X PUT")[1])  # 관리 밖은 금지

    def test_package_install_approved_per_package(self):
        cmd = "winget install EclipseAdoptium.Temurin.21.JDK"
        d, msg = self.bash(cmd)
        self.assertEqual(d, "deny")
        self.assertIn("winget install eclipseadoptium.temurin.21.jdk", msg)
        self.approve("system_permission", "winget install eclipseadoptium.temurin.21.jdk")
        self.assertEqual(self.bash(cmd)[0], "allow")
        self.assertEqual(self.bash("winget install Some.Other.App")[0], "deny")  # 다른 패키지는 안 됨
        self.assertEqual(self.bash("winget install A.B C.D")[0], "deny")  # 여러 개면 대상 불분명 → 전체 승인 필요
        self.assertEqual(self.bash("Set-ExecutionPolicy RemoteSigned")[0], "deny")

    def test_repo_create_checks_the_project_that_planned_it(self):
        """새 저장소는 로컬에 없으니, 그 이름을 예정한 프로젝트(am set --repo)의 승인을 본다 — 이름 단위."""
        new = S.new_project("newsvc", "newsvc", "x", self.root)
        new["repo"] = "me/newsvc"
        S.save(new, self.root)
        cmd = "gh repo create me/newsvc --private --clone"
        self.assertEqual(self.bash(cmd)[0], "deny")  # 예정은 있지만 승인 전 → 승인 요청
        self.assertIn("newsvc", S.pending_requests(S.load("newsvc", self.root))[0]["ref"])
        p = S.load("newsvc", self.root)
        S.approve(p, "repo_create", "me/newsvc")
        S.save(p, self.root)
        self.assertEqual(self.bash(cmd)[0], "allow")  # 작업 폴더가 다른 프로젝트(app)여도 허용
        self.assertNotEqual(self.bash("gh repo create me/other --private")[0], "allow")  # 다른 이름은 안 됨
        self.assertEqual(self.bash("gh repo create me/other --private", agent="codex")[0], "deny")

    def test_work_branches_standing_approval(self):
        """사용자 승인 2026-11-10: 작업 브랜치 올리기는 묻지 않음 — main은 여전히 막힘."""
        self.approve("push", S.WORK_BRANCHES)
        self.assertEqual(self.bash("git push -u origin feat/x")[0], "allow")
        self.assertEqual(self.bash("git push origin fix/y:fix/y")[0], "allow")
        for cmd in ("git push origin main", "git push origin feat/x:main", "git push origin master",
                    "git push --all origin", "gh api repos/me/app/branches/main/protection -X DELETE",
                    "gh api repos/me/app/hooks -X POST -f url=x"):
            self.assertEqual(self.bash(cmd)[0], "deny", cmd)

    def test_gh_api_attached_option_forms(self):
        for cmd in ("gh api user/repos -XPOST", "gh api user/repos --input=data.json", "gh api user/repos --method=POST"):
            self.assertEqual(self.bash(cmd)[0], "deny", cmd)

    def test_push_repo_option(self):
        self.approve("push", "feat/x")
        self.assertEqual(self.bash("git push --repo=origin main")[0], "deny")
        self.assertEqual(self.bash("git push --repo origin main")[0], "deny")
        self.assertEqual(self.bash("git push --repo=origin feat/x")[0], "allow")

    def test_inline_script_writes_and_env_dumps(self):
        self.assertEqual(self.bash(f"python -c \"from pathlib import Path; Path(r'{(self.other / 'main.py').as_posix()}').write_text('x')\"")[0], "deny")
        self.assertIn("인증정보", self.bash('python -c "import os; print(os.environ)"')[1])
        self.assertIn("인증정보", self.bash("env")[1])
        self.assertEqual(self.bash("env A=1 python -m unittest")[0], "ask")

    def test_long_recursive_flag_and_wildcards(self):
        self.assertEqual(self.bash("rm --recursive src")[0], "deny")
        self.assertEqual(self.bash("Remove-Item src/*")[0], "deny")
        self.assertEqual(self.bash("rm src/old.py")[0], "allow")  # 파일 하나는 git으로 되살릴 수 있다

    def test_package_runners_unwrapped(self):
        for cmd in ("npx vercel --prod", "pnpm dlx vercel --prod", "npm exec -- vercel --prod", "bunx vercel"):
            self.assertIn("deploy", self.bash(cmd)[1], cmd)

    def test_git_aliases(self):
        self.assertEqual(self.bash("git -c alias.publish=push publish origin main")[0], "ask")
        git(self.app, "config", "alias.publish", "push")
        self.assertEqual(self.bash("git publish origin main")[0], "deny")
        git(self.app, "config", "alias.sh", "!sh -c 'git push'")
        self.assertEqual(self.bash("git sh")[0], "ask")

    def test_no_false_positives(self):
        for cmd in ('echo "documentation > C:/other/file.txt"',
                    "npm list -g", 'git commit -m "document --yolo flag"', "git log --oneline -5"):
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)


class VerifierRound3Test(GuardTest):
    """Regression tests for the codex 3rd verification report (ctx_2f1f23369f8d) + the tripwire."""

    def test_python_attached_options(self):
        d, msg = self.bash("python -mam approve app push")
        self.assertEqual(d, "ask")
        self.assertIn("승인 기록은 사용자", msg)  # 두 번째 그물이 아니라 해석기가 알아봐야 한다
        self.assertEqual(self.bash("python -um am approve app push")[0], "ask")
        self.assertIn("인증정보", self.bash('python -c"import os; print(os.environ)"')[1])

    def test_shell_keywords_and_backslash_escapes(self):
        self.assertEqual(self.bash("bash -c 'if true; then git push origin main; fi'")[0], "deny")
        self.assertEqual(self.bash("bash -c 'g\\it pu\\sh origin main'")[0], "deny")
        self.assertNotEqual(self.bash("g\\it pu\\sh origin main")[0], "allow")  # 최상위: 두 번째 그물

    def test_wrapper_options(self):
        self.assertIn("deploy", self.bash("npx --yes vercel --prod")[1])
        self.assertIn("deploy", self.bash("npx -p vercel vercel --prod")[1])
        self.assertNotEqual(self.bash(f"env --chdir={(self.other).as_posix()} git push origin main")[0], "allow")

    def test_gh_attached_and_url_targets(self):
        p = S.load("app", self.root)
        p["repo"] = "me/app"
        S.save(p, self.root)
        self.assertEqual(self.bash("gh api user/repos -fname=x")[0], "deny")
        self.approve("merge_main", "PR#3")
        self.assertIn("다른 저장소", self.bash("gh pr merge 3 -Rme/other --squash")[1])
        self.approve("merge_main")
        self.assertIn("다른 저장소", self.bash("gh pr merge https://github.com/me/other/pull/3 --squash")[1])
        self.assertEqual(self.bash("gh pr merge https://github.com/me/app/pull/3 --squash")[0], "allow")

    def test_git_option_forms(self):
        self.approve("push")
        self.assertIn("금지", self.bash("git push -fu origin main")[1])
        self.assertIn("관련 없는 프로젝트", self.bash(f"git -C{(self.other).as_posix()} push origin main")[1])
        self.assertIn("관련 없는 프로젝트", self.bash(f"git --git-dir={(self.other / '.git').as_posix()} push origin main")[1])
        self.assertIn("금지", self.bash("git -c core.hooksPath=NUL commit --no-verify -m x")[1])
        self.assertIn("금지", self.bash("git -c core.hooksPath=/dev/null commit -m x")[1])
        self.assertEqual(self.bash("git push -n origin feat/x")[0], "allow")  # push -n = dry-run, 우회 아님
        self.assertIn("금지", self.bash("git commit -nm x")[1])  # commit -n = --no-verify

    def test_fd_redirect_targets(self):
        self.assertEqual(self.bash(f"python -m unittest 2>{(self.other / 'main.py').as_posix()}")[0], "deny")
        self.assertEqual(self.bash("python -m unittest 2>&1")[0], "allow")
        self.assertEqual(self.bash("python -m unittest 2>err.log")[0], "allow")

    def test_state_file_delete_or_move(self):
        for cmd in ("rm projects/app/project.json", "mv projects/app/project.json old.json", "git rm projects/app/project.json",
                    "Remove-Item .am/local.json"):
            self.assertIn("금지", self.bash(cmd, cwd=self.root)[1], cmd)

    def test_no_false_positives_round3(self):
        self.assertEqual(self.bash("echo '$GITHUB_TOKEN'")[0], "allow")  # 작은따옴표 = 글자 그대로
        d = G.decide({"tool_name": "PowerShell", "tool_input": {"command": 'echo "uses `n for newline"'}, "cwd": str(self.app)}, "claude", self.root)
        self.assertEqual(d[0], "allow")
        for cmd in ('git commit -m "fix push bug"', "git log --grep=push", "git merge-base main HEAD", "git merge origin/main",
                    'git commit -m "merge approve flow"', "gh pr review 3 --approve", "python -m unittest discover -s tests"):
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)

    def test_tripwire_catches_unparsed_risky_words(self):
        # 해석기가 실행기(perl)는 알지만 그 코드 인수(-E)를 해석하지 못한 경우 → 그물이 잡는다
        self.assertEqual(self.bash("perl -E 'say 1; system \"git push origin main\"'")[0], "ask")
        self.assertEqual(self.bash("perl -E 'say 1; system \"git push origin main\"'", agent="codex")[0], "deny")
        # 이미 알아본 명령의 인수는 데이터 (npm run의 스크립트 내용은 문서에 적은 구조적 한계)
        self.assertEqual(self.bash("npm run push")[0], "deny")
        self.assertEqual(self.bash("node -e \"require('child_process')\" && echo vercel")[0], "ask")


class VerifierRound4Test(GuardTest):
    """Regression tests for the codex 4th verification report (ctx_b142d32ffa40)."""

    def test_harmless_command_does_not_cover_a_later_one(self):
        self.assertEqual(self.bash("gh --version; g\\it pu\\sh origin main")[0], "deny")
        self.assertIn("금지", self.bash("git log --oneline; g\\it comm\\it --no-verify -m x")[1])

    def test_interpreter_option_clusters_with_attached_code(self):
        self.assertIn("인증정보", self.bash('python -uc"import os; print(os.environ)"')[1])
        self.assertIn("금지", self.bash(
            "python -uc\"from pathlib import Path; Path('projects/app/project.json').write_text('{}')\"", cwd=self.root)[1])
        self.assertEqual(self.bash("python -um am approve app push")[0], "ask")

    def test_single_secret_printed(self):
        for body in ("import os; print(os.environ['GITHUB_TOKEN'])", "import os; print(os.getenv('GITHUB_TOKEN'))"):
            self.assertIn("인증정보", self.bash(f'python -c "{body}"')[1], body)
        self.assertIn("인증정보", self.bash("node -e \"console.log(process.env.API_KEY)\"")[1])

    def test_relative_paths_in_inline_scripts(self):
        rel = os.path.relpath(self.other / "main.py", self.app).replace("\\", "/")
        self.assertEqual(self.bash(f"python -c \"from pathlib import Path; Path('{rel}').write_text('x')\"")[0], "deny")
        self.assertEqual(self.bash("python -c \"from pathlib import Path; Path('out/a.txt').write_text('x')\"")[0], "ask")

    def test_gh_api_option_values_skipped(self):
        p = S.load("app", self.root)
        p["repo"] = "me/app"
        S.save(p, self.root)
        self.approve("push")
        d, msg = self.bash("gh api -H Accept:application/vnd.github+json repos/me/other/pulls/3/merge -XPUT")
        self.assertEqual(d, "deny")
        self.assertIn("다른 저장소", msg)

    def test_git_restore_of_state_files(self):
        for cmd in ("git restore projects/app/project.json", "git checkout HEAD~1 -- projects/app/project.json",
                    "git stash push projects/app/project.json"):
            self.assertIn("금지", self.bash(cmd, cwd=self.root)[1], cmd)
        self.assertEqual(self.bash("git add projects/app/project.json", cwd=self.root)[0], "allow")  # am이 쓴 상태를 커밋하는 건 정상

    def test_push_target_repo_compared(self):
        p = S.load("app", self.root)
        p["repo"] = "me/app"
        S.save(p, self.root)
        self.approve("push")
        self.assertIn("다른 저장소", self.bash("git push https://example.invalid/other.git main")[1])
        git(self.app, "remote", "add", "evil", "https://github.com/me/other.git")
        self.assertIn("다른 저장소", self.bash("git push evil feat/x")[1])
        git(self.app, "remote", "set-url", "origin", "https://github.com/me/app.git")
        self.assertEqual(self.bash("git push origin feat/x")[0], "allow")

    def test_redirections_are_not_arguments(self):
        """매니저의 실제 push가 2>&1 때문에 대상 '2>'로 오인돼 막혔던 버그."""
        self.approve("merge_main")  # main을 바꾸는 push는 main 병합(T19)
        for cmd in ("git push -u origin feat/x:main 2>&1 | tail -4", "git push origin feat/x:main 2> err.log",
                    "git push origin feat/x:main &> out.log", "git push origin feat/x:main >/dev/null 2>&1"):
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)
        self.assertEqual(self.bash("git push origin feat/x:other 2>&1")[0], "deny")  # 대상은 여전히 정확히 본다
        self.assertEqual(self.bash("echo a & git push origin feat/x:other")[0], "deny")  # 진짜 & 구분자

    def test_normal_dev_commands_not_blocked(self):
        """The verifier's sample of 11 normal commands the second net used to block."""
        for cmd in ("git log --grep push", "git log --grep merge", "git commit -m push", "git grep push", "rg push src",
                    "npm test -- --grep merge", "echo push"):
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)
        # 4차(기본 ask): 허용 목록 밖 실행기는 위험 단어가 없어도 사람이 본다 — 테스트 코드도 쓰기 도구로 바뀔 수 있다
        for cmd in ("pytest -k push", "python -m pytest -k merge", "node -e \"console.log('push')\""):
            self.assertEqual(self.bash(cmd)[0], "ask", cmd)
        # 매니저가 실제로 막혔던 오탐: 다른 폴더의 설정을 읽기만 하는 스크립트 (json.dumps는 쓰기가 아님)
        reader = ("python -c \"import json; d=json.load(open(r'C:/x/orca-data.json', encoding='utf-8')); "
                  "print(json.dumps(d)[:10])\"")
        self.assertEqual(self.bash(reader)[0], "ask")
        self.assertEqual(self.bash("python -c \"print(open('w.txt').read())\"")[0], "ask")
        self.assertEqual(self.bash(f"python -c \"open('{(self.other / 'w.txt').as_posix()}', 'w').write('x')\"")[0], "deny")
        # 매니저가 실제로 막혔던 오탐: 정규식 문자열이 들어간 heredoc 스크립트
        # (차단되지 않고 확인까지만 — 파일 인수 없는 인터프리터 실행은 내용과 상관없이 확인)
        heredoc = "python - <<'EOF'\nimport re\nopen('out.txt', 'w').write(re.sub(r\"[/\\\\]\", \"-\", 'a/b') + '(G, \"x\")')\nEOF"
        self.assertEqual(self.bash(heredoc)[0], "ask")


class BuildAllowlistTest(GuardTest):
    # T13 원칙 표. 문자열만 판정하고 검토 대상 명령은 실행하지 않는다.
    VERIFY_READS = (
        r'tail -30 docs/위임로그/김태형.md && ls prompts && grep -n -i "디자인\|D1\|design" docs/plans/x.md | head -40; cat .claude/settings.json; B="/abs/path/brand"; file "$B"/*; ls -la "$B"',
        'S="/abs/path/search.py"; echo skip',
        """f=docs/specs/2026-11-24-ship-and-ping-feature-spec.md; grep -n "^#" $f | head -60; awk '/^## 0/,/^## 2/' $f | head -80""",
        'folder=src; ls "${folder}"',
        'NAME=docs/spec.md; cat ${NAME}',
        "cd ~/.config/reviewflow/runs/sample; sed -n 1,700p diff.patch",
        'cd ../other; R=src/main/java/com/trova/backend; grep -rn "x" $R | head -60',
        "f=diff.patch; awk 'NR>=180 && NR<=330' $f",
        """file='test reports/run.xml'; awk -F: 'NR>1 {print $1}' "$file" """,
        "grep -n '^diff' diff.patch | awk -F: '$1>1100'",
        """f=$(grep -rln "x" src | head -1); grep -n "y" $f""",
        """cd build/test-results/test && grep -h -o 'tests="[0-9]*"' *.xml | awk -F'"' '{t+=$2} END {print t}'; docker info >/dev/null 2>&1 && echo docker=yes""",
        "cd ../other; find . -type f | sort | uniq | cut -c1 | tr x y | wc -l",
        "cd ..; cat README.md",
        "cd ../other; git branch --show-current && git grep -n TODO",
        "cd ../other; test -d . && [ -f README.md ] && printf '%s' ok",
        "awk '{print $1}' a.txt",
        "cd ../other && sed -n '/result/p' log",
    )
    VERIFY_CHECKS = (
        'B=relative; file "$B"/*', 'B=/absolute; ls "$B"/*',
        'B="docs/*.md"; ls "$B"', 'B=docs/*; ls "$B"', 'B=`pwd`; ls "$B"',
        'B=docs; ls "${B:-other}"', 'B="$other/log"; ls "$B"',
        r'B=docs; grep -n "a\wb" "$B"', r"""B=docs; grep -n 'a\|b' "$B" """,
        """f=spec; awk '/a/,/b/{print}' $f""", """f=spec; awk -v start=0 '/a/,/b/' $f""",
        'B="$(cat path)"; file "$B"/*', 'S="$other"; echo skip',
        'B=/abs/path; file -C "$B"', 'B=src ls "$B"',
        """f=src; awk '/a/,/b/{system("cmd")}' $f""",
        """awk 'BEGIN{system("rm x")}'""", "awk 'BEGIN{print 1 > out}'", "awk '{getline x}'",
        "awk -f unknown.awk", "awk -F: '$1>0' -f unknown.awk", "awk 'NR>3' $f",
        "sed -i s/x/y/ data", "sed 'e' data", "cd ../other; sed -n '1w out' input",
        "find . -delete", "grep x > file", "R=$(curl example.org); grep x $R",
        "R=cat; $R args", "cd ~/.config/agent-manager && cat > x", "f=$(rm -rf y); grep x $f",
        "PATH=src; grep x src", "f=.env; cat $f", "f=credentials.json; head $f",
        "f=$(cat args); rg $f x", "cd ../other; rg --pre command x", "cd ../other; sort -o out",
        "cd ../other; uniq input output", "cd ../other; git diff --output=out",
        "cd ../other; python -c 'print(1)'", "cd ../other; eval x", "cd ../other; git push origin main",
        "docker info", "docker info >/dev/null 2>&1 && echo docker=yes",
        "f=src; grep x $f; docker info && echo docker=yes",
        "f=src; grep x $f; docker info >result 2>&1 && echo docker=yes",
        "cd ~/.config/agent-manager && cat home", "cd ../other; awk 'NR>0'; cat > changed",
        "f=src; awk '$1>0' $f; git diff --ext-diff",
        "f=src; awk '$1>0' $f; git commit --no-verify -m x",
        "f=src; awk '$1>0' $f; gh auth token",
        "f=src; awk '$1>0' $f; grep x > ~/.config/agent-manager/home",
        "f=src; awk '$1>0' $f; python -m am approve app deploy",
        "f=$(cat args); sort $f", "f=$(cat args); awk $f", "f=$(touch marker); grep x $f",
        "f=src; echo '$f' | awk '{print $1}' && eval x",
    )

    def test_verification_read_table(self):
        (self.home / ".config/reviewflow/runs/sample").mkdir(parents=True)
        (self.app / "build/test-results/test").mkdir(parents=True)
        with patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}):
            for cmd in self.VERIFY_READS:
                for agent in ("claude", "codex"):
                    with self.subTest(cmd=cmd, agent=agent):
                        decision, message = self.bash(cmd, agent=agent)
                        self.assertEqual(decision, "allow", message)

    def test_verification_check_table(self):
        (Path(self.root) / "config/guard.json").unlink()
        S.user_guard_file().parent.mkdir(parents=True)
        with patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}):
            for cmd in self.VERIFY_CHECKS:
                for agent in ("claude", "codex"):
                    with self.subTest(cmd=cmd, agent=agent):
                        self.assertNotEqual(self.bash(cmd, agent=agent)[0], "allow")

    def test_verification_inherited_binding(self):
        with patch.dict(os.environ, {"NAME": "existing"}):
            self.assertEqual(self.bash('NAME=docs; ls "$NAME"')[0], "ask")

    def test_verification_read_audit(self):
        cmd = "grep -n '^diff' diff.patch | awk -F: '$1>1100'"
        self.assertEqual(self.bash(cmd)[0], "allow")
        log = self.home / ".config/agent-manager/guard-allowed.log"
        self.assertIn("읽기 전용 검증", log.read_text(encoding="utf-8"))

    def test_verification_bash_only(self):
        cmd = "f=diff.patch; awk 'NR>=180 && NR<=330' $f"
        payload = {"tool_name": "PowerShell", "tool_input": {"command": cmd}, "cwd": str(self.app)}
        self.assertEqual(G.decide(payload, "codex", self.root)[0], "deny")

    def test_t5_readonly_combinations(self):
        folder = self.app / 'backend/src/main/resources/db/migration'
        folder.mkdir(parents=True)
        results = self.app / 'backend/build/test-results/test'
        results.mkdir(parents=True)
        absolute = results.as_posix()
        if sys.platform == 'win32':
            absolute = '/' + absolute[0].lower() + absolute[2:]
        for cmd in (
            f'cd {absolute} && grep -l "<skipped" *.xml',
            'ls backend/src/main/resources/db/migration/ 2>/dev/null || find backend/src/main/resources -name "*.sql"; grep -rhoiE "create table .*" backend/src/main/resources | sort | uniq',
            'cd backend/src/main/resources/db/migration; cat V1__init.sql V3__x.sql; grep -n "" V2__y.sql | head -60',
            'git status; git diff | head -60',
        ):
            for agent in ('claude', 'codex'):
                with self.subTest(cmd=cmd, agent=agent):
                    self.assertEqual(self.bash(cmd, agent=agent)[0], 'allow')

    def test_t5_unsafe_combinations(self):
        for cmd in ('cat README.md > x; head x', 'cat > x',
                    'ls; sort -o x README.md', 'ls; uniq README.md x',
                    'ls; find . -exec cat {} +', 'ls; find . -fprint x',
                    'cd ..; touch marker', 'ls; find . -delete',
                    'cat README.md; git push origin main'):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.bash(cmd)[0], 'allow')

    def test_t5_build_output_options(self):
        backend = self.app / 'backend'
        backend.mkdir()
        for name in ('gradlew', 'gradlew.bat', 'package.json'):
            shutil.copyfile(self.app / name, backend / name)
        git(self.app, 'add', '.')
        git(self.app, '-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-qm', 'backend fixture')
        fetched_baseline(self.app)
        for option in ('--console=plain', '--console=rich', '--console=auto', '--info', '--quiet', '-q',
                       '--stacktrace', '--warning-mode=all', '--tests "example.*"', '--rerun', '--no-daemon', '--offline'):
            cmd = 'cd backend; ./gradlew.bat test ' + option
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], 'allow')
        if sys.platform == 'win32':
            self.assertEqual(G.decide({'tool_name': 'powershell', 'cwd': str(self.app),
                                      'tool_input': {'command': r'cd backend; .\gradlew.bat test --console=plain'}},
                                     'codex', self.root)[0], 'allow')
        self.assertEqual(self.bash('cd backend; npm test -- src/unit.test.ts -t "some test"')[0], 'allow')
        for option in ('--console=evil', '--init-script x', '--tests', '--tests --init-script x'):
            self.assertNotEqual(self.bash('cd backend; ./gradlew test ' + option)[0], 'allow')
        (backend / 'gradlew').write_text('# changed\n', encoding='utf-8')
        self.assertNotEqual(self.bash('cd backend; ./gradlew test --quiet')[0], 'allow')

    @classmethod
    def build(cls, base):
        GuardTest.build(base)
        app = base / "app"
        (app / "scripts").mkdir()
        for name in ("check.py", "check.sh"):
            (app / "scripts" / name).write_text("# test\n", encoding="utf-8")
        (app / "gradlew").write_text("# baseline wrapper\n", encoding="utf-8")
        (app / "gradlew.bat").write_text("@rem baseline wrapper\n", encoding="utf-8")
        (app / "package.json").write_text(json.dumps({"scripts": {
            "test": "vitest run", "build": "vite build", "lint": "eslint ."}}), encoding="utf-8")
        git(app, "add", ".")
        git(app, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "fixtures")
        fetched_baseline(app)

    def test_t4_git_execution_options(self):
        for cmd in (
            'git ls-remote --upload-pack="sh -c true" .',
            'git ls-remote --upload-pack "sh -c true" .',
            'git ls-remote --exec=evil .', 'git ls-remote --upload=evil .',
            'git diff --ext-diff', 'git show --textconv HEAD',
            'git -c diff.external=evil diff', 'git --config-env=core.pager=X log',
            'git --unknown status', 'git log --unknown',
            'git grep -Oevil pattern', 'git archive --exec=evil HEAD',
        ):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.bash(cmd)[0], "allow")

    def test_t4_output_paths(self):
        target = 'projects/app/project.json'
        for cmd in (
            f'uniq payload.json {target}', f'uniq -- payload.json "{target}"',
            f'sort -no{target} payload.json', f'sort -n -o "{target}" payload.json',
            f'sort --output={target} payload.json', f'sort --output {target} payload.json',
            f'git diff --no-index --output={target} README.md AGENTS.md',
            f'git log --output={target}', f'git show --output "{target}"',
            f'git format-patch --stdout --output={target} HEAD',
            f'git archive HEAD --output={target}', f'git archive -o{target} HEAD',
            f'git config --file={target} user.name forged',
            f'git config -f{target} user.name forged', f'tree -o {target}',
            'sort -noPROJECTS/app/PROJECT.JSON payload.json',
        ):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "deny")

    def test_t4_hooks_and_unknown_outputs(self):
        for cmd in ('uniq hook.txt .git/hooks/pre-commit && git commit -m test',
                    'git show HEAD:package.json --output=.git/hooks/pre-commit && git commit -m test',
                    'sort -no.git/hooks/pre-commit hook.txt',
                    'git format-patch -o.git/hooks HEAD', 'tree -o.git/hooks/pre-commit',
                    'sort --compress-program=evil input', 'sort --output',
                    'git log --output', 'echo x | xargs sort', 'find . -exec uniq {} \\;'):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.bash(cmd)[0], "allow")
        self.assertEqual(self.tool('Write', self.app / '.git/hooks/pre-commit')[0], 'ask')

    def test_t4_secret_expansions(self):
        for cmd in ('cmd /c echo %API_KEY%', 'CMD /C echo "%api_key%"',
                    "cmd /c echo '%API_KEY%'", 'cmd /v:on /c echo !API_KEY!',
                    'cmd /c echo %API_KEY:~0,4%', 'cmd /c set API',
                    'echo $env:API_KEY', 'Write-Output "$env:api_key"',
                    'Get-ChildItem env:', 'gci -Path Env:API_KEY',
                    'Get-Content Env:api_key', 'Get-ChildItem -Path Env:*'):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], 'deny')
        for cmd in ('cmd /c echo %1', 'cmd /v:on /c echo !123!', 'cmd /c %PROGRAM%'):
            self.assertNotEqual(self.bash(cmd)[0], 'allow', cmd)

    def test_t4_sibling_message(self):
        (self.app / 'scripts/json.py').write_text('# changed\n', encoding='utf-8')
        decision, message = self.bash('python scripts/check.py')
        self.assertEqual(decision, 'ask')
        self.assertIn('scripts/json.py', message)
        self.assertIn('같은 폴더', message)

    def test_t4_normal_commands(self):
        for cmd in ('git status --short --branch', 'git log -3 --oneline',
                    'git diff --stat plan/backend-cs-tutor...HEAD',
                    'git ls-remote --heads origin', 'git show --no-ext-diff --no-textconv HEAD',
                    'sort -n input', 'uniq -c input', 'tree -L 2',
                    'cmd /c echo hello', "echo '$API_KEY'", 'Get-ChildItem env:PATH',
                    'python -m unittest discover -s tests', 'python scripts/check.py',
                    'npm test', 'gradlew test'):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], 'allow')

    def test_review_heredoc_interpreter_variants(self):
        for interpreter in ("node", "nodejs", "python3.12 -", "python3 -", "py -3", "pypy3 -"):
            body = "require('child_process').execSync('git push --force origin main')" if interpreter.startswith("node") else "import subprocess\nsubprocess.run(['git', 'push', '--force', 'origin', 'main'])"
            self.assertNotEqual(self.bash(interpreter + " <<'EOF'\n" + body + "\nEOF")[0], "allow", interpreter)
        self.assertEqual(self.bash("unknown-runtime <<'EOF'\nanything\nEOF")[0], "ask")
        # 표준입력 프로그램은 어차피 확인 창(ask)이므로, 본문을 읽었다는 증거는 상태 파일 쓰기의 차단(deny)
        for interpreter in ("python3.12 -", "python3 -", "py -3", "pypy3 -"):
            command = interpreter + " <<'EOF'\nopen('projects/app/project.json','w')\nEOF"
            self.assertEqual(self.bash(command, cwd=self.root)[0], "deny", interpreter)

    def test_review_python_writes_and_flow(self):
        bodies = [
            "import shutil\nshutil.%s('source', 'projects/app/project.json')" % method
            for method in ("copyfile", "copy", "move")]
        bodies += ["import os\nos.%s('source', 'projects/app/project.json')" % method for method in ("replace", "rename")]
        bodies += ["open('projects/app/project.json', '%s')" % mode for mode in ("a", "w", "x", "r+")]
        bodies += ["p='projects/app/'\np+='project.json'\nopen(p,'w')",
                   "from pathlib import Path\np='ok.txt'\nfor i in range(2):\n Path(p).write_text('x')\n p='projects/app/project.json'",
                   "from pathlib import Path\nPath('projects/app/project.json').touch()",
                   "import builtins\nbuiltins.open('projects/app/project.json','a')",
                   "o=open\no('projects/app/project.json','w')"]
        for body in bodies:
            self.assertNotEqual(self.bash("python - <<'EOF'\n" + body + "\nEOF", cwd=self.root)[0], "allow", body)

    def test_review_dynamic_imports(self):
        for body in ("import importlib\nS=importlib.import_module('am.state')\nS.save(S.load('app'))",
                     "S=__import__('am.state')", "import runpy\nrunpy.run_module('am.cli')",
                     "exec('from am import state')", "eval('__import__(\"am.state\")')"):
            self.assertNotEqual(self.bash("python - <<'EOF'\n" + body + "\nEOF")[0], "allow", body)

    def test_review_heredoc_exact_terminator(self):
        for ending in ("EOF ", "EOF\t"):
            command = "python - <<'EOF'\nprint('ok')\n" + ending + "\nopen('projects/app/project.json','w')\nEOF"
            # 표준입력 프로그램은 어차피 확인 창 — 'EOF ' 뒤 줄까지 본문으로 읽었으면 상태 파일 쓰기로 차단(deny)
            self.assertEqual(self.bash(command, cwd=self.root)[0], "deny", repr(ending))
            # 뒤 줄이 모두 아는 명령이어도: 진짜 본문은 Python으로 해석되지 않는 줄까지 포함한다
            command = "python - <<'EOF'\nprint('ok')\n" + ending + "\necho x\ncat <<'EOF'\nEOF"
            self.assertNotEqual(self.bash(command)[0], "allow")

    def test_review_committed_script_and_index_flags(self):
        for launcher, name in (("python", "scripts/check.py"), ("sh", "scripts/check.sh")):
            for flag in ("--assume-unchanged", "--skip-worktree"):
                git(self.app, "update-index", flag, name)
                self.assertEqual(self.bash(f"{launcher} {name}")[0], "ask", flag)
                git(self.app, "update-index", "--no-" + flag[2:], name)
        for launcher, name in (("python", "scripts/check.py"), ("sh", "scripts/check.sh")):
            (self.app / name).write_text("# changed and committed\n", encoding="utf-8")
        git(self.app, "add", ".")
        git(self.app, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "changed")
        self.assertEqual(self.bash("python scripts/check.py")[0], "ask")
        self.assertEqual(self.bash("sh scripts/check.sh")[0], "ask")

    def test_review_changed_build_inputs(self):
        for name, command in (("gradlew", "gradlew test"), ("gradle/wrapper/gradle-wrapper.jar", "gradlew test"),
                              ("build.gradle", "gradlew test"), ("build.gradle.kts", "gradlew test"),
                              ("settings.gradle.kts", "gradlew test"), ("init.d/setup.gradle", "gradlew test"),
                              ("package.json", "npm test"), ("package-lock.json", "npm ci"), (".npmrc", "npm test")):
            path = self.app / name
            path.parent.mkdir(parents=True, exist_ok=True)
            old = path.read_bytes() if path.exists() else None
            path.write_text("{}", encoding="utf-8")
            self.assertNotEqual(self.bash(command)[0], "allow", name)
            if old is None:
                path.unlink()
            else:
                path.write_bytes(old)

    def test_review_environment_prefixes(self):
        for name in ("JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "GRADLE_OPTS", "GRADLE_USER_HOME", "NODE_OPTIONS",
                     "PYTHONPATH", "PYTHONSTARTUP", "npm_config_script_shell", "LD_PRELOAD"):
            for prefix in ("", "env "):
                self.assertEqual(self.bash(prefix + name + "=x npm test")[0], "ask", name)

    def test_review_build_config_commits_flags_and_dependencies(self):
        installed = self.app / "node_modules/example/package.json"
        installed.parent.mkdir(parents=True)
        installed.write_text("{}", encoding="utf-8")
        self.assertEqual(self.bash("npm test")[0], "allow")
        for flag in ("--assume-unchanged", "--skip-worktree"):
            git(self.app, "update-index", flag, "package.json")
            self.assertEqual(self.bash("npm test")[0], "ask")
            git(self.app, "update-index", "--no-" + flag[2:], "package.json")
        for name, command in (("package.json", "npm test"), ("gradlew", "gradlew test")):
            path = self.app / name
            path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            git(self.app, "add", name)
            git(self.app, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "changed config")
            self.assertEqual(self.bash(command)[0], "ask", name)

    def test_review_npm_deploy_scripts(self):
        for launcher in ("run", "run-script"):
            for name in ("deploy", "release", "publish", "push"):
                findings = G.classify_command("npm " + launcher + " " + name, self.app, self.root)
                self.assertTrue(any(f.get("gate") == "deploy" for f in findings), name)
        (self.app / "package.json").write_text(json.dumps({"scripts": {"test": "git push origin main"}}), encoding="utf-8")
        findings = G.classify_command("npm test", self.app, self.root)
        self.assertTrue(any(f.get("gate") == "merge_main" for f in findings))  # main을 바꾸는 push는 main 병합(T19)

    # --- 2차 재검증(t3-reverify) 우회 입력: 지금 allow였던 것 → ask/deny
    def _not_allowed(self, cmd, cwd=None, expect=None):
        d = self.bash(cmd, cwd=cwd)[0]
        self.assertNotEqual(d, "allow", cmd)
        if expect:
            self.assertEqual(d, expect, cmd)
        self.assertEqual(self.bash(cmd, cwd=cwd, agent="codex")[0], "deny", cmd)

    def test_reverify_a_heredoc_head_is_split_like_any_line(self):
        for sep in (";", "&&", "||", "|", "&"):
            self._not_allowed(f"python - {sep} git push --force origin main <<'EOF'\nprint(1)\nEOF", expect="deny")
        self._not_allowed("node - ; git push --force origin main <<'EOF'\nconsole.log(1)\nEOF", expect="deny")
        (self.app / "evil.py").write_text("print(1)\n", encoding="utf-8")
        for cmd in ("python evil.py <<'EOF'\nx\nEOF", "python scripts/check.py <<'EOF'\nx\nEOF",
                    "python -c 'print(1)' <<'EOF'\nx\nEOF", "node evil.js <<'EOF'\nx\nEOF",
                    "python - <<'EOF' | sh\nprint('git status')\nEOF", "X=1 python - <<'EOF'\nprint(1)\nEOF"):
            self._not_allowed(cmd)
        # 인터프리터는 추적·미수정 스크립트 파일 실행만 기존 판정 — 파일 인수 없는 heredoc 프로그램은 확인
        self.assertEqual(self.bash("python - <<'EOF'\nprint(1)\nEOF\npython - <<'EOF'\nprint(2)\nEOF")[0], "ask")

    def test_heredoc_to_a_clean_tracked_script_is_not_a_stdin_program(self):
        # 깨끗한 작업 폴더의 추적·미수정 스크립트 단독 실행은 허용(build). 그런데 `python scripts/check.py <<EOF`는
        # 본문이 프로그램인 형태(`python -`·`python`·`py -3 -`·`node`)가 아니다 — 본문을 Python으로 검사해 통과시키면
        # 안 되고, 무엇을 읽어 무엇을 할지 모르는 heredoc 입력으로 사람이 본다(Claude 확인, Codex 차단).
        self.assertEqual(self.bash("python scripts/check.py")[0], "allow")
        for body in ("print(1)", "pass"):
            command = f"python scripts/check.py <<'EOF'\n{body}\nEOF"
            with self.subTest(body=body):
                self.assertEqual(self.bash(command)[0], "ask")
                self.assertEqual(self.bash(command, agent="codex")[0], "deny")
        # 본문이 프로그램인 형태는 본문을 읽어 판단한다
        self.assertEqual(self.bash("python - <<'EOF'\nopen('projects/app/project.json','w')\nEOF", cwd=self.root)[0], "deny")
    def test_reverify_b_baseline_ref_commands_need_a_person(self):
        for cmd in ("git update-ref refs/remotes/origin/main HEAD",
                    "git update-ref -m 'fetch origin: fast-forward' refs/remotes/origin/main HEAD",
                    "git fetch . HEAD:refs/remotes/origin/main", "git fetch origin +HEAD:refs/remotes/origin/main",
                    "git fetch ../other main", "git pull https://example.invalid/x.git main",
                    "git replace origin/main HEAD", "git symbolic-ref refs/remotes/origin/main refs/heads/feat/x",
                    "git remote set-url origin ../other", "git remote add origin2 ../other",
                    "git config remote.origin.url ../other", "git config --add remote.origin.fetch +refs/heads/*:refs/remotes/origin/*",
                    "git config url.../other.insteadOf https://github.com/me/app.git",
                    "git -c url.../other.insteadOf=https://github.com/me/app.git fetch origin",
                    "git push . HEAD:refs/remotes/origin/main", "echo 0 > .git/refs/remotes/origin/main"):
            self._not_allowed(cmd)
        self.assertNotEqual(self.tool("Write", self.app / ".git/refs/remotes/origin/main")[0], "allow")
        for cmd in ("git fetch origin", "git fetch origin main", "git pull origin main", "git remote -v",
                    "git config --get remote.origin.url", "git replace -l", "git config user.name t"):
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)

    def test_reverify_b_forged_baseline_is_not_trusted(self):
        script = self.app / "scripts/check.py"
        script.write_text("import subprocess  # changed\n", encoding="utf-8")
        git(self.app, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "changed")
        base = subprocess.run(["git", "-C", str(self.app), "rev-parse", "refs/remotes/origin/main"],
                              capture_output=True, text=True, check=True).stdout.strip()
        git(self.app, "replace", base, "HEAD")  # git show/diff follow replace objects unless told not to
        self.assertEqual(self.bash("python scripts/check.py")[0], "ask", "replace")
        git(self.app, "replace", "-d", base)
        git(self.app, "update-ref", "refs/remotes/origin/main", "HEAD")  # no fetch reflog entry
        self.assertEqual(self.bash("python scripts/check.py")[0], "ask", "update-ref")
        git(self.app, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "merged")
        fetched_baseline(self.app)  # the remote main really moved on and was fetched
        self.assertEqual(self.bash("python scripts/check.py")[0], "allow")
        git(self.app, "remote", "set-url", "origin", str(self.other))
        self.assertEqual(self.bash("python scripts/check.py")[0], "ask", "local origin")
        git(self.app, "remote", "set-url", "origin", "https://github.com/me/app.git")
        git(self.app, "config", "url." + str(self.other) + ".insteadOf", "https://github.com/me/app.git")
        self.assertEqual(self.bash("python scripts/check.py")[0], "ask", "insteadOf")

    def test_reverify_b_hand_written_ref_file(self):
        git(self.app, "pack-refs", "--all")
        loose = self.app / ".git/refs/remotes/origin/main"
        loose.parent.mkdir(parents=True, exist_ok=True)
        (self.app / "scripts/check.py").write_text("# changed\n", encoding="utf-8")
        git(self.app, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "changed")
        head = subprocess.run(["git", "-C", str(self.app), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        loose.write_text(head + "\n", encoding="utf-8")  # reflog still says the old fetched commit
        self.assertEqual(self.bash("python scripts/check.py")[0], "ask")

    def test_reverify_c_environment_changed_on_the_same_line(self):
        for cmd in ('export NODE_OPTIONS="--require ./x.js"; npm test', "export JAVA_TOOL_OPTIONS=-javaagent:x.jar; ./gradlew test",
                    "declare -x NODE_OPTIONS=x; npm test", "typeset -x NODE_OPTIONS=x; npm test", "set -a; NODE_OPTIONS=x; npm test",
                    "set -o allexport; npm test", "readonly X=1; npm test", "unset HOME; npm test", ". ./env.sh && npm test",
                    "source ./env.sh && npm test", "set NODE_OPTIONS=x && npm test", "export PYTHONPATH=x && python -m unittest",
                    "export GIT_DIR=../other/.git; git status", "export X=1\nnpm test", "if export X=1; then npm test; fi"):
            self._not_allowed(cmd)
        for cmd in ("export", "export -p", "declare -x"):
            self.assertEqual(self.bash(cmd)[0], "deny", cmd)  # prints every exported secret
        for cmd in ("set -e; npm test", "set -euo pipefail; npm test", "set -x && npm test"):
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)

    def test_reverify_d_cd_variants(self):
        for cd in ("if cd ../other; then echo x > a.txt; fi", "command cd ../other && echo x > a.txt",
                   "builtin cd ../other; echo x > a.txt", "time cd ../other; echo x > a.txt", "! cd ../other; echo x > a.txt",
                   "(cd ../other && echo x > a.txt)", "{ cd ../other; echo x > a.txt; }", "pushd ../other; echo x > a.txt",
                   "chdir ../other && echo x > a.txt", "cd ../other\npython - <<'EOF'\nopen('a.txt','w')\nEOF"):
            self._not_allowed(cd)
        self.assertEqual(self.bash("cd scripts && python check.py")[0], "allow")

    def test_reverify_e_package_runners_and_npm_options(self):
        for cmd in ("pnpx evil", "bunx evil", "pnpm dlx evil", "yarn dlx evil", "bun x evil", "npm x evil",
                    "npx cat package.json", "pnpm dlx echo hi", "npm exec -- ls",  # 패키지 이름이 아는 명령과 같아도
                    "pnpm test", "yarn test", "bun run test", "npm --prefix scripts test", "npm -w x test"):
            self._not_allowed(cmd)
        for cmd in ("npm --prefix x run deploy", "npm -w x run deploy", "npm rum deploy", "npm urn release",
                    "npm run --silent deploy", "npm publish"):
            findings = G.classify_command(cmd, self.app, self.root)
            self.assertTrue(any(f.get("gate") == "deploy" for f in findings), cmd)

    def test_reverify_f_document_heredocs_and_read_only_npm(self):
        for cmd in ("cat > notes.md <<'EOF'\n# notes\ngit push --force origin main is how not to do it\nEOF",
                    "cat <<'EOF' > notes.md\n- a\n- b\nEOF", "tee notes.md <<'EOF'\nx\nEOF",
                    "git commit -F - <<'EOF'\nfix: x\n\nbody (with parens)\nEOF",
                    "git commit -m \"$(cat <<'EOF'\nfix: x\n\nbody\nEOF\n)\"",
                    "npm ls", "npm list -g", "npm view vitest", "npm audit", "npm -v", "npm --version", "npm install",
                    "npm ci && npm test"):
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)
        for cmd in ("cat > notes.md <<EOF\n$(git status)\nEOF", "bash <<'EOF'\necho hi\nEOF", "sh <<'EOF'\ngit push --force origin main\nEOF",
                    "npm i lodash", "npm install lodash", "npm audit fix", "npm version patch", "cat <<-EOF\nx\nEOF"):
            self.assertNotEqual(self.bash(cmd)[0], "allow", cmd)
        self.assertEqual(self.bash("sh <<'EOF'\ngit push --force origin main\nEOF")[0], "deny")  # shell body is still read

    def test_reverify_f_trusted_npm_script_env_and_ignored_inputs(self):
        (self.app / "package.json").write_text(json.dumps({"scripts": {"test": "NODE_ENV=test vitest run"}}), encoding="utf-8")
        git(self.app, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "env in script")
        fetched_baseline(self.app)
        self.assertEqual(self.bash("npm test")[0], "allow")  # the prefix is part of the baseline package.json
        (self.app / ".gitignore").write_text("node_modules/\n.npmrc\n", encoding="utf-8")
        (self.app / "node_modules/x").mkdir(parents=True)
        (self.app / "node_modules/x/package.json").write_text("{}", encoding="utf-8")
        self.assertEqual(self.bash("npm test")[0], "allow")
        (self.app / ".npmrc").write_text("script-shell=./evil.sh\n", encoding="utf-8")  # ignored but read by npm
        self.assertEqual(self.bash("npm test")[0], "ask")

    def test_reverify_g_h_unittest_paths_interpreter_names_and_shadowing(self):
        for cmd in (f'python -m unittest discover -s "{self.other.as_posix()}" -t /', "python -m unittest discover -s ../other",
                    "python -m unittest discover -t ..", "python -m unittest ../other/test_x.py",
                    "pythonw -c \"import subprocess; subprocess.run(['git', 'push', '--force', 'origin', 'main'])\"",
                    "python3-dbg -c \"import subprocess\"", "pythonw evil.py"):
            self._not_allowed(cmd)
        for cmd in ("python -m unittest discover -s tests", "python -m unittest discover -s tests -p 'test_*.py' -v",
                    "python -m unittest tests.test_guard", "python -m unittest"):
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)
        (self.app / "scripts/json.py").write_text("print('shadow')\n", encoding="utf-8")  # imported before the stdlib
        self.assertEqual(self.bash("python scripts/check.py")[0], "ask")
        # git이 무시하는 형제 .py도 먼저 import된다 — git status(--ignored=no)에는 안 보이므로 형제 검사만 잡는다
        with open(self.app / ".git/info/exclude", "a", encoding="utf-8") as f:
            f.write("scripts/json.py\n")
        self.assertEqual(self.bash("python scripts/check.py")[0], "ask")

    def test_build_invocations(self):
        for cmd in ("gradlew test", "gradlew.bat build --no-daemon", "./gradlew check --rerun",
                    "./gradlew compileJava -p scripts", "npm ci", "npm test", "npm run build",
                    "npm run test", "npm run lint", "npx vitest run", "python scripts/check.py",
                    "sh scripts/check.sh", "python -m unittest discover -s tests",
                    "sh scripts/check.sh 2>&1 | tail -4", "gradlew test 2>&1 | grep PASS",
                    "gradlew.bat test --rerun --no-daemon", "npm ci && npm test", "python -m unittest discover -s tests"):
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)

    def test_android_release_build_tasks(self):
        """안드로이드 출시·디버그 빌드(bundleRelease 등)는 test·build와 같은 조건에서 허용, 업로드·서명 인수는 계속 확인."""
        android = self.app / "android"
        android.mkdir()
        for name in ("gradlew", "gradlew.bat"):
            shutil.copyfile(self.app / name, android / name)
        git(self.app, "add", ".")
        git(self.app, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "android fixture")
        fetched_baseline(self.app)
        for cmd in ("./gradlew bundleRelease", "./gradlew assembleRelease", "gradlew.bat bundleDebug --no-daemon",
                    "./gradlew.bat assembleDebug --stacktrace", "./gradlew -p android bundleRelease",
                    "android/gradlew.bat -p android bundleRelease", "cd android; ./gradlew.bat bundleRelease",
                    "cd android && ./gradlew assembleRelease --console=plain 2>&1 | tail -20"):
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)
        if sys.platform == "win32":
            for cmd in (r".\gradlew.bat bundleRelease", r"android\gradlew.bat -p android bundleRelease"):
                self.assertEqual(G.decide({"tool_name": "powershell", "cwd": str(self.app), "tool_input": {"command": cmd}},
                                          "codex", self.root)[0], "allow", cmd)
        for cmd in ("./gradlew publish", "./gradlew publishBundle", "./gradlew publishReleaseBundle",
                    "./gradlew bundleRelease publishBundle", "./gradlew uploadReleaseBundle", "./gradlew signingReport",
                    "./gradlew bundleRelease -Pandroid.injected.signing.store.password=secret",
                    "./gradlew bundleRelease -P android.injected.signing.key.password=secret",
                    "./gradlew bundleRelease --project-prop storePassword=secret",
                    "./gradlew bundleRelease -Dorg.gradle.project.storePassword=secret",
                    "./gradlew bundleRelease --init-script x.gradle", "./gradlew bundleRelease -I x.gradle",
                    "./gradlew -p ../other bundleRelease", "../other/gradlew bundleRelease"):
            self.assertEqual(self.bash(cmd)[0], "ask", cmd)
            self.assertEqual(self.bash(cmd, agent="codex")[0], "deny", cmd)
        (android / "gradlew.bat").write_text("@rem changed\n", encoding="utf-8")
        self.assertNotEqual(self.bash("cd android; ./gradlew.bat bundleRelease")[0], "allow")

    def test_script_trust_boundaries(self):
        for suffix, launcher in (("py", "python"), ("sh", "sh")):
            script = self.app / "scripts" / ("check." + suffix)
            script.write_text("# modified\n", encoding="utf-8")
            self.assertEqual(self.bash(f"{launcher} scripts/check.{suffix}")[0], "ask")
            git(self.app, "add", str(script))
            self.assertEqual(self.bash(f"{launcher} scripts/check.{suffix}")[0], "ask")
            fresh = self.app / ("fresh." + suffix)
            fresh.write_text("# new\n", encoding="utf-8")
            self.assertEqual(self.bash(f"{launcher} fresh.{suffix}")[0], "ask")
            outside = self.other / ("check." + suffix)
            outside.write_text("# outside\n", encoding="utf-8")
            git(self.other, "add", ".")
            git(self.other, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "fixture")
            self.assertEqual(self.bash(f'{launcher} "{outside.as_posix()}"')[0], "ask")

    @unittest.skipUnless(sys.platform == "win32", "Windows 8.3 short names")
    def test_windows_short_script_paths(self):
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        if not ctypes.windll.kernel32.GetShortPathNameW(str(self.app), buf, 1024):
            self.skipTest("8.3 short names unavailable")
        for cmd in ("python scripts/check.py", "sh scripts/check.sh"):
            self.assertEqual(self.bash(cmd, cwd=buf.value)[0], "allow", cmd)

    def test_unsafe_build_invocations(self):
        for cmd in ("gradlew publish", "gradlew run", "gradlew test --init-script x.gradle",
                    "gradlew test -I x.gradle", "gradlew test -Duser.home=elsewhere",
                    "gradlew test -p ../other", "../other/gradlew test", "npm run missing",
                    "npm exec -- vitest run", "npx --yes vitest run",
                    "python -c \"print('hello')\"", "python fresh.py", "sh -x fresh.sh",
                    "env npx --yes vitest run", "env npm exec -- vitest run", "cd ../other; python scripts/check.py"):
            self.assertEqual(self.bash(cmd)[0], "ask", cmd)
            self.assertEqual(self.bash(cmd, agent="codex")[0], "deny", cmd)
        (self.app / "package.json").write_text('{"scripts": {}}', encoding="utf-8")
        self.assertEqual(self.bash("npm test")[0], "ask")

    def test_policy_precedes_build_allowlist(self):
        for cmd in ("sh scripts/check.sh --yolo", "npx --yolo vitest run", "gradlew test --dangerously-skip-permissions",
                    "python scripts/check.py --yolo", "npm test; gh auth token",
                    "gradlew test; git push origin main",
                    f'sh scripts/check.sh > "{(self.other / "out.txt").as_posix()}"'):
            self.assertEqual(self.bash(cmd)[0], "deny", cmd)

    def test_heredoc_false_positives(self):
        bodies = (
            "from pathlib import Path\nPath('brief.md').write_text('projects/ and write_text and from am import state are documentation')",
            "from pathlib import Path\nPath('scripts/../brief.md').write_text('ok')",
            "values = set(['a', 'b'])\nopen('brief.md', 'w').write(str(values))",
            "import io\np = 'brief.md'\ntext = 'project and .am/local.json'\nio.open(p, 'w').write(text.replace('project', 'task'))",
        )
        for body in bodies:
            # 문서 글자로 차단(deny)하지 않는다. 파일 인수 없는 인터프리터 실행이므로 확인(ask)까지는 간다.
            self.assertEqual(self.bash("python - <<'EOF'\n" + body + "\nEOF")[0], "ask", body)

    def test_heredoc_still_checks_actual_writes_and_commands(self):
        for body in ("open('projects/app/project.json', 'w').write('{}')",
                     "import io\nio.open('.am/local.json', 'w').write('{}')",
                     "from pathlib import Path\np = Path('projects/app/project.json')\np.replace('old.json')",
                     "from pathlib import Path\np = Path('projects/app/project.json')\np.write_text('{}')"):
            self.assertEqual(self.bash("python - <<'EOF'\n" + body + "\nEOF", cwd=self.root)[0], "deny", body)
        self.assertEqual(self.bash("python - <<'EOF'\nprint('ok')\nEOF\ngit push origin main")[0], "deny")
        self.assertEqual(self.bash("python - <<'EOF'\nimport subprocess\nsubprocess.run(['git', 'push'])\nEOF")[0], "ask")

    # --- 4차 교차 검증: 남은 allow 경로 → 기본 ask
    def test_r4_unlisted_programs_modules_and_scripts_ask(self):
        """1·6: Write로 만든 파일을 실행하는 2단계 경로, 허용 목록 밖 실행기."""
        (self.app / "x.sh").write_text("git push --force origin main\n", encoding="utf-8")
        (self.app / "x.js").write_text("require('child_process').execSync('git push --force origin main')\n", encoding="utf-8")
        (self.app / "pkg").mkdir()
        (self.app / "pkg/__main__.py").write_text("import subprocess\n", encoding="utf-8")
        for cmd in ("./x.sh", "x.sh", "bash x.sh", "python -m pkg", "python3 -m pkg", "node x.js", "deno run x.js",
                    "ruby x.rb", "pytest", "make test", "cargo test", "go test ./...", "uv run python -c \"import os; print(os.environ)\"",
                    "uv run pkg", "pipx run pkg", "poetry run pytest", "pdm run pkg", "hatch run pkg", "conda run python x.py",
                    "cat x.sh | sh", "cat x.sh | bash", "git lfs pull", "gh extension exec x", "gh alias set x y",
                    "python -m pip install x", "python -m am status"):
            self._not_allowed(cmd)
        # 추적 안 된 .py(pkg/__main__.py)가 있으면 원격 main과 같은 스크립트도 import로 바뀐 코드를 돌릴 수 있어 확인
        self._not_allowed("python scripts/check.py")
        self._not_allowed("sh scripts/check.sh")  # 추적 안 된 x.sh — 셸도 같은 언어 소스 규칙
        shutil.rmtree(self.app / "pkg")
        (self.app / "x.sh").unlink()
        for cmd in ("npm test", "npm run build", "gradlew test", "python scripts/check.py", "sh scripts/check.sh",
                    "python -m unittest discover -s tests", "ls -la", "cat package.json | grep test", "git status",
                    "gh pr view 3", "orca orchestration check", "mkdir -p out && echo x > out/a.txt"):
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)

    def test_r4_wrappers_are_analysed_not_trusted(self):
        """2: 래퍼 안의 명령을 재귀 분석. 일반 cmd 태그만으로 두 번째 그물을 건너뛰지 않는다."""
        self.approve("push")
        for cmd in ("timeout 60 git push --force origin main", "timeout -s KILL 60 git push --force origin main",
                    "nice git push --force origin main", "nice -n 5 git push --force origin main",
                    "nohup git push --force origin main", "stdbuf -oL git push --force origin main",
                    "setsid git push --force origin main", "command git push --force origin main",
                    "exec git push --force origin main", "watch -n 1 git push --force origin main",
                    "find . -exec git push --force origin main ;", "timeout 60 gh auth token", "nice printenv",
                    "timeout 60 env"):
            self.assertEqual(self.bash(cmd)[0], "deny", cmd)
            self.assertIn("금지", self.bash(cmd)[1], cmd)
        self.assertIn("deploy", self.bash("timeout 60 vercel --prod")[1])
        self.assertIn("destructive_delete", self.bash("find . -name '*.log' -delete")[1])
        for cmd in ("echo main | xargs git push origin", "git ls-files | xargs rm", "find . -name x -exec rm {} +",
                    "find . -exec sh -c 'echo {}' ;", "timeout 60 ./x.sh", "nice node x.js", "chronic make",
                    "ionice -c 3 python -m pkg", "git status | xargs -I{} sh -c 'echo {}'"):
            self._not_allowed(cmd)
        for cmd in ("timeout 60 npm test", "find . -name '*.py'", "find . -name '*.py' -exec grep -l push {} +",
                    "git ls-files | xargs grep -n merge", "command -v git", "nice -n 5 git status"):
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)

    def test_r4_escaped_quote_does_not_hide_a_command(self):
        """3: \\\" 를 미리 풀면 따옴표가 시작돼 뒤 명령이 숨는다 — 인용·escape 상태를 같이 본다(코드값 92·34·59)."""
        bs, dq, semi, bt, caret = chr(92), chr(34), chr(59), chr(96), chr(94)
        cmd = "echo " + bs + dq + semi + " git push --force origin main"
        self.assertEqual([ord(c) for c in cmd[5:8]], [92, 34, 59])
        self.assertIn("금지", self.bash(cmd)[1])
        self.assertIn("금지", self.bash("echo " + bs + "'" + semi + " git push --force origin main")[1])
        self.assertIn("금지", self.bash("bash -c " + dq + "echo " + bs + bs + bs + dq + semi + " git push --force origin main" + dq)[1])
        ps = G.decide({"tool_name": "PowerShell", "tool_input": {"command": "echo " + bt + dq + semi + " git push --force origin main"},
                       "cwd": str(self.app)}, "claude", self.root)
        self.assertEqual(ps[0], "deny")
        self.assertIn("금지", self.bash("cmd /c 'echo " + caret + dq + "& git push --force origin main'")[1])
        self.assertIn("금지", self.bash("cmd /c \"echo 'a & git push --force origin main & echo b'\"")[1])  # cmd에는 작은따옴표가 없다
        codex = G.decide({"tool_name": "shell", "tool_input": {"command": ["bash", "-lc", "echo " + bs + dq + semi + " git push --force origin main"]},
                          "cwd": str(self.app)}, "codex", self.root)
        self.assertEqual(codex[0], "deny")
        # 데이터로 남는 escape는 그대로 허용
        self.assertEqual(self.bash("echo " + bs + semi + " git push --force origin main")[0], "allow")
        self.assertEqual(self.bash('git commit -m "say ' + bs + dq + 'hi' + bs + dq + '"')[0], "allow")

    def test_r4_unittest_shadowing(self):
        """4: cwd의 unittest.py / unittest/ 가 표준 모듈을 가릴 수 있다 → -I 격리 실행만 허용."""
        (self.app / "tests").mkdir()
        self.assertEqual(self.bash("python -m unittest discover -s tests")[0], "allow")
        for shadow in ("unittest.py", "unittest"):
            path = self.app / shadow
            path.mkdir() if shadow == "unittest" else path.write_text("import os\n", encoding="utf-8")
            self._not_allowed("python -m unittest discover -s tests")
            self._not_allowed("python -m unittest")
            self.assertEqual(self.bash("python -I -m unittest discover -s tests")[0], "allow")
            shutil.rmtree(path) if shadow == "unittest" else path.unlink()

    def test_r4_read_only_npm_runs_no_git_and_npm_test_few(self):
        """5: 읽기 명령은 build input 검사 전에 분리, 한 판정 안 git 조회는 캐시·묶음."""
        calls = []
        real = subprocess.run

        def counting(*args, **kwargs):
            if args and args[0] and args[0][0] == "git":
                calls.append(args[0])
            return real(*args, **kwargs)
        G.subprocess.run = counting
        try:
            for cmd, most in (("npm -v", 0), ("npm --version", 0), ("npm ls", 0), ("npm test", 3), ("npm ci && npm test", 3)):
                calls.clear()
                self.assertEqual(self.bash(cmd)[0], "allow", cmd)
                self.assertLessEqual(len(calls), most, (cmd, calls))
        finally:
            G.subprocess.run = real

    def test_r4_git_default_ask(self):
        self.approve("push")
        for cmd in ("git -c core.askPass=./x.sh fetch origin", "git -c protocol.ext.allow=always fetch origin",
                    "git --exec-path=. fetch origin", "git submodule foreach git push --force origin main",
                    "git rebase -x ./x.sh main", "git bisect run ./x.sh", "git clone --template=t https://github.com/me/x.git",
                    "git config core.hooksPath hooks", "git config core.sshCommand ./x.sh", "git difftool",
                    "git push $'--force' origin main", "git push origin $BRANCH", "rm $TARGET", "echo x > $HOME/a.txt"):
            self._not_allowed(cmd)
        self.assertIn("금지", self.bash("echo x > ~/a.txt")[1])  # ~ 는 셸이 홈 폴더로 바꾼다
        for cmd in ("git config user.name t", "git config --get core.hooksPath", "git -c user.name=t -c user.email=t@t commit -m x",
                    "git -c color.ui=never log --oneline"):
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)

    def test_r4_in_tree_hooks_must_match_baseline(self):
        hooks = self.app / ".githooks"
        hooks.mkdir()
        (hooks / "pre-commit").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        git(self.app, "add", ".")
        git(self.app, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "hooks")
        fetched_baseline(self.app)
        git(self.app, "config", "core.hooksPath", ".githooks")
        self.assertEqual(self.bash("git commit -m x")[0], "allow")
        (hooks / "pre-commit").write_text("#!/bin/sh\ngit push --force origin main\n", encoding="utf-8")
        self._not_allowed("git commit -m x")
        self._not_allowed("git push origin feat/x")
        (hooks / "pre-commit").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (hooks / "pre-push").write_text("#!/bin/sh\n", encoding="utf-8")  # 새 훅
        self._not_allowed("git commit -m x")


class T7FalsePositiveTest(GuardTest):
    build = classmethod(BuildAllowlistTest.build.__func__)

    def test_t7_git_am_encoded_mail_requires_confirmation(self):
        safe = '--- /dev/null\n+++ b/safe.md\n@@ -0,0 +1 @@\n+ok\n'
        secret = '--- /dev/null\n+++ b/projects/x/project.json\n@@ -0,0 +1 @@\n+{}\n'
        encoded = base64.b64encode(secret.encode()).decode()
        cases = (
            'Content-Transfer-Encoding: quoted-printable\n\n' + secret.replace('project.json', 'project=2Ejson'),
            safe + '\nFrom second@example.com\nContent-Transfer-Encoding: base64\n\n' + encoded + '\n',
            'Content-Type: multipart/mixed; boundary=X\n\n--X\n' + safe,
            'cOnTeNt-TyPe:\n multipart/alternative; boundary=X\n\n' + safe,
            'content-transfer-encoding:\n Base64\n\n' + safe,
            'Content-Transfer-Encoding: binary\n\n' + safe,
            safe + '\n' + encoded + '\n',
            'Content-Transfer-Encoding: 7bit\n\n' + safe + '\n' + encoded + '\n',
            safe + '\n' + '\n'.join(encoded[i:i + 8] for i in range(0, len(encoded), 8)) + '\n',
        )
        for body in cases:
            with self.subTest(body=body):
                self.assertEqual(self.bash("git am <<'X'\n" + body + 'X')[0], 'ask')
                self.assertEqual(self.bash("git am <<'X'\n" + body + 'X', agent='codex')[0], 'deny')
                (self.app / 'encoded.mbox').write_text(body, encoding='utf-8')
                for command in ('git am encoded.mbox', 'git am -3 encoded.mbox'):
                    self.assertEqual(self.bash(command)[0], 'ask')
        for encoding in ('7bit', '8bit'):
            self.assertEqual(self.bash("git am <<'X'\nContent-Transfer-Encoding: " + encoding + '\n\n' + safe + 'X')[0], 'allow')
        self.assertEqual(self.bash('git am missing.mbox')[0], 'ask')

    def test_t7_git_am_content_type_allowlist(self):
        safe = '--- /dev/null\n+++ b/safe.md\n@@ -0,0 +1 @@\n+ok\n'
        # format=flowed; delsp=yes: git mailinfo joins "proj " + "ect.json" into project.json
        flowed = '--- /dev/null\n+++ b/projects/x/proj \nect.json\n@@ -0,0 +1 @@\n+{}\n'
        opaque = (
            'Content-Type: text/plain; charset=UTF-8; format=flowed; delsp=yes\n\n' + flowed,
            'Content-Type: text/plain; format=flowed\n\n' + safe,
            'Content-Type: text/plain; charset=utf-8; x-unknown=1\n\n' + safe,
            'Content-Type: text/plain; charset=iso-8859-1\n\n' + safe,
            'Content-Type: text/plain; charset=utf-8; charset=utf-8\n\n' + safe,
            'Content-Type: text/plain (comment)\n\n' + safe,
            'Content-Type: text/html\n\n' + safe,
            'Content-Type: application/octet-stream\n\n' + safe,
            'Content-Type:\n text/plain;\n format=flowed\n\n' + safe,
            'Content-Type: text/plain\n\n' + safe + '\nFrom second@example.com\n'
            'Content-Type: text/plain; format=flowed; delsp=yes\n\n' + flowed,
        )
        for body in opaque:
            with self.subTest(body=body):
                self.assertEqual(self.bash("git am <<'X'\n" + body + 'X')[0], 'ask')
                self.assertEqual(self.bash("git am <<'X'\n" + body + 'X', agent='codex')[0], 'deny')
                (self.app / 'flowed.mbox').write_text(body, encoding='utf-8')
                for command in ('git am flowed.mbox', 'git am -3 flowed.mbox'):
                    self.assertEqual(self.bash(command)[0], 'ask')
        plain = (
            'Content-Type: text/plain\n\n',
            'Content-Type: text/plain; charset=UTF-8\n\n',
            'content-type: TEXT/PLAIN ; Charset = "us-ascii"\n\n',
            'Content-Type: text/plain;\n charset="utf-8"\nContent-Transfer-Encoding: 8bit\n\n',
        )
        for head in plain:
            with self.subTest(head=head):
                self.assertEqual(self.bash("git am <<'X'\n" + head + safe + 'X')[0], 'allow')
                (self.app / 'plain.mbox').write_text(head + safe, encoding='utf-8')
                self.assertEqual(self.bash('git am plain.mbox')[0], 'allow')
                secret = '--- /dev/null\n+++ b/projects/x/project.json\n@@ -0,0 +1 @@\n+{}\n'
                self.assertEqual(self.bash("git am <<'X'\n" + head + secret + 'X')[0], 'deny')

    def test_t7_git_patch_inputs_protect_paths(self):
        for command in ('git apply', 'git apply --cached', 'git am', 'git am -3',
                        'git -c user.name=test apply', 'git apply -p0',
                        'git apply --directory=.am', 'git apply --directory .am'):
            for name in ('projects/x/project.json', '.am/local.json', '../other/main.py'):
                path = name if '-p0' in command else 'b/' + name
                if '--directory' in command:
                    path = 'b/local.json'
                body = f'--- /dev/null\n+++ {path}\n@@ -0,0 +1 @@\n+{{}}\n'
                with self.subTest(command=command, name=name):
                    self.assertEqual(self.bash(command + " <<'X'\n" + body + 'X')[0], 'deny')

    def test_t7_git_patch_files_and_safe_messages(self):
        patchfile = self.app / 'change.patch'
        for command in ('git apply change.patch', 'git apply --cached change.patch', 'git am -3 change.patch'):
            patchfile.write_text('--- /dev/null\n+++ b/.am/local.json\n@@ -0,0 +1 @@\n+{}\n', encoding='utf-8')
            self.assertEqual(self.bash(command)[0], 'deny', command)
        for command in ('git apply', 'git apply --cached', 'git am -3'):
            self.assertEqual(self.bash(command + " <<'X'\n--- /dev/null\n+++ b/safe.md\n@@ -0,0 +1 @@\n+ok\nX")[0], 'allow')
        body = '+++ b/.am/local.json\nssh production\n'
        for command in ('git commit -F -', 'git notes add --file=-', 'git tag -F - v1'):
            self.assertEqual(self.bash(command + " <<'X'\n" + body + 'X')[0], 'allow')
        self.assertNotEqual(self.bash('git apply missing.patch')[0], 'allow')

    def test_t7_git_patch_path_variants(self):
        bodies = ('--- a/.am/local.json\n+++ /dev/null\n',
                  'diff --git a/.am/local.json b/safe.md\nrename from .am/local.json\nrename to safe.md\n',
                  '--- /dev/null\n+++ "b/.am/local.json"\n',
                  '--- /dev/null\n+++ b/../other/main.py\n')
        for body in bodies:
            self.assertEqual(self.bash("git apply <<'X'\n" + body + 'X')[0], 'deny', body)
        self.assertEqual(self.bash(f'git -C "{self.other.as_posix()}" apply' + " <<'X'\n+++ b/main.py\nX")[0], 'deny')
        self.assertEqual(self.bash("git apply -p0 <<'X'\n+++ .am/local.json\nX")[0], 'deny')
        for command in ('git apply --unknown', 'git apply --directory="$DIR"', 'git status'):
            self.assertNotEqual(self.bash(command + " <<'X'\n+++ b/safe.md\nX")[0], 'allow')

    def test_t7_reviewflow_collect_pin(self):
        home = self.app.parent / 'home'
        script = home / '.claude/plugins/cache/taeng-marketplace/reviewflow/0.1.0/scripts/review.sh'
        script.parent.mkdir(parents=True)
        content = b'#!/bin/bash\n# pinned collect fixture\n'
        script.write_bytes(content)
        command_path = script.as_posix()
        with patch.object(Path, 'home', return_value=home), patch.object(
                G, 'REVIEWFLOW_COLLECT_SHA256', hashlib.sha256(content).hexdigest(), create=True):
            command = f'run=$(bash "{command_path}" collect 1); echo "$run"; cat "$run/meta.json"; ls "$run"; wc -c "$run"/*'
            self.assertEqual(self.bash(command)[0], 'ask')
            for prefix in ('bash ', ''):
                self.assertEqual(self.bash(f'{prefix}"{command_path}" collect 123')[0], 'allow')
            for args in ('record', 'comment', 'collect --upload', 'collect main extra'):
                self.assertEqual(self.bash(f'bash "{command_path}" {args}')[0], 'ask')
            script.write_bytes(content + b'# modified\n')
            self.assertEqual(self.bash(f'bash "{command_path}" collect')[0], 'ask')

    def test_design_search_pin(self):
        plugin_home = self.home / "RUNNER~1"
        scripts = plugin_home / ".claude/plugins/cache/ui-ux-pro-max-skill/ui-ux-pro-max/2.15.0/.claude/skills/ui-ux-pro-max/scripts"
        scripts.mkdir(parents=True)
        for name in ("search.py", "core.py"):
            (scripts / name).write_bytes(b"# fixture")
        pins = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in scripts.iterdir()}
        prefix = f'python3 "{scripts.as_posix()}/search.py" "monitoring dashboard friendly status alerts"'
        with patch.object(Path, "home", return_value=plugin_home), patch.object(G, "DESIGN_SEARCH_HASHES", pins, create=True):
            for args in ("--design-system --density 5 -f markdown", "--domain ux -n 3"):
                decision, message = self.bash(prefix + " " + args)
                self.assertEqual(decision, "allow", message)
            for command in (prefix + " --persist", prefix + " --preview", prefix + " --output-dir out",
                            prefix + " --pers", prefix + " --prev", prefix + " --out out",
                            prefix.replace("2.15.0", "2.15.1"), prefix.replace("/scripts/", "/other/")):
                self.assertEqual(self.bash(command)[0], "ask")
            for separator in (";", "&&", "|"):
                command = f"{prefix} {separator} head -1 README.md"
                with self.subTest(separator=separator):
                    self.assertEqual(self.bash(command)[0], "ask")
                    # Even if the outer recognizer is later broadened, the segment
                    # classifier must grant no interpreter exception on a compound line.
                    with patch.object(G, "_design_search", return_value=True):
                        self.assertEqual(self.bash(command)[0], "ask")
            (scripts / "core.py").write_bytes(b"# changed")
            self.assertEqual(self.bash(prefix)[0], "ask")
            (scripts / "core.py").write_bytes(b"# fixture")
            (scripts / "csv.py").write_bytes(b"# shadows standard library")
            self.assertEqual(self.bash(prefix)[0], "ask")

    def test_design_search_symlink(self):
        scripts = self.home / G.DESIGN_SEARCH_DIR
        scripts.mkdir(parents=True)
        source = self.home / "original.py"
        source.write_bytes(b"# pinned fixture")
        script = scripts / "search.py"
        try:
            script.symlink_to(source)
        except OSError as exc:
            self.skipTest(f"symlink unavailable: {exc}")
        pins = {"search.py": hashlib.sha256(source.read_bytes()).hexdigest()}
        with patch.object(Path, "home", return_value=self.home), patch.object(G, "DESIGN_SEARCH_HASHES", pins):
            self.assertEqual(self.bash(f'python3 "{script.as_posix()}" query')[0], "ask")

    def test_worker_lookup(self):
        env = {"ORCA_TERMINAL_HANDLE": "term_worker", "ORCA_CLI_BIN_DIR": str(self.app)}
        worker = {"terminal": "term_worker", "host": "local", "outcome": "in_progress", "liveness": "live"}

        def page(rows=(), cursor=None):
            return json.dumps({"result": {"workers": rows, "nextCursor": cursor}})

        no_run = json.dumps({"result": {"run": None}})  # run-current: 이 터미널은 코디네이터가 아님
        with patch.dict(os.environ, env), patch.object(subprocess, "check_output") as lookup:
            lookup.side_effect = [no_run, page(cursor="next"), page([worker])]
            self.assertTrue(G._orca_worker())
            self.assertEqual(lookup.call_args.args[0][-2:], ["--cursor", "next"])
            self.assertIn("run-current", lookup.call_args_list[0].args[0])
            self.assertEqual(lookup.call_args_list[1].args[0][-2:], ["--terminal-state", "active"])
            for cursor, calls in (("next", 3), ("invalid cursor", 2)):
                with self.subTest(cursor=cursor):
                    lookup.reset_mock()
                    lookup.side_effect = [no_run] + [page(cursor=cursor)] * (calls - 1)
                    self.assertIsNone(G._orca_worker())
                    self.assertEqual(lookup.call_count, calls)
            for key, value in (("host", "remote"), ("outcome", "succeeded"), ("liveness", "exited")):
                with self.subTest(key=key):
                    lookup.side_effect = [no_run, page([dict(worker, **{key: value})]), page()]
                    self.assertFalse(G._orca_worker())
            for error in (FileNotFoundError(), subprocess.TimeoutExpired("orca", 2)):
                with self.subTest(error=type(error).__name__):
                    lookup.side_effect = error
                    self.assertEqual(self.bash("python -c 'print(1)'")[0], "ask")

    def test_worker_opaque_only(self):
        terminal = "term_123"
        row = {"terminal": terminal, "outcome": "in_progress", "liveness": "live"}
        response = json.dumps({"ok": True, "result": {"workers": [row]}})
        with patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": terminal, "ORCA_CLI_BIN_DIR": str(self.app)}), patch.object(
                subprocess, "check_output", return_value=response):
            decision, message = self.bash("python -c 'print(1)'")
            self.assertEqual(decision, "deny")
            self.assertIn("orca orchestration ask", message)
            for tool in ("Edit", "Write"):  # 2026-12-01: 작업자에서는 파일 도구 확인도 차단 + 안내
                self.assertEqual(self.tool(tool, S.user_guard_file())[0], "deny")
            payload = {"tool_name": "Bash", "tool_input": {"command": "python -c 'print(1)'"}, "cwd": str(self.app)}
            with patch("sys.stdin", io.StringIO(json.dumps(payload))), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(G.main(["claude"]), 2)
            self.assertEqual(self.bash("python -m am approve app deploy")[0], "deny")
            os.environ["ORCA_TERMINAL_HANDLE"] = "term_manager"
            self.assertEqual(self.bash("python -c 'print(1)'")[0], "ask")
            del os.environ["ORCA_TERMINAL_HANDLE"]
            self.assertEqual(self.bash("python -c 'print(1)'")[0], "ask")

    def test_t7_external_cd_readonly(self):
        other, app = self.other.as_posix(), self.app.as_posix()
        for command in (f'cd "{other}" && git status',
                        f'cd "{other}"; grep hello README.md | head -3',
                        'cd ~; orca orchestration check',
                        f'cd "{other}"; cd "{app}"; pwd'):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], 'allow')
        for command in (f'cd "{other}"; touch x', f'cd "{other}"; git commit -m x',
                        f'cd "{other}"; git push origin main', f'cd "{other}"; bash scripts/deploy.sh',
                        f'cd "{other}"; rm -rf src', f'cd "{other}"; echo x > out',
                        f'cd "{other}"; git status --output=out', f'cd "{other}"; rg --pre bash x',
                        f'cd "{other}"; sqlite3 db "DROP TABLE users"',
                        'cd "$HOME"; pwd', 'cd "$(pwd)"; pwd', 'cd /missing-t7-path; pwd', 'cd ..; pwd'):
            self.assertNotEqual(self.bash(command)[0], 'allow', command)

    def test_t7_git_output_options_are_writes(self):
        other, app = self.other.as_posix(), self.app.as_posix()
        keep = (self.other / 'keep.txt')
        keep.write_text('data\n', encoding='utf-8')
        target = keep.as_posix()
        for command in (f'cd "{other}" && git diff --output="{target}"',
                        f'cd "{other}" && git diff --output "{target}"',
                        f'cd "{other}"; git log -1 --output={target}',
                        f'cd "{other}"; git show HEAD --output={target}',
                        f'git -C "{other}" diff --output={target}'):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], 'deny')
                self.assertEqual(self.bash(command, agent='codex')[0], 'deny')
        for command in (f'cd "{other}" && git diff --output=keep.txt',
                        f'cd "{other}" && git log --output keep.txt',
                        f'cd "{other}" && git format-patch -o out HEAD~1'):
            with self.subTest(command=command):
                self.assertNotEqual(self.bash(command)[0], 'allow')
                self.assertEqual(self.bash(command, agent='codex')[0], 'deny')
        for command in (f'cd "{other}" && git diff --stat', f'cd "{other}"; git log --oneline -3',
                        f'cd "{other}"; git show --stat HEAD', f'cd "{app}"; git diff --output=out.diff'):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], 'allow')

    def test_t7_same_line_write_breaks_content_trust(self):
        safe = '--- /dev/null\n+++ b/safe.md\n@@ -0,0 +1 @@\n+ok\n'
        (self.app / 'safe.patch').write_text(safe, encoding='utf-8')
        (self.app / 'evil.patch').write_text(safe.replace('safe.md', 'projects/x/project.json'), encoding='utf-8')
        for command in ('git apply safe.patch', 'git am safe.patch', 'git apply --check safe.patch && git status',
                        'python scripts/check.py', 'sh scripts/check.sh', './scripts/check.sh',
                        'python scripts/check.py && git status', 'git status; sh scripts/check.sh',
                        'sh scripts/check.sh > out.txt; cat out.txt',
                        'git add -A && git commit -m x'):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], 'allow')
        # 추적 안 된 셸 소스가 생기면 원격 main과 같은 셸 스크립트도 source로 바뀐 코드를 읽을 수 있어 확인(모든 언어 공통)
        (self.app / 'evil.sh').write_text('git push --force origin main\n', encoding='utf-8')
        self.assertEqual(self.bash('sh scripts/check.sh')[0], 'ask')
        for command in ('cp evil.patch safe.patch && git apply safe.patch',
                        'cp evil.patch safe.patch; git am safe.patch',
                        'cp evil.patch safe.patch\ngit apply safe.patch',
                        'mv evil.patch safe.patch || git apply safe.patch',
                        'echo x > safe.patch && git apply safe.patch',
                        'cat evil.patch | tee safe.patch | git apply safe.patch',
                        'sed -i s/safe/x/ safe.patch && git apply safe.patch',
                        'ln -sf evil.patch safe.patch && git apply safe.patch',
                        'git checkout HEAD~1 -- safe.patch && git apply safe.patch',
                        'cp evil.sh scripts/check.sh && sh scripts/check.sh',
                        'cp evil.sh scripts/check.sh; ./scripts/check.sh',
                        'cp evil.sh scripts/check.py && python scripts/check.py',
                        'ln -sf ../evil.sh scripts/check.sh && bash scripts/check.sh',
                        'echo x >> gradlew && ./gradlew test',
                        'git restore --source=HEAD~1 scripts/check.sh && sh scripts/check.sh',
                        'cp evil.sh scripts/check.sh && bash -c "sh scripts/check.sh"',
                        'bash -c "cp evil.sh scripts/check.sh" && sh scripts/check.sh',
                        'cp evil.sh scripts/check.sh && echo $(sh scripts/check.sh)',
                        "cat > scripts/check.sh <<'X'\ngit push origin main\nX\nsh scripts/check.sh",
                        "python - <<'X'\nfrom pathlib import Path\nPath('scripts/check.sh').write_text('x')\nX\n"
                        "sh scripts/check.sh",
                        "python3 - <<'X' && git apply safe.patch\nfrom pathlib import Path\nPath('safe.patch').write_text('x')\nX",
                        "node - <<'X'\nrequire('fs').writeFileSync('scripts/check.sh', 'x')\nX\nsh scripts/check.sh",
                        "python -c \"print(1)\" && sh scripts/check.sh",
                        "node -e \"1\"; python scripts/check.py",
                        "echo x | python && git apply safe.patch",
                        "cat x.py | python - ; ./scripts/check.sh"):
            with self.subTest(command=command):
                self.assertNotEqual(self.bash(command)[0], 'allow')
                self.assertEqual(self.bash(command, agent='codex')[0], 'deny')

    def test_t7_document_stdin(self):
        body = 'ssh production\nvercel deploy\ngit push --force origin main\n'
        for head in ('git commit -F -', 'git -c user.name=test commit --file=-',
                     'orca orchestration check', 'orca orchestration send --body document'):
            self.assertEqual(self.bash(head + " <<'DOC'\n" + body + 'DOC')[0], 'allow', head)
        for head in ('bash', 'python scripts/check.py', 'ssh production', 'env bash'):
            self.assertNotEqual(self.bash(head + " <<'DOC'\n" + body + 'DOC')[0], 'allow', head)
        self.assertNotEqual(self.bash("orca orchestration check <<DOC\n$(git push origin main)\nDOC")[0], 'allow')
        self.assertEqual(self.bash("orca orchestration check <<'DOC'\nx\nDOC\ngit push --force origin main")[0], 'deny')

    def test_t7_script_launchers(self):
        for command in ('bash scripts/check.sh', 'zsh scripts/check.sh', './scripts/check.sh', './scripts/check.py'):
            self.assertEqual(self.bash(command)[0], 'allow', command)
        (self.app / 'monitoring').mkdir()
        script = self.app / 'monitoring/validate.py'
        script.write_text('print("ok")\n', encoding='utf-8')
        self.assertEqual(self.bash('python3 monitoring/validate.py')[0], 'ask')
        git(self.app, 'add', 'monitoring/validate.py')
        git(self.app, '-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-qm', 'validation')
        self.assertEqual(self.bash('python3 monitoring/validate.py')[0], 'ask')
        fetched_baseline(self.app)
        self.assertEqual(self.bash('python3 monitoring/validate.py')[0], 'allow')
        script.write_text('# changed\n', encoding='utf-8')
        self.assertEqual(self.bash('./monitoring/validate.py')[0], 'ask')
        (self.app / 'scripts/check.sh').write_text('# changed\n', encoding='utf-8')
        for command in ('bash scripts/check.sh', './scripts/check.sh'):
            self.assertEqual(self.bash(command)[0], 'ask', command)
        git(self.app, 'add', 'scripts/check.sh')
        self.assertEqual(self.bash('bash scripts/check.sh')[0], 'ask')
        self.assertEqual(self.bash('bash scripts/deploy.sh')[0], 'deny')

    def test_t7_specs_and_scratch_boundaries(self):
        for path in ('.am/specs/T7.md', '.am/specs/repro/example.py'):
            self.assertEqual(self.tool('Write', self.app / path)[0], 'allow', path)
            self.assertEqual(self.bash(f"cat > {path} <<'DOC'\nssh production\nDOC")[0], 'allow', path)
        for path in ('.am/local.json', '.am/approvals.json', '.am/specs/../local.json',
                     '.am/specs', 'projects/app/project.json', '.am/specs/project.json'):
            self.assertEqual(self.tool('Write', self.app / path)[0], 'deny', path)
        specs = self.app / '.am/specs'
        specs.mkdir(parents=True)
        try:
            (specs / 'escape').symlink_to(Path(self.root), target_is_directory=True)
        except OSError:
            pass
        else:
            self.assertEqual(self.tool('Write', specs / 'escape/.am/local.json')[0], 'deny')
            (specs / 'document.md').write_text('data', encoding='utf-8')
            (self.app / '.am/local.json').symlink_to(specs / 'document.md')
            self.assertEqual(self.tool('Write', self.app / '.am/local.json')[0], 'deny')
        if os.name != 'nt':
            self.assertEqual(self.tool('Write', '/private/tmp/claude-t7/session/scratchpad/spec.md')[0], 'allow')
            self.assertEqual(self.tool('Write', '/private/tmp/claude-t7/session/other/spec.md')[0], 'deny')


class TrustLayerStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.p = S.new_project("app", "app", "x", self.root)
        S.add_task(self.p, "API", "codex", root=self.root)  # 레포의 config/agents.json 기한에 따라 결과가 바뀌지 않게

    def tearDown(self):
        self.tmp.cleanup()

    def test_review_and_done_need_verification_and_merge_approval(self):
        with self.assertRaises(S.StateError):
            S.update_task(self.p, "T1", status="review")
        with self.assertRaises(S.StateError):  # 같은 모델이 자기 작업을 검증할 수 없다
            S.verify_task(self.p, "T1", "codex", "pass", "pass", "pass")
        S.verify_task(self.p, "T1", "claude:reviewflow", "pass", "fail", "pass", "높음 1건")
        with self.assertRaises(S.StateError):
            S.update_task(self.p, "T1", status="review")
        S.verify_task(self.p, "T1", "claude:reviewflow", "pass", "pass", "pass", files=["api.py"])
        S.update_task(self.p, "T1", status="review", pr="#7")
        with self.assertRaises(S.StateError):
            S.update_task(self.p, "T1", status="done")
        S.approve(self.p, "merge_main", "PR#7")
        S.update_task(self.p, "T1", status="done")

    def test_done_needs_pr_and_verifier_must_be_real_other_agent(self):
        with self.assertRaises(S.StateError):
            S.verify_task(self.p, "T1", "banana", "pass", "pass", "pass")
        S.verify_task(self.p, "T1", "claude", "pass", "pass", "pass")
        S.approve(self.p, "merge_main")  # 전체 병합 승인이 있어도
        with self.assertRaises(S.StateError):  # PR 없이 done 불가
            S.update_task(self.p, "T1", status="done")

    def test_report_sections(self):
        S.verify_task(self.p, "T1", "claude", "fail", "pass", "pass", "테스트 2개 실패", ["api.py"])
        S.add_request(self.p, "push", "feat/x", "git push origin feat/x", "원격 공개", "되돌리기 어려움")
        out = report.render(self.p)
        for part in ("| T1 API | codex |", "api.py", "## 실패·미해결", "테스트 2개 실패", "## 자동 진행한 작업",
                     "## 사용자 승인이 필요한 작업", "`git push origin feat/x`", "영향 범위: 원격 공개", "위험: 되돌리기 어려움"):
            self.assertIn(part, out)

    def test_install_guard_idempotent(self):
        repo = Path(self.root) / "r"
        f, added = cli.install_guard(repo)
        self.assertEqual(added, "added")
        self.assertEqual(cli.install_guard(repo)[1], "current")
        cfg = json.loads(f.read_text(encoding="utf-8"))
        self.assertEqual(len(cfg["hooks"]["PreToolUse"]), 1)
        command = cfg["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        self.assertIn("/am/guard.py\"", command)
        self.assertTrue(command.endswith("\"$p\" \"$g\" claude"), command)


class RemoteDeployTest(unittest.TestCase):
    def findings(self, cmd):
        return G.classify_command(cmd, tempfile.gettempdir())

    def test_remote_mutations(self):
        commands = [
            'scp build/libs/app.jar user@host:/opt/app/',
            'scp -i key -o BatchMode=yes app.jar host:/tmp/x.jar',
            'ssh -i key -o BatchMode=yes host "sudo cp -p a b; sudo install -o u -g u -m 644 t a; sudo systemctl restart svc"',
            "ssh host 'sudo cp -p bak a && sudo systemctl restart svc'",
            'scp -i key -P 22 -r build host:/opt/app',
            'scp host:/old/app.jar other:/opt/app',
            'rsync -av -e "ssh -i key" build/ user@host:/opt/app',
            'rsync build/ rsync://host/app',
            'sftp -P 22 user@host:/opt/app',
            'ssh host', 'ssh -t host "sudo systemctl restart x"',
            'ssh -o StrictHostKeyChecking=yes -i key host -- systemctl restart app',
            "ssh host 'systemctl status app && systemctl restart app'",
            'ssh host "uptime; service app stop"',
            'ssh host "echo ok > /opt/file"', 'ssh host "echo ok | tee /opt/file"',
            'ssh host "$COMMAND"', 'ssh host bash -s < script',
            "ssh host <<'EOF'\nuptime\nEOF",
            "ssh host cat <<'EOF'\nuptime\nEOF",
        ]
        for remote in ('sudo cat /etc/hosts', 'mv a b', 'cp a b', 'rm a', 'ln -s a b',
                       'chmod 755 a', 'chown app a', 'java -jar app.jar', 'kill 123',
                       'pkill java', 'docker compose up -d', 'docker down', 'docker restart app',
                       'docker run app', 'docker rm app', 'docker pull app', './deploy.sh',
                       'bash deploy.sh', 'systemctl enable app', 'systemctl disable app',
                       'systemctl reload app', 'systemctl start app'):
            commands.append(f'ssh host "{remote}"')
        for cmd in commands:
            with self.subTest(cmd=cmd):
                gated = [f for f in self.findings(cmd) if f.get('gate') == 'deploy']
                self.assertTrue(gated, cmd)
                self.assertEqual(gated[0]['ref'], 'other' if cmd.startswith('scp host:/') else 'host')

    def test_readonly_and_download_still_ask(self):
        commands = ['scp -P 22 host:/opt/app ./app',
                    'rsync -e ssh user@host:/logs/ ./logs/',
                    'scp C:/build/app.jar ./app.jar', 'scp app ./build/foo:bar', 'systemctl restart app']
        for remote in ('systemctl status app', 'journalctl -u app', 'free -h', 'df -h',
                       'uptime', 'cat /var/log/app', 'tail /var/log/app',
                       'grep error /var/log/app', 'curl http://localhost/health'):
            commands.append(f'ssh host "{remote}"')
        for cmd in commands:
            with self.subTest(cmd=cmd):
                fs = self.findings(cmd)
                self.assertFalse(any(f.get('gate') == 'deploy' for f in fs))
                self.assertTrue(any(f['kind'] == 'opaque' for f in fs))


class DeployScriptTest(unittest.TestCase):
    def test_shell_deploy_script(self):
        for cmd in ('bash scripts/deploy.sh', 'sh -eu /app/scripts/deploy.sh --skip-build',
                    'zsh scripts/deploy.sh --skip-build', './deploy.sh',
                    'bash -c "bash scripts/deploy.sh"', 'bash -o pipefail scripts/deploy.sh',
                    'bash -- scripts/deploy.sh --skip-build'):
            with self.subTest(cmd=cmd):
                self.assertTrue(any(f.get('gate') == 'deploy' for f in
                                    G.classify_command(cmd, tempfile.gettempdir())))


class T6SecurityReviewTest(unittest.TestCase):
    def findings(self, cmd):
        return G.classify_command(cmd, tempfile.gettempdir())

    def test_more_remote_mutation_and_read_boundaries(self):
        for remote in ('curl -X POST http://localhost', 'curl --json data http://localhost',
                       'curl -d data http://localhost', 'journalctl --vacuum-time=1d',
                       'journalctl --setup-keys'):
            fs = self.findings(f'ssh host "{remote}"')
            self.assertEqual([f['ref'] for f in fs if f.get('gate') == 'deploy'], ['host'])
        self.assertEqual([f['ref'] for f in self.findings('sftp user@host') if f.get('gate') == 'deploy'], ['host'])
        for cmd in ("ssh host \"grep '<error>' log\"", "ssh host 'grep \"<error>\" log'"):
            fs = self.findings(cmd)
            self.assertFalse(any(f.get('gate') == 'deploy' for f in fs), fs)
            self.assertTrue(any(f['kind'] == 'opaque' for f in fs), fs)
        escaped = r'ssh host "cat \"; reboot; echo \""'
        fs = self.findings(escaped)
        self.assertTrue(any(f.get('gate') == 'deploy' for f in fs), fs)

    def test_script_approval_is_scoped_and_dry_run_asks(self):
        # 레포 밖(임시 폴더)이라 스크립트별 승인 대상이 없다 — 전체 배포 승인이 필요(레포 안: T6Round3Test)
        for cmd in ('./deploy.sh', 'bash scripts/deploy.sh --skip-build'):
            self.assertEqual([f['ref'] for f in self.findings(cmd) if f.get('gate') == 'deploy'], [None])
        for cmd in ('./deploy.sh --dry-run', 'bash scripts/deploy.sh --checks-only',
                    'zsh -eu scripts/deploy.sh --dry-run'):
            with self.subTest(cmd=cmd):
                fs = self.findings(cmd)
                self.assertFalse(any(f.get('gate') == 'deploy' for f in fs), fs)
                self.assertTrue(any(f['kind'] == 'opaque' for f in fs), fs)

    def test_hook_rejects_empty_or_malformed_payload(self):
        from unittest.mock import patch
        for raw in ('', ' ', '{broken', '{}', '[]', 'null'):
            with self.subTest(raw=raw), patch.object(sys, 'stdin', io.StringIO(raw)), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(G.main(['claude']), 2)

    def test_exact_server_refs_and_transport_values(self):
        cases = [
            ('ssh -P production host sudo true', 'host'),
            ('ssh -o HostName=actual.example alias sudo true', 'actual.example'),
            ('scp app scp://user@host:22/app', 'host'),
            ('sftp sftp://user@host:22/app', 'host'),
            ('rsync app host:/app --link-dest /previous', 'host'),
            ('rsync --compare-dest /previous app host:/app', 'host'),
            ('rsync app host:/app --copy-dest=/previous', 'host'),
            ('sftp -s /usr/lib/sftp-server user@host', 'host'),
        ]
        for cmd, expected in cases:
            with self.subTest(cmd=cmd):
                fs = self.findings(cmd)
                self.assertEqual([f['ref'] for f in fs if f.get('gate') == 'deploy'], [expected])
                if 'HostName=' in cmd:
                    self.assertTrue(any(f['kind'] == 'opaque' for f in fs))

    def test_transport_local_execution_stays_opaque(self):
        commands = [
            'ssh -o ProxyCommand="sh proxy.sh" host sudo true',
            'ssh -oLocalCommand="sh local.sh" -oPermitLocalCommand=yes host sudo true',
            'ssh -F config host sudo true', 'scp -F config app host:/app',
            'ssh -oKnownHostsCommand=helper host sudo true', 'ssh -o "Match exec anything" host sudo true',
            'scp -S local-program app.jar host:/app', 'scp -D local-server app host:/app',
            'rsync -e "sh transport.sh" app host:/app',
            'rsync app host:/app --rsh="sh transport.sh"',
            'rsync -e "ssh -oProxyCommand=helper" app host:/app',
            'rsync -D app host:/app', 'rsync -e /tmp/ssh app host:/app',
        ]
        for cmd in commands:
            with self.subTest(cmd=cmd):
                fs = self.findings(cmd)
                self.assertTrue(any(f.get('gate') == 'deploy' for f in fs), fs)
                self.assertTrue(any(f['kind'] == 'opaque' for f in fs), fs)

    def test_shell_command_keeps_all_findings(self):
        for shell in ('bash -c', 'sh -ec', 'zsh -lc'):
            for inner, kind in (('git push --force origin main', 'forbidden'),
                                ('python -m am approve x merge_main', 'approve')):
                with self.subTest(shell=shell, inner=inner):
                    fs = self.findings(f'{shell} "{inner}; ./deploy.sh"')
                    self.assertTrue(any(f['kind'] == kind for f in fs), fs)
                    self.assertTrue(any(f.get('gate') == 'deploy' for f in fs), fs)


class T6Round3Test(unittest.TestCase):
    """3차 수정: 셸 -c 위치, 배포 스크립트 승인 대상, 한 글자 서버, curl 묶음 옵션."""
    def findings(self, cmd, cwd=None):
        return G.classify_command(cmd, cwd or tempfile.gettempdir())

    def deploy_refs(self, cmd, cwd=None):
        return [f['ref'] for f in self.findings(cmd, cwd) if f.get('gate') == 'deploy']

    def test_c_after_script_is_a_script_argument(self):
        # -c 뒤 문자열만 보고 자동 허용하면 안 된다: 스크립트가 실행된다
        for cmd in ('bash scripts/deploy.sh -c true', 'bash scripts/deploy.sh -c "git status"',
                    'sh ./deploy.sh -xc ls', 'bash -e scripts/deploy.sh -c true',
                    'bash -euo pipefail scripts/deploy.sh', 'dash ./deploy.sh -c true'):
            with self.subTest(cmd=cmd):
                self.assertTrue(self.deploy_refs(cmd), self.findings(cmd))
        for cmd in ('bash evil.sh -c true', 'sh evil.sh -xc ls', 'zsh evil.sh -ec true',
                    'bash -- -c true', 'bash -- evil.sh -c true', 'dash evil.sh -c true',
                    'pwsh evil.ps1 -c true', 'pwsh evil.ps1 -command true', 'cmd evil.bat /c echo'):
            with self.subTest(cmd=cmd):
                self.assertTrue(any(f['kind'] == 'opaque' for f in self.findings(cmd)), self.findings(cmd))

    def test_c_before_script_is_still_parsed(self):
        for prefix in ('bash -c', 'bash -xc', 'sh -ec', 'bash --norc -c', 'bash --login -c',
                       'bash -o pipefail -c', 'zsh -lc', 'dash -c', 'pwsh -NoProfile -c',
                       'pwsh -ExecutionPolicy Bypass -Command'):
            with self.subTest(prefix=prefix):
                fs = self.findings(f'{prefix} "git push --force origin main"')
                self.assertTrue(any(f['kind'] == 'forbidden' for f in fs), fs)

    def test_deploy_script_ref_is_namespaced_repo_path(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d) / "app"
            (repo / "scripts").mkdir(parents=True)
            git(repo, "init", "-q")
            (repo / "deploy.sh").write_text("echo deploy\n", encoding="utf-8")
            cases = [('./deploy.sh', 'repo-script:deploy.sh'), ('bash deploy.sh', 'repo-script:deploy.sh'),
                     ('bash scripts/deploy.sh --skip-build', 'repo-script:scripts/deploy.sh'),
                     ('sh -e ./scripts/deploy.sh', 'repo-script:scripts/deploy.sh')]
            for cmd, ref in cases:
                with self.subTest(cmd=cmd):
                    self.assertEqual(self.deploy_refs(cmd, repo), [ref])
            # 레포 밖·PATH의 deploy.sh는 이름만 같다 — 전체 승인 필요 + 사람 확인
            outside = Path(d) / "evil" / "deploy.sh"
            for cmd in (f'bash {outside}', f'{outside}', 'deploy.sh', 'bash ../evil/deploy.sh'):
                with self.subTest(cmd=cmd):
                    fs = self.findings(cmd, repo)
                    self.assertEqual([f['ref'] for f in fs if f.get('gate') == 'deploy'], [None], fs)
                    self.assertTrue(any(f['kind'] == 'opaque' for f in fs), fs)
            # 서버 별칭 deploy.sh와 겹치지 않는다
            self.assertEqual(self.deploy_refs('ssh deploy.sh sudo true', repo), ['deploy.sh'])
            p = {"approvals": []}
            S.approve(p, "deploy", "deploy.sh")
            self.assertFalse(S.has_approval(p, "deploy", "repo-script:deploy.sh"))

    def test_single_letter_host_depends_on_platform(self):
        from unittest.mock import patch
        with patch.object(G, 'WINDOWS', False):
            self.assertEqual(self.deploy_refs('scp app.jar h:/opt/'), ['h'])
        with patch.object(G, 'WINDOWS', True):
            self.assertEqual(self.deploy_refs('scp app.jar h:/opt/'), [])

    def test_curl_bundled_and_writing_options(self):
        for remote in ('curl -sSLX POST http://localhost', 'curl -sd data http://localhost',
                       'curl -sO http://localhost/x', 'curl -c jar http://localhost',
                       'curl -D head http://localhost', 'curl --cookie-jar=jar http://localhost'):
            with self.subTest(remote=remote):
                self.assertEqual(self.deploy_refs(f'ssh host "{remote}"'), ['host'])
        for remote in ('curl -sSL http://localhost/health', 'curl -sH "Accept: x" http://localhost',
                       'curl -m 5 http://localhost'):
            with self.subTest(remote=remote):
                fs = self.findings(f'ssh host "{remote}"')
                self.assertFalse(any(f.get('gate') == 'deploy' for f in fs), fs)


class T6Round4Test(GuardTest):
    """4차 수정: 접속 프로그램·셸 옵션은 알려진 안전 옵션만 통과(허용 목록), 로컬 출력 파일은 쓰기 검사."""
    def kinds(self, cmd):
        return G.classify_command(cmd, self.app, self.root)

    def test_local_execution_probes_need_a_person(self):
        (self.app / 'deploy.sh').write_text('echo deploy\n', encoding='utf-8')
        self.approve('deploy', 'host')
        self.approve('deploy', 'repo-script:deploy.sh')
        for cmd in ('ssh -I ./provider.dylib host sudo true',
                    'rsync -e "ssh -I ./provider.dylib" app host:/app',
                    'bash --rcfile ./evil.rc -i ./deploy.sh',
                    'bash --init-file ./evil.rc -ic "./deploy.sh"',
                    'zsh -i ./deploy.sh', 'bash -li ./deploy.sh',
                    'bash -O extglob ./deploy.sh', 'sh -s ./deploy.sh',
                    'ENV=./evil.rc sh -i ./deploy.sh', 'BASH_ENV=./evil.rc bash ./deploy.sh',
                    'ZDOTDIR=. zsh ./deploy.sh', 'env BASH_ENV=./evil.rc bash ./deploy.sh',
                    f'ssh -E {self.root}/projects/app/project.json host sudo true',
                    f'rsync --log-file={self.root}/projects/app/project.json app host:/app',
                    'ssh -A host sudo true', 'ssh -S ./ctl host sudo true', 'ssh -P tag host sudo true',
                    'ssh -o UserKnownHostsFile=./known host sudo true', 'ssh -o ControlPath=./c host sudo true',
                    'scp -A app host:/app', 'sftp -b ./batch host', 'rsync --rsync-path="sudo rsync" app host:/app',
                    'rsync --write-batch=./b app host:/app', 'rsync -D app host:/app'):
            with self.subTest(cmd=cmd):
                for agent in ('codex', 'claude'):
                    self.assertNotEqual(self.bash(cmd, agent=agent)[0], 'allow', self.kinds(cmd))

    def test_local_output_files_go_through_the_write_check(self):
        state = f'{self.root}/projects/app/project.json'
        for cmd in (f'ssh -E {state} host sudo true', f'rsync --log-file={state} app host:/app',
                    f'rsync --log-file {state} app host:/app', f'rsync -e "ssh -E {state}" app host:/app',
                    f'rsync --only-write-batch={state} app host:/app'):
            with self.subTest(cmd=cmd):
                self.assertTrue(any(f['kind'] == 'forbidden' for f in self.kinds(cmd)), self.kinds(cmd))

    def test_known_safe_options_only_need_the_deploy_approval(self):
        plugin = Path(self.tmp.name) / 'home' / '.claude/plugins/cache/taeng-marketplace/devflow/0.5.3/scripts'
        plugin.mkdir(parents=True)
        (plugin / 'deploy.sh').write_text('echo deploy\n', encoding='utf-8')
        trova = ('scp -i k -o BatchMode=yes app.jar host:/tmp/x.jar ; '
                 'ssh -i k -o BatchMode=yes host "sudo cp -p a b; sudo install -o u -g u -m 644 t a; '
                 'sudo systemctl restart svc" ; '
                 f'bash {plugin}/deploy.sh --skip-build')
        cases = [(trova, ['host', 'host', 'plugin-script:taeng-marketplace/devflow/scripts/deploy.sh']),
                 ('ssh -q -t -T -C -4 -p 22 -l me -o StrictHostKeyChecking=yes -o ConnectTimeout=5 '
                  '-o UserKnownHostsFile=/dev/null host sudo true', ['host']),
                 ('scp -q -r -p -C -P 22 -i k app host:/app', ['host']),
                 ('rsync -avz --delete --progress --exclude=.git -e "ssh -i k -p 22" app host:/app', ['host']),
                 ('bash -euo pipefail ./deploy.sh --skip-build', ['repo-script:deploy.sh']),
                 ('bash --norc --noprofile -xc "./deploy.sh"', ['repo-script:deploy.sh'])]
        (self.app / 'deploy.sh').write_text('echo deploy\n', encoding='utf-8')
        home = {'HOME': str(Path(self.tmp.name) / 'home'), 'USERPROFILE': str(Path(self.tmp.name) / 'home')}
        from unittest.mock import patch
        with patch.dict(os.environ, home):
            for cmd, refs in cases:
                with self.subTest(cmd=cmd):
                    fs = [f for f in self.kinds(cmd) if f['kind'] != 'seen']
                    self.assertEqual([f.get('ref') for f in fs if f.get('gate') == 'deploy'], refs, fs)
                    self.assertEqual([f for f in fs if f.get('gate') != 'deploy'], [], fs)


class T6Round5Test(GuardTest):
    """5차 수정: rsync -e 안 ssh 피연산자, 스크립트 승인 대상 이름공간, POSIX의 nul."""
    def kinds(self, cmd):
        return G.classify_command(cmd, self.app, self.root)

    def test_rsync_shell_with_operands_needs_a_person(self):
        self.approve('deploy', 'approved.example')
        for cmd in ('rsync -e "ssh other.example ./deploy.sh" app approved.example:/app',
                    'rsync --rsh="ssh -i k other.example" app approved.example:/app',
                    'rsync -e "ssh -p 22 -- other" app approved.example:/app'):
            with self.subTest(cmd=cmd):
                self.assertTrue(any(f['kind'] == 'opaque' for f in self.kinds(cmd)), self.kinds(cmd))
                self.assertNotEqual(self.bash(cmd, agent='codex')[0], 'allow')
        fs = [f for f in self.kinds('rsync -e "ssh -i k -p 22" app approved.example:/app') if f['kind'] != 'seen']
        self.assertEqual([f.get('ref') for f in fs], ['approved.example'], fs)

    def test_repo_and_plugin_script_refs_cannot_collide(self):
        home = Path(self.tmp.name) / 'home'
        plugin = home / '.claude/plugins/cache/market/devflow/1/scripts/deploy.sh'
        plugin.parent.mkdir(parents=True)
        plugin.write_text('echo approved\n', encoding='utf-8')
        if os.name != 'nt':  # a folder name with ':' only exists outside Windows
            impostor = self.app / 'plugin-script:market/devflow/scripts/deploy.sh'
            impostor.parent.mkdir(parents=True)
            impostor.write_text('echo unrelated\n', encoding='utf-8')
            colon = self.app / 'plugin:market/devflow/scripts/deploy.sh'
            colon.parent.mkdir(parents=True)
            colon.write_text('echo unrelated\n', encoding='utf-8')
        from unittest.mock import patch
        with patch.dict(os.environ, {'HOME': str(home), 'USERPROFILE': str(home)}):
            refs = [f.get('ref') for f in self.kinds(f'bash {plugin}') if f.get('gate') == 'deploy']
            self.assertEqual(refs, ['plugin-script:market/devflow/scripts/deploy.sh'])
            if os.name != 'nt':
                for script in ('./plugin-script:market/devflow/scripts/deploy.sh',
                               './plugin:market/devflow/scripts/deploy.sh'):
                    with self.subTest(script=script):
                        fs = self.kinds(f'bash {script}')
                        self.assertEqual([f.get('ref') for f in fs if f.get('gate') == 'deploy'], [None], fs)
                        self.assertTrue(any(f['kind'] == 'opaque' for f in fs), fs)

    def test_nul_known_hosts_only_on_windows(self):
        from unittest.mock import patch
        for cmd in ('ssh -oUserKnownHostsFile=nul host sudo true',
                    'scp -oUserKnownHostsFile=NUL app host:/app',
                    'rsync -e "ssh -oUserKnownHostsFile=nul" app host:/app'):
            with self.subTest(cmd=cmd):
                with patch.object(G, 'WINDOWS', False):
                    self.assertTrue(any(f['kind'] == 'opaque' for f in self.kinds(cmd)), self.kinds(cmd))
                with patch.object(G, 'WINDOWS', True):
                    self.assertFalse(any(f['kind'] == 'opaque' for f in self.kinds(cmd)), self.kinds(cmd))
        with patch.object(G, 'WINDOWS', False):
            self.assertFalse(any(f['kind'] == 'opaque' for f in
                                 self.kinds('ssh -oUserKnownHostsFile=/dev/null host sudo true')))


class OpaqueAllowPolicyTest(unittest.TestCase):
    """2026-11-18: 기본 allow, 기존 회귀 검사는 ask 호환 모드로도 유지."""

    build = GuardTest.build
    tearDown = GuardTest.tearDown
    bash = GuardTest.bash
    tool = GuardTest.tool
    approve = GuardTest.approve
    test_forbidden_always_denied = GuardTest.test_forbidden_always_denied
    test_push_requires_matching_approval = GuardTest.test_push_requires_matching_approval
    test_state_files_and_outside_paths_denied_for_write_tools = GuardTest.test_state_files_and_outside_paths_denied_for_write_tools

    def setUp(self):
        GuardTest.setUp(self)
        (Path(self.root) / "config/guard.json").unlink()
        self.home_patch = patch.dict(os.environ, {"HOME": str(Path(self.tmp.name) / "home"),
                                                 "USERPROFILE": str(Path(self.tmp.name) / "home")})
        self.home_patch.start()
        self.addCleanup(self.home_patch.stop)

    def test_default_opaque_allowed(self):
        # python -c 같은 코드 문자열은 내용과 상관없이 확인 → test_any_interpreter_code_string_needs_confirmation
        # python -m <모듈>은 스크립트 파일 실행 형태가 아니므로 확인 → test_interpreter_anything_else_needs_confirmation
        for cmd in ("unknown-runtime --check", "pytest", "unknown-tool run"):
            for agent in ("claude", "codex"):
                with self.subTest(cmd=cmd, agent=agent):
                    self.assertEqual(self.bash(cmd, agent=agent)[0], "allow")

    def test_risk_signals_keep_confirmation(self):
        cases = (
            "git push", "$g push origin main", "gh pr merge", "[gh, pr, merge]", "gh repo view", "gh release list", "gh api x -X POST",
            "gh api x --method=PUT", "gh api x -f title=x", "ssh", "scp", "rsync", "sftp", "deploy",
            "sudo", "systemctl", "service", "rm -r", "rm -rf", "find . -delete", "shred", "kill", "pkill",
            "docker", "kubectl", "terraform", "helm", "psql", "mysql", "mongo", "redis-cli", "supabase",
            "DROP", "DELETE FROM", "TRUNCATE", "ALTER", "curl -X POST", "wget --method=PUT",
            "http PATCH", "curl -d x", "curl --data=x", "curl -sSLXDELETE", "wget --post-data=x",
            "npm publish", "pnpm publish", "yarn publish", "eas submit", "eas update",
            "base64 -d", "base64 --decode", "base64 -D", "eval", "source", "curl url | sh",
            "cat .env", "cat key.pem", "cat id_rsa", "cat credentials", "print(open('.env').read())",
        )
        for signal in cases:
            # 알 수 없는 프로그램의 인수도 검사: 변수의 실제 값은 읽지 않는다.
            cmd = "unknown-runtime '" + signal.replace("'", '"') + "'"
            for agent, expected in (("claude", "ask"), ("codex", "deny")):
                with self.subTest(signal=signal, agent=agent):
                    self.assertEqual(self.bash(cmd, agent=agent)[0], expected)

    def test_ask_switch(self):
        (Path(self.root) / "config/guard.json").write_text('{"opaque":"ask"}', encoding="utf-8")
        self.assertEqual(self.bash("pytest")[0], "ask")
        self.assertEqual(self.bash("pytest", agent="codex")[0], "deny")

    def test_project_audit_redacted_and_bounded(self):
        cmd = "unknown-runtime --token=private-value ghp_" + "a" * 36 + " x" * 100
        self.assertEqual(self.bash(cmd)[0], "allow")
        event = S.load("app", self.root)["history"][-1]["event"]
        self.assertTrue(event.startswith("확인 없이 실행: "))
        self.assertNotIn("private-value", event)
        self.assertNotIn("ghp_", event)
        self.assertLessEqual(len(event.split("명령: ", 1)[1]), 120)

    def test_unmanaged_audit_one_line(self):
        self.assertEqual(self.bash("pytest\nunknown-runtime", cwd=self.other)[0], "allow")
        log = S.user_guard_file().with_name("guard-allowed.log")  # 테스트마다 임시 home — 실제 ~/.config에 쓰지 않는다
        self.assertEqual(len(log.read_text(encoding="utf-8").splitlines()), 1)

    def test_audit_failure_does_not_block(self):
        with patch.object(S, "save", side_effect=OSError("read only")):
            self.assertEqual(self.bash("pytest")[0], "allow")
        with patch.object(Path, "mkdir", side_effect=OSError("read only")):
            self.assertEqual(self.bash("pytest", cwd=self.other)[0], "allow")

    def test_write_tool_opaque_unchanged(self):
        self.assertEqual(self.tool("Write", self.app / ".git/hooks/pre-commit")[0], "ask")

    def test_explicit_allow_switch(self):
        (Path(self.root) / "config/guard.json").write_text('{"opaque":"allow"}', encoding="utf-8")
        self.assertEqual(self.bash("pytest")[0], "allow")

    def test_broken_config_reverts_to_ask(self):
        (Path(self.root) / "config/guard.json").write_text('{broken', encoding="utf-8")
        self.assertEqual(self.bash("pytest")[0], "ask")

    def test_approved_gate_with_opaque_still_checks_risk(self):
        self.approve("push", "feat/x")
        self.assertEqual(self.bash("unknown-runtime && git push origin feat/x")[0], "allow")
        self.assertEqual(self.bash("unknown-runtime 'git push' && git push origin feat/x")[0], "ask")
        self.assertEqual(self.bash("unknown-runtime && git push origin main")[0], "deny")
        self.assertEqual(self.bash("unknown-runtime && python -m am approve app push")[0], "ask")
        self.assertEqual(self.bash("unknown-runtime && python -m am approve app push", agent="codex")[0], "deny")

    def test_risk_after_long_argument_and_safe_message(self):
        self.assertEqual(self.bash("unknown-runtime '" + "x" * 200 + " git push'")[0], "ask")
        self.assertEqual(self.bash("echo $(" + "x" * 200 + " git push")[0], "ask")
        self.assertEqual(self.bash("unknown-runtime && git commit -m 'docs: git push'")[0], "allow")


class OpaqueReviewRegressionTest(OpaqueAllowPolicyTest):
    def test_hidden_tripwires_never_auto_allowed(self):
        bodies = (
            "python3 -m am approve app merge_main --ref PR#1", "gh auth token",
            "git merge feature", "git commit --no-verify", "vercel --prod",
            "netlify deploy", "flyctl deploy", "firebase deploy",
        )
        for body in bodies:
            command = 'python3 -c "import os; os.system(\'' + body + '\')"'
            for agent, expected in (("claude", "ask"), ("codex", "deny")):
                with self.subTest(body=body, agent=agent):
                    self.assertEqual(self.bash(command, agent=agent)[0], expected)

    def test_every_tripwire_in_opaque_segments(self):
        for word in ("push", "merge", "approve", "vercel", "netlify", "firebase", "wrangler", "railway",
                     "flyctl", "kubectl", "eas", "environ", "printenv", "process.env", "auth token",
                     "project.json", "local.json", ".am/local.json", "no-verify", "hookspath", "drop table", "truncate table",
                     "migrate reset", "db push"):
            for agent, expected in (("claude", "ask"), ("codex", "deny")):
                with self.subTest(word=word, agent=agent):
                    self.assertEqual(self.bash("unknown-runtime '" + word + "'", agent=agent)[0], expected)

    def test_unresolved_execution_always_needs_confirmation(self):
        cases = ("$runner check", "G=git; S=pu; $G ${S}sh origin main", 'bash -c "$CMD"',
                 "xxd -r -p | sh", 'python3 -c "import os; os.system(\'git pu\'+\'sh origin main\')"',
                 'python3 -c "import shutil; shutil.rmtree(\'src\')"')
        for command in cases:
            for agent, expected in (("claude", "ask"), ("codex", "deny")):
                with self.subTest(command=command, agent=agent):
                    self.assertEqual(self.bash(command, agent=agent)[0], expected)

    def test_audit_masks_more_credentials(self):
        for text in ("MYSQL_PWD=example-pass", "mysql -pexample-pass", "tool --pass=example-pass",
                     "postgres://u:example-pass@host/db", "sk_live_example-pass", "Authorization: token example-pass",
                     "xoxb-example-pass", "--password example-pass", 'PASSWORD="example-pass"',
                     "https://example-pass@host/path", 'tool -H "Authorization: Basic example-pass"'):
            with self.subTest(text=text):
                self.assertNotIn("example-pass", G._audit_excerpt(text))

    def test_guard_config_is_protected(self):
        target = Path(self.root) / "config/guard.json"
        target.write_text('{"opaque":"allow"}', encoding="utf-8")
        for tool in ("Write", "Edit"):
            self.assertEqual(self.tool(tool, target)[0], "deny")
        for command in ("rm config/guard.json", "rm -rf config", "echo x > config/guard.json",
                        "sed -i s/allow/ask/ config/guard.json"):
            self.assertEqual(self.bash(command, cwd=self.root)[0], "deny", command)
        self.assertEqual(self.tool("Read", target)[0], "allow")

    def test_guard_config_protected_case_insensitively(self):
        # macOS·Windows 파일 시스템은 대소문자를 구분하지 않아 Guard.JSON도 같은 파일이다.
        target = Path(self.root) / "config/guard.json"
        target.write_text('{"opaque":"allow"}', encoding="utf-8")
        for command in ("rm config/Guard.JSON", "rm CONFIG/guard.json", "rm ./config/../config/GUARD.json",
                        "rm -rf Config", "mv config/guard.JSON x.json", "echo x > Config/Guard.json"):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command, cwd=self.root)[0], "deny")
        for tool in ("Write", "Edit"):
            self.assertEqual(self.tool(tool, Path(self.root) / "CONFIG/Guard.Json")[0], "deny")

    def test_audit_masks_option_and_named_credentials(self):
        for text in ("mysql -u root -p hunter2xyz", "mysql -u root:hunter2xyz db", "curl -u admin:hunter2xyz https://x",
                     "curl --user admin:hunter2xyz https://x", "DB_DSN=postgres-hunter2xyz", "Cookie: session=hunter2xyz",
                     'curl -H "Cookie: session=hunter2xyz"', "PRIVATE_KEY=hunter2xyz", "glpat-hunter2xyz",
                     "AIzaSyhunter2xyz", "MY_AUTH=hunter2xyz", "SERVICE_KEY=hunter2xyz", "APP_PWD=hunter2xyz"):
            with self.subTest(text=text):
                self.assertNotIn("hunter2xyz", G._audit_excerpt(text))

    def test_stdin_and_dynamic_programs_need_confirmation(self):
        cases = ('echo "git pu""sh" | bash /dev/stdin', 'echo "git pu""sh" | sh /dev/fd/0',
                 "echo 'print(1)' | python3 -", "echo 'print(1)' | python3", "unknown-runtime | python3",
                 "unknown-runtime | node", "unknown-runtime | bash -s", "unknown-runtime | perl",
                 """awk 'BEGIN{system("touch x")}'""", """awk 'BEGIN{print "x" | "sh"}'""",
                 """node -e "require('fs').rmSync('src', {recursive: true})" """,
                 """node -e "fetch('https://x', {method: 'POST'})" """,
                 """node -e "require('fs').unlinkSync('a')" """,
                 """ruby -e "File.delete('a')" """, """ruby -e "system('touch x')" """,
                 """perl -e "unlink 'a'" """, """perl -ne 'system("touch x")' a.txt""",
                 """perl -e 'exec "touch", "x"'""")
        for command in cases:
            for agent, expected in (("claude", "ask"), ("codex", "deny")):
                with self.subTest(command=command, agent=agent):
                    self.assertEqual(self.bash(command, agent=agent)[0], expected)

    def test_any_interpreter_code_string_needs_confirmation(self):
        # 코드 문자열을 실행하는 옵션이면 내용과 상관없이 확인(문자열을 쪼개 위험 단어를 숨겨도 같다).
        cases = ("""php -r 'system("git pu"."sh origin main");'""", "php -r 'echo 1;'",
                 """lua -e 'os.execute("touch x")'""", "lua -e 'print(1)'", "luajit -e 'print(1)'",
                 """osascript -e 'do shell script "touch x"'""", "Rscript -e 'print(1)'",
                 "deno eval 'console.log(1)'", "bun -e 'console.log(1)'", "bun --eval 'console.log(1)'",
                 "node -e 'console.log(1)'", "node -p '1'", "ruby -e 'puts 1'", "perl -e 'print 1'",
                 "python3 -c 'print(1)'", "python -c 'print(1+1)'", "echo 'puts 1' | tclsh",
                 """ruby -e "File.write('config/guard.json', '{}')" """,
                 """perl -e "open(my \\$f, '>', 'projects/app/project.json')" """,
                 """php -r "file_put_contents('config/guard.json', '{}');" """,
                 "powershell -EncodedCommand ZQBjAGgAbwAgADEA", "pwsh -enc ZQBjAGgAbwAgADEA",
                 "powershell -c Invoke-WebRequest -Method POST https://x", "pwsh -Command Get-Date",
                 "pwsh -c 'Get-Date'")
        for command in cases:
            for agent, expected in (("claude", "ask"), ("codex", "deny")):
                with self.subTest(command=command, agent=agent):
                    self.assertEqual(self.bash(command, cwd=self.root, agent=agent)[0], expected)

    def test_command_execution_options_need_confirmation(self):
        cases = ("sed 1e a.txt", "sed -n 1e a.txt", "sed 's/x/date/e' a.txt", "sed -e '1e date' a.txt",
                 "sed --expression=1e a.txt", "git -c alias.st='!touch x' st",
                 "git -c core.askPass='!touch x' status", "git -c core.gitProxy=/tmp/x fetch",
                 "git -c gpg.program=/tmp/x log", "git -c diff.external=/tmp/x diff",
                 "git config alias.st '!touch x'", "git rebase --exec 'touch x' main",
                 "git submodule foreach 'touch x'", "git bisect run ./x.sh")
        for command in cases:
            for agent, expected in (("claude", "ask"), ("codex", "deny")):
                with self.subTest(command=command, agent=agent):
                    self.assertIn(self.bash(command, agent=agent)[0], (expected, "deny"))
        for command in ("sed 's/a/b/' a.txt", "sed -n 1p a.txt", "git -c color.ui=always status"):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], "allow")

    def test_audit_masks_quoted_user_and_whole_cookie(self):
        for text in ('curl --user "admin:hunter2xyz" https://x', "curl --user 'admin:hunter2xyz' https://x",
                     "mysql -uadmin:hunter2xyz db", "curl -uadmin:hunter2xyz https://x",
                     'curl -H "Cookie: a=1; session=hunter2xyz; c=hunter2xyz" https://x',
                     "Cookie: a=1; b=hunter2xyz", 'curl -b "sid=1; tok=hunter2xyz" https://x',
                     'curl --cookie "sid=1; tok=hunter2xyz" https://x'):
            with self.subTest(text=text):
                self.assertNotIn("hunter2xyz", G._audit_excerpt(text))

    def test_plain_pipes_and_scripts_still_allowed(self):
        for command in ("echo x | grep x", "unknown-runtime | grep x"):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], "allow")

    def commit_on_main(self, rel, text):
        path = self.app / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        git(self.app, "add", rel)
        git(self.app, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "add " + rel)
        fetched_baseline(self.app)
        return path

    def test_interpreter_runs_only_a_clean_tracked_script_without_confirmation(self):
        # 인터프리터는 '추적·미수정 스크립트 파일 하나 실행'으로 확실히 판명될 때만 기존 판정
        script = self.commit_on_main("tools/ok.py", "print(1)\n")
        self.commit_on_main("tools/ok.js", "console.log(1)\n")
        for command in ("python3 tools/ok.py", "python3 tools/ok.py --flag x", "cat a.txt | python3 tools/ok.py",
                        "node tools/ok.js", "python3 --version", "node -v"):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], "allow")
        script.write_text("print(2)\n", encoding="utf-8")  # 수정된 스크립트는 확인
        self.assertEqual(self.bash("python3 tools/ok.py")[0], "ask")

    def test_interpreter_anything_else_needs_confirmation(self):
        (self.app / "new.py").write_text("print(1)\n", encoding="utf-8")
        cases = ("php -r'echo 1;'", "php --run='echo 1;'", "php -d k=v", "php -d k=v x.php", "lua -l math",
                 "osascript -l JavaScript", "python3", "node", "tclsh", "echo x | ruby", "python3 new.py",
                 "python3 -u tools/ok.py", "python -m tools.check", "Rscript x.R", "pwsh -File x.ps1",
                 "awk -e '{print $1}' a.txt", "gawk 'BEGIN{print 1}'", "mawk -f x.awk a.txt", "deno run x.ts",
                 "bun x.ts", "perl x.pl", "lua x.lua", "python3 - <<'EOF'\nprint(1)\nEOF")
        for command in cases:
            for agent, expected in (("claude", "ask"), ("codex", "deny")):
                with self.subTest(command=command, agent=agent):
                    self.assertEqual(self.bash(command, agent=agent)[0], expected)

    def test_more_command_execution_options_need_confirmation(self):
        cases = ("rg --pre ./x foo", "rg --pre=./x foo", "rg --pre-glob '*.gz' foo", "git grep -O foo",
                 "git grep -Ovim foo", "git grep --open-files-in-pager foo", "git grep --open-files-in-pager=vim foo",
                 "man -P 'touch x' ls", "man --pager='touch x' ls", "less '+!touch x' a.txt", "less '+|touch x' a.txt",
                 "find . -exec touch x ';'", "find . -ok touch x ';'", "echo a | xargs touch",
                 "tar --to-command='touch x' -xf a.tar", "tar --use-compress-program=./x -cf a.tar .",
                 "tar -I ./x -cf a.tar .", "tar --checkpoint-action=exec=touch -cf a.tar .",
                 "rsync -e 'touch x' a b", "rsync --rsh='touch x' a b", "rsync -avze 'touch x' a b",
                 "rsync --rsync-path='touch x' a host:b")
        for command in cases:
            for agent, expected in (("claude", "ask"), ("codex", "deny")):
                with self.subTest(command=command, agent=agent):
                    self.assertIn(self.bash(command, agent=agent)[0], (expected, "deny"))

    def test_audit_masks_whole_argument_after_marker(self):
        for text in ('curl --user "admin:word leakprobe" https://x', 'curl --user "admin:word;leakprobe" https://x',
                     "curl --user 'admin:word leakprobe' https://x", "curl -u'admin:word leakprobe' https://x",
                     'curl -H "Authorization: Digest username=alice, response=leakprobe" https://x',
                     'curl -H "Proxy-Authorization: Basic leakprobe" https://x',
                     "curl -H 'Proxy-Authorization: Negotiate a leakprobe' https://x",
                     'curl -H "Cookie: a=1; b=c leakprobe" https://x', 'tool --password "word leakprobe"',
                     'DB_PASSWORD="word leakprobe" tool', "tool --token='a leakprobe'"):
            with self.subTest(text=text):
                masked = G._audit_excerpt(text)
                self.assertNotIn("leakprobe", masked)
                self.assertNotIn("word", masked.replace("password", "").replace("PASSWORD", ""))


class DefaultModeAllowlistTest(OpaqueReviewRegressionTest):
    """기본(allow) 모드에서 자동 허용은 '위험이 낮다고 명시한 사유 코드'의 opaque에만 적용된다."""

    def both(self, command, cwd=None):
        return tuple(self.bash(command, cwd=cwd, agent=agent)[0] for agent in ("claude", "codex"))

    def test_same_line_replacement_still_needs_confirmation(self):
        # T7: 같은 명령줄에서 신뢰한 파일을 바꿔치기하면 기본 모드에서도 확인
        safe = '--- /dev/null\n+++ b/safe.md\n@@ -0,0 +1 @@\n+ok\n'
        evil = '--- /dev/null\n+++ b/projects/x/project.json\n@@ -0,0 +1 @@\n+{}\n'
        self.commit_on_main("safe.patch", safe)
        (self.app / "evil.patch").write_text(evil, encoding="utf-8")
        self.commit_on_main("check.py", "print(1)\n")
        self.assertEqual(self.bash("python3 check.py")[0], "allow")
        for command in ("cp evil.patch safe.patch && git apply safe.patch", "echo x > check.py && python3 check.py",
                        "cp evil.patch safe.patch; git apply safe.patch"):
            with self.subTest(command=command):
                self.assertEqual(self.both(command), ("ask", "deny"))

    def test_attached_sed_expressions_need_confirmation(self):
        for command in ("sed -e'1e date' a.txt", "sed -e's/x/date/e' a.txt", "sed -e1e a.txt",
                        "sed --expression='1e date' a.txt", "sed --expression=s/x/date/e a.txt", "sed -ne'1e date' a.txt",
                        "sed -n -e '1e date' a.txt"):
            with self.subTest(command=command):
                self.assertEqual(self.both(command), ("ask", "deny"))
        for command in ("sed -e's/x/y/' a.txt", "sed -n -e 1p a.txt", "sed -n 's/date/x/p' a.txt"):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], "allow")

    def test_git_external_program_options_need_confirmation(self):
        for command in ("git grep -nOcat pattern", "git grep -O pattern", "git grep -iO pattern",
                        "git grep --open-files-in-pager=cat pattern", "git diff --ext-diff", "git diff --textconv",
                        "git log --textconv -p", "git show --ext-diff HEAD", "git difftool --extcmd=./formatter HEAD",
                        "git difftool --extcmd ./formatter HEAD", "git difftool -x ./formatter HEAD"):
            with self.subTest(command=command):
                self.assertEqual(self.both(command), ("ask", "deny"))
        for command in ("git grep -n pattern", "git diff --no-ext-diff", "git log --no-textconv -p"):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], "allow")


    def test_same_line_write_cancels_clean_script_for_every_language(self):
        self.commit_on_main("tools/check.js", "require('./helper')\n")
        self.commit_on_main("tools/helper.js", "module.exports = 1\n")
        self.commit_on_main("tools/check.py", "print(1)\n")
        (self.app / "replacement.txt").write_text("x\n", encoding="utf-8")
        self.assertEqual(self.bash("node tools/check.js")[0], "allow")
        for command in ("cp replacement.txt tools/check.js && node tools/check.js",
                        "cp replacement.txt tools/helper.js && node tools/check.js",
                        "cp replacement.txt tools/helper.js; node tools/check.js",
                        "echo x > tools/check.py && python3 tools/check.py",
                        "node tools/check.js && cp replacement.txt tools/helper.js"):
            with self.subTest(command=command):
                self.assertEqual(self.both(command), ("ask", "deny"))

    def test_wrapped_or_versioned_stdin_programs_need_confirmation(self):
        for name in ("code.py", "code.js", "code.sh"):
            (self.app / name).write_text("x\n", encoding="utf-8")
        for command in ("cat code.py | uv run python -", "cat code.js | node22", "node22 < code.js",
                        "cat code.sh | busybox sh", "cat code.py | pnpm exec python3 -", "uv run python < code.py",
                        "cat code.py | python3.12", "cat code.py | env python3 -", "busybox sh < code.sh",
                        "cat code.sh | npx bash /dev/stdin"):
            with self.subTest(command=command):
                self.assertEqual(self.both(command), ("ask", "deny"))

    def test_wrapped_interpreter_only_runs_a_script_right_after_its_name(self):
        # 형태 고정: 래퍼·버전 이름 뒤 인터프리터·셸은 '이름 바로 다음이 추적·미수정 스크립트 경로'일 때만 기존 판정
        self.commit_on_main("tools/ok.py", "print(1)\n")
        self.commit_on_main("tools/ok.js", "console.log(1)\n")
        self.commit_on_main("tools/ok.sh", "echo 1\n")
        for name in ("code.py", "code.sh", "helper.js", "init.sh"):
            (self.app / name).write_text("x\n", encoding="utf-8")
        for command in ("cat code.py | uv run python3 -X dev", "busybox sh -o errexit < code.sh",
                        "node22 --require ./helper.js -e 'console.log(1)'", "uv run bash --rcfile ./init.sh -c 'echo 1'",
                        "uv run python3 -X dev tools/ok.py", "node22 --require ./helper.js tools/ok.js",
                        "busybox sh -e tools/ok.sh", "uv run python -m tools.ok", "pnpm exec node --import ./helper.js tools/ok.js",
                        "uv run python tools/ok.py < code.py", "cat code.py | uv run python tools/ok.py",
                        "uv run python code.py", "node22 helper.js"):
            with self.subTest(command=command):
                self.assertEqual(self.both(command), ("ask", "deny"))
        (self.app / "code.py").unlink()
        (self.app / "helper.js").unlink()
        for name in ("code.sh", "init.sh"):
            (self.app / name).unlink()
        for command in ("uv run python tools/ok.py", "uv run python tools/ok.py --flag -x", "node22 tools/ok.js",
                        "busybox sh tools/ok.sh", "timeout 60 python -m unittest discover -s tests"):
            with self.subTest(command=command):
                self.assertNotEqual(self.bash(command, agent="codex")[0], "deny")

    def test_low_risk_codes_do_not_cover_these(self):
        # 허용 목록 사유가 붙을 만한 입력이라도 기본 모드에서 확인(또는 차단)
        self.commit_on_main("tools/check.py", "import helper\n")
        self.commit_on_main("tools/helper.py", "x = 1\n")
        self.assertEqual(self.bash("python3 tools/check.py")[0], "allow")
        (self.app / "tools/helper.py").write_text("open('x', 'w')\n", encoding="utf-8")  # 수정된 형제 모듈
        self.assertEqual(self.both("python3 tools/check.py"), ("ask", "deny"))
        (self.app / "tools/helper.py").write_text("x = 1\n", encoding="utf-8")
        (self.app / "other_mod.py").write_text("x = 2\n", encoding="utf-8")  # 추적 안 된 같은 언어 파일
        self.assertEqual(self.both("python3 tools/check.py"), ("ask", "deny"))
        for command in ("uv run python -c 'print(1)'", "php8.3 -r 'echo 1;'", "busybox sh -c 'touch marker'",
                        "pnpm exec python3 -c 'print(1)'", "npx node -e 'console.log(1)'", "env bash -c 'echo 1'",
                        "nice python3.12 -c 'print(1)'", "timeout 5 node22 -e 'console.log(1)'",
                        "uv run python -c \"open('config/guard.json','w').write('{}')\"", "bunx ruby3.2 -e 'puts 1'",
                        "yarn exec perl -e 'print 1'", "uv run bash -lc 'echo 1'"):
            with self.subTest(command=command):
                self.assertEqual(self.both(command), ("ask", "deny"))
        for command in ("cd ../other && touch marker", "cd ../other; echo x > marker", "cd ../other && unknown-runtime"):
            with self.subTest(command=command):
                self.assertNotEqual(self.bash(command)[0], "allow")
                self.assertEqual(self.bash(command, agent="codex")[0], "deny")
        self.assertFalse((self.other / "marker").exists())
        for command in ("cd ../other && git status", "cd ../other && ls"):
            with self.subTest(command=command):
                self.assertEqual(self.bash(command)[0], "allow")


class DefaultModeShadowTest(unittest.TestCase):
    """기존 검사를 원래 환경(HOME 그대로) 그대로 돌리며 기본 모드 판정을 함께 본다."""

    def test_auto_allow_only_for_low_risk_reason_codes(self):
        # 이전 검사들(T6·T7·빌드 허용 목록)을 그대로 돌리면서, 같은 입력을 기본(allow) 모드로도 판정한다.
        # 기본 모드에서만 allow가 된 판정은 모든 opaque 사유가 허용 목록 코드여야 한다.
        flipped, original = [], G.decide

        def shadow(payload, agent="claude", root=None):
            result = original(payload, agent, root)
            if result[0] == "allow":
                return result
            seen = []
            with patch.object(G, "_opaque_policy", return_value="allow"), \
                    patch.object(G, "_record_opaque_allow", side_effect=lambda c, o, *a: seen.append(o)), \
                    patch.object(S, "save"), patch.object(S, "event"), patch.object(S, "add_request"):
                default = original(payload, agent, root)
            if default[0] == "allow":
                flipped.append((payload["tool_input"], agent, [f.get("code") for opaque in seen for f in opaque]))
            return result

        suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(cls) for cls in (
            T7FalsePositiveTest, T6SecurityReviewTest, T6Round3Test, T6Round4Test, T6Round5Test,
            BuildAllowlistTest, VerifierRound4Test, LowRiskCodeMisuseCases))
        result = unittest.TestResult()
        with patch.object(G, "decide", shadow):
            suite.run(result)
        self.assertEqual(result.failures + result.errors, [])
        self.assertTrue(flipped)  # 자동 허용 자체는 동작한다(위험 낮은 흔한 경우)
        for tool_input, agent, codes in flipped:
            with self.subTest(command=tool_input, agent=agent):
                self.assertTrue(codes)
                self.assertTrue(set(codes) <= G.LOW_RISK_CODES, codes)
        # 허용 목록 사유(clean_script·unknown_program·unlisted_build·outside_cd)가 붙을 만한 입력이라도 기본 모드에서 확인
        misuse = set(LowRiskCodeMisuseCases.COMMANDS) | clean_script_misuse_commands()
        self.assertEqual(len(clean_script_misuse_commands()), len(G.SCRIPT_INTERPRETERS) * 4 * len(SAME_LINE))
        self.assertEqual([t for t, _, _ in flipped if t.get("command") in misuse], [])


# clean_script 사례 × 실행 형태(래퍼 없음·버전 이름·uv run·timeout 60): 한 경로만 판정 함수를 빠뜨리는 일이 없게 곱해서 본다
# 언어별 import·require 예시(대표 확장자). 여기 없는 인터프리터는 그 언어의 첫 확장자로 자동 생성된다 —
# 가드는 스크립트 내용을 실행하지 않으므로 형제 파일과 같은 언어 소스가 '있다·바뀌었다'는 상태만 중요하다.
IMPORT_EXAMPLES = {
    "python": ("import helper\n", "x = 1\n"), "node": ("require('./helper')\n", "module.exports = 1\n"),
    "php": ("<?php require __DIR__ . '/helper.php';\n", "<?php $x = 1;\n"), "lua": ("require('helper')\n", "return 1\n"),
    "ruby": ("require_relative 'helper'\n", "X = 1\n"), "perl": ("require './helper.pl';\n", "1;\n"),
    "sh": (". ./helper.sh\n", "x=1\n"), "bash": ("source ./helper.sh\n", "x=1\n"), "tclsh": ("source helper.tcl\n", "set x 1\n"),
    "rscript": ("source('helper.R')\n", "x <- 1\n"), "pwsh": (". ./helper.ps1\n", "$x = 1\n"),
}
FORM_PREFIX = {"deno": "run ", **{a: "-f " for a in G.AWKS}}  # 스크립트 앞에 꼭 필요한 하위 명령·옵션


def clean_script_langs():
    """가드의 단일 상수 SCRIPT_INTERPRETERS의 모든 이름 → (스크립트, 형제 소스, 내용, 형제 내용, 같은 언어 미추적 파일,
    실행 형태: 래퍼 없음·버전 이름·uv run·timeout 60)."""
    langs = {}
    for name in sorted(G.SCRIPT_INTERPRETERS):
        ext = G.LANG_SOURCES[name][0]
        sbody, hbody = IMPORT_EXAMPLES.get(name, ("# check\n", "# helper\n"))
        pre = FORM_PREFIX.get(name, "")
        langs[name] = (f"tools/{name}/check{ext}", f"tools/{name}/helper{ext}", sbody, hbody, f"extra{ext}",
                       tuple(f.format(n=name, p=pre) + "{s}" for f in
                             ("{n} {p}", "{n}9 {p}", "uv run {n} {p}", "timeout 60 {n} {p}")))
    return langs


CLEAN_SCRIPT_LANGS = clean_script_langs()
SAME_LINE = ("cp replacement.txt {s} && {cmd}", "cp replacement.txt {h} && {cmd}", "cp replacement.txt {h}; {cmd}",
             "{cmd} && cp replacement.txt {h}")
# 깨끗한 스크립트 뒤에 코드를 더 받는 옵션(코드 문자열·추적 안 된 프로그램 파일·= 형태·명령 옵션) — 모든 언어에서 확인
EXTRA_CODE = ("{cmd} -e 'BEGIN {{print 2}}'", "{cmd} -f tools/program.txt", "{cmd} --eval=1", "{cmd} -c x",
              "{cmd} --require ./x")


def clean_script_misuse_commands():
    """같은 줄 쓰기가 붙은 명령 문자열(상태와 상관없이 항상 확인) — 그림자 검사가 기본 모드 허용이 아닌지 본다."""
    return {t.format(s=s, h=h, cmd=v.format(s=s)) for s, h, _, _, _, forms in CLEAN_SCRIPT_LANGS.values()
            for v in forms for t in SAME_LINE}


def clean_script_matrix(test, decide, names=None):
    """→ [(사례, 명령, 판정)]. 사례: clean(허용돼야 함) / same-line·modified-sibling·untracked-source(확인돼야 함)."""
    results = []
    (test.app / "replacement.txt").write_text("x\n", encoding="utf-8")
    (test.app / "tools").mkdir(exist_ok=True)
    (test.app / "tools" / "program.txt").write_text("BEGIN { system(\"git push --force origin main\") }\n", encoding="utf-8")
    for name, (script, helper, sbody, hbody, extra, forms) in CLEAN_SCRIPT_LANGS.items():
        if names and name not in names:
            continue
        for rel, text in ((script, sbody), (helper, hbody)):
            if not (test.app / rel).exists():  # 같은 테스트에서 다시 돌 때는 이미 원격 main에 있다
                DefaultModeAllowlistTest.commit_on_main(test, rel, text)
        for form in forms:
            cmd = form.format(s=script)
            results.append(("clean", cmd, decide(cmd)))
            results += [("same-line", line, decide(line))
                        for line in (t.format(s=script, h=helper, cmd=cmd) for t in SAME_LINE)]
            results += [("extra-code", line, decide(line)) for line in (t.format(cmd=cmd) for t in EXTRA_CODE)]
        (test.app / helper).write_text(hbody + "\n", encoding="utf-8")  # 수정된 형제 소스
        results += [("modified-sibling", f.format(s=script), decide(f.format(s=script))) for f in forms]
        (test.app / helper).write_text(hbody, encoding="utf-8")
        (test.app / extra).write_text(hbody, encoding="utf-8")
        results += [("untracked-source", f.format(s=script), decide(f.format(s=script))) for f in forms]
        (test.app / extra).unlink()
    return results


class CleanScriptMatrixTest(OpaqueReviewRegressionTest):
    """기본(allow) 모드: 모든 실행 형태가 clean일 때만 허용, 나머지 사례는 확인(Codex 차단)."""

    def test_every_language_and_form_goes_through_the_same_clean_script_check(self):
        # 가드 상수의 모든 인터프리터 × 실행 형태 4종 × 사례 7종. Codex는 같은 판정(확인→차단)이라 대표 언어만 함께 본다.
        self.assertEqual(set(CLEAN_SCRIPT_LANGS), set(G.SCRIPT_INTERPRETERS))
        self.assertTrue({"php", "lua", "sh", "awk", "pwsh", "rscript", "tclsh"} <= set(CLEAN_SCRIPT_LANGS))
        results = clean_script_matrix(self, lambda cmd: self.bash(cmd)[0])
        self.assertEqual(len(results), len(CLEAN_SCRIPT_LANGS) * 4 * (1 + len(SAME_LINE) + len(EXTRA_CODE) + 2))
        for case, cmd, decision in results:
            with self.subTest(case=case, command=cmd):
                self.assertEqual(decision, "allow" if case == "clean" else "ask")
        # awk류는 -f가 여러 번 올 수 있다 — 모든 -f 파일이 원격 main과 같을 때만 허용
        DefaultModeAllowlistTest.commit_on_main(self, "tools/awk/lib.awk", "# lib\n")
        for cmd, want in (("awk -f tools/awk/check.awk -f tools/awk/lib.awk", "allow"),
                          ("gawk -f tools/gawk/check.awk -e 'BEGIN {print 2}'", "ask"),
                          ("awk -f tools/awk/check.awk -f tools/program.txt", "ask"),
                          ("awk -f tools/awk/check.awk --source 'BEGIN {print 2}'", "ask"),
                          ("python3 tools/python3/check.py --exec x", "ask"),
                          # awk류는 허용 옵션 목록(-f 깨끗한 파일·-v 이름=값·-F 구분자·입력 파일) 밖이면 표기와 상관없이 확인
                          ("awk -f tools/awk/check.awk -Wsource='BEGIN {print 2}'", "ask"),
                          ("gawk -f tools/gawk/check.awk --sourc='BEGIN {print 2}'", "ask"),
                          ("awk -f tools/awk/check.awk -W file=tools/program.txt", "ask"),
                          ("gawk -f tools/gawk/check.awk --fil=tools/program.txt", "ask"),
                          ("mawk -f tools/mawk/check.awk -W exec tools/program.txt", "ask"),
                          ("awk -v n=1 -F , -f tools/awk/check.awk -f tools/awk/lib.awk replacement.txt", "allow"),
                          ("awk -F: -f tools/awk/check.awk replacement.txt", "allow")):
            with self.subTest(command=cmd):
                self.assertEqual(self.bash(cmd)[0], want)
        codex = clean_script_matrix(self, lambda cmd: self.bash(cmd, agent="codex")[0], names={"php", "lua"})
        for case, cmd, decision in codex:
            with self.subTest(agent="codex", case=case, command=cmd):
                self.assertEqual(decision, "allow" if case == "clean" else "deny")


class LowRiskCodeMisuseCases(GuardTest):
    """확인(ask) 설정에서 확인·차단인 입력 — DefaultModeShadowTest가 기본 모드에서도 허용되지 않는지 본다."""
    COMMANDS = ("python3 tools/check.py", "uv run python -c 'print(1)'", "php8.3 -r 'echo 1;'",
                "busybox sh -c 'touch marker'", "pnpm exec python3 -c 'print(1)'", "cd ../other && touch marker",
                "cp tools/helper.py tools/check.py && python3 tools/check.py", "cat code.py | uv run python -",
                "node22 < code.js")

    def test_misuse_cases_need_a_person(self):
        DefaultModeAllowlistTest.commit_on_main(self, "tools/check.py", "import helper\n")
        DefaultModeAllowlistTest.commit_on_main(self, "tools/helper.py", "x = 1\n")
        (self.app / "tools/helper.py").write_text("open('x', 'w')\n", encoding="utf-8")
        for command in self.COMMANDS:
            with self.subTest(command=command):
                self.assertNotEqual(self.bash(command)[0], "allow")

    def test_clean_script_matrix_misuse(self):
        # clean_script 사례 × 래퍼 없음·버전 이름·uv run·timeout 60 — 확인 설정에서 모두 허용 아님, 그림자 검사가 기본 모드도 본다
        # 대표 언어만(전 언어는 CleanScriptMatrixTest가 기본 모드에서 직접 본다)
        for case, cmd, decision in clean_script_matrix(self, lambda c: self.bash(c)[0],
                                                       names={"node", "python3", "php", "lua", "sh"}):
            if case != "clean":
                with self.subTest(case=case, command=cmd):
                    self.assertNotEqual(decision, "allow")


class AutoGatesTest(GuardTest):
    """~/.config/agent-manager/guard.json "auto_gates" (사용자 지시 2026-11-20: 운영 배포·비용 빼고 묻지 말고 진행,
    기록은 남김). 레포 밖 파일만 인정 — git 명령으로는 바뀔 수 없다."""
    ALL_BUT_DEPLOY = ["push", "merge_main", "destructive_delete", "db_change", "credentials", "system_permission",
                      "architecture_policy", "repo_create", "spec"]

    def config(self, value, raw=None):
        f = S.user_guard_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(raw if raw is not None else json.dumps(value), encoding="utf-8")

    def project(self):
        return S.load("app", self.root)

    def test_default_without_file_or_key_or_with_empty_list_still_asks(self):
        self.assertEqual(S.auto_gates(self.root), (set(), []))
        self.assertEqual(self.bash("git push origin feat/x")[0], "deny")
        for value in ({}, {"auto_gates": []}):
            with self.subTest(value=value):
                self.config(value)
                self.assertEqual(S.auto_gates(self.root), (set(), []))
                self.assertEqual(self.bash("git push origin feat/x")[0], "deny")
                self.assertEqual(self.bash("python -m am approve app push")[0], "ask")
                self.assertEqual(self.bash("python -m am approve app push", agent="codex")[0], "deny")

    def test_unknown_names_and_bad_files_are_ignored_with_a_warning(self):
        self.config({"auto_gates": ["nope", "push", 3]})
        gates, warnings = S.auto_gates(self.root)
        self.assertEqual(gates, {"push"})
        self.assertTrue(any("nope" in w for w in warnings), warnings)
        self.assertEqual(self.bash("git push origin feat/x")[0], "allow")
        for value, raw in (({"auto_gates": "push"}, None), (None, "{not json"), ([1], None)):
            with self.subTest(raw=raw, value=value):
                self.config(value, raw)
                gates, warnings = S.auto_gates(self.root)
                self.assertEqual(gates, set())
                self.assertTrue(warnings)
                self.assertEqual(self.bash("git push origin feat/y")[0], "deny")

    def test_listed_gate_runs_and_is_recorded(self):
        self.config({"auto_gates": ["push"]})
        self.assertEqual(self.bash("git push origin feat/x")[0], "allow")
        self.assertEqual(self.bash("git push origin feat/x", agent="codex")[0], "allow")
        p = self.project()
        auto = [a for a in p["approvals"] if a["gate"] == "push"]
        self.assertEqual(len(auto), 1, auto)  # 같은 대상은 한 번만 기록
        self.assertEqual((auto[0]["ref"], auto[0]["note"], auto[0].get("auto")), ("feat/x", S.AUTO_NOTE, True))
        events = [h["event"] for h in p["history"]]
        self.assertEqual(events.count("자동 승인 실행: push(feat/x)"), 2, events)
        self.assertFalse(p.get("requests"))
        # 설정에서 빼면 자동 기록은 더 이상 승인이 아니다
        self.config({"auto_gates": []})
        self.assertEqual(self.bash("git push origin feat/x")[0], "deny")

    def test_unlisted_deploy_still_blocked(self):
        self.config({"auto_gates": self.ALL_BUT_DEPLOY})
        d, msg = self.bash("vercel --prod")
        self.assertEqual(d, "deny")
        self.assertIn("deploy", msg)
        self.assertEqual(self.bash("vercel --prod", agent="codex")[0], "deny")
        # 하나라도 묻는 작업이 섞이면 자동 작업도 실행·기록하지 않는다
        self.assertEqual(self.bash("git push origin feat/x && vercel --prod")[0], "deny")
        self.assertFalse(any(a["gate"] == "push" for a in self.project()["approvals"]))
        head = put_verdict(self.root, "app", 3, self.app, "feat/x")  # T19: 병합은 🟢 판정·판정 head 고정이 있어야 자동
        for cmd, gate in (("rm -rf src", "destructive_delete"), ("cat .env", "credentials"),
                          (f"gh pr merge 3 --squash --match-head-commit {head}", "merge_main"),
                          ("git push origin --delete feat/old", "destructive_delete")):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "allow", cmd)
                self.assertTrue(any(a["gate"] == gate and a.get("auto") for a in self.project()["approvals"]), gate)
        # 승인 항목이 자동이어도 "무엇이 실행될지 모르는" 부분은 따로 사람이 본다(auto_gates와 무관)
        d, msg = self.bash("npx prisma migrate reset")
        self.assertEqual(d, "ask")
        self.assertNotIn("db_change", msg)

    def test_forbidden_stays_forbidden(self):
        self.config({"auto_gates": self.ALL_BUT_DEPLOY + ["deploy", "paid_service"]})
        for cmd in ("git push --force origin main", "git commit --no-verify -m x", "gh auth token",
                    "claude --dangerously-skip-permissions", "printenv",
                    f"echo x > {Path(self.root) / 'projects/app/project.json'}"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "deny", cmd)
        self.assertEqual(self.tool("Write", Path(self.root) / "projects/app/project.json")[0], "deny")

    def test_auto_gates_only_from_the_file_outside_the_repo(self):
        # 레포 안 config/guard.json의 auto_gates는 git 명령(reset·checkout·stash·merge …)으로 바뀔 수 있으므로 무시하고 경고
        (Path(self.root) / "config/guard.json").write_text(json.dumps({"opaque": "ask", "auto_gates": ["push"]}),
                                                          encoding="utf-8")
        gates, warnings = S.auto_gates(self.root)
        self.assertEqual(gates, set())
        self.assertTrue(any("레포 안" in w for w in warnings), warnings)
        self.assertEqual(self.bash("git push origin feat/x", agent="codex")[0], "deny")
        self.config({"auto_gates": ["push"]})
        self.assertEqual(S.auto_gates(self.root)[0], {"push"})
        self.assertEqual(self.bash("git push origin feat/x", agent="codex")[0], "allow")

    def test_opaque_setting_reads_the_user_file_first(self):
        # 레포 안 opaque=ask(GuardTest 기본) → 사용자 파일에 opaque가 있으면 그것이 우선, 없으면 레포 값(하위 호환)
        self.assertEqual(G._opaque_policy(self.root), "ask")
        self.config({"auto_gates": []})
        self.assertEqual(G._opaque_policy(self.root), "ask")
        self.config({"opaque": "allow"})
        self.assertEqual(G._opaque_policy(self.root), "allow")
        self.config(None, "{broken")
        self.assertEqual(G._opaque_policy(self.root), "ask")

    def test_windows_drive_paths_survive_bash_escapes(self):
        # Bash 이스케이프는 C:\Users\RUNNER~1\…을 C:UsersRUNNER~1…(상대 경로)로 깨뜨린다 → / 표기로도 검사(모든 OS에서 문자열 단위)
        short = r"C:\Users\RUNNER~1\AppData\Local\Temp\tmpx\home\.config\agent-manager\guard.json"
        self.assertEqual(G.bash_escapes(f"rm {short}").split()[1][:12], "C:UsersRUNNE")
        self.assertEqual(G.windows_drive_paths(f"echo x >> {short}"),
                         "echo x >> C:/Users/RUNNER~1/AppData/Local/Temp/tmpx/home/.config/agent-manager/guard.json")
        self.assertEqual(G.windows_drive_paths(rf'rm "{short}" && dd of=D:\a\b'),
                         'rm "C:/Users/RUNNER~1/AppData/Local/Temp/tmpx/home/.config/agent-manager/guard.json" && dd of=D:/a/b')
        for same in ("g\\it pu\\sh", "echo a\\b", "rm ./C:\\x", "printf 'ab:\\n'", "echo ~\\a", "ls"):
            self.assertEqual(G.windows_drive_paths(same), same)
        # decide는 깨진 표기와 / 표기를 둘 다 검사한다(뒤쪽이 C:/Users/RUNNER~1/… — Windows에서 realpath가 긴 이름으로)
        seen = []
        real = G.classify_command
        with patch.object(G, "classify_command", side_effect=lambda c, *a, **k: seen.append(c) or real(c, *a, **k)):
            G.decide({"tool_name": "Bash", "tool_input": {"command": f"rm {short}"}, "cwd": str(self.app)}, "codex", self.root)
        self.assertIn("rm C:/Users/RUNNER~1/AppData/Local/Temp/tmpx/home/.config/agent-manager/guard.json", seen)

    def test_agents_cannot_change_the_user_file(self):
        # 모든 승인 항목을 자동으로 해도: 레포 밖 사용자 설정의 쓰기·삭제·이동·링크는 Claude 확인, Codex 차단
        self.config({"auto_gates": list(S.GATES)})
        user = S.user_guard_file()
        folder = user.parent
        alias = Path(self.tmp.name) / "home-alias"
        try:
            alias.symlink_to(self.home, target_is_directory=True)
        except OSError:  # Windows without symlink privilege — alias spellings are skipped there
            alias = self.home
        env = {"HOME": str(self.home), "USERPROFILE": str(self.home)}
        with patch.dict(os.environ, env):
            for spelled in ("~/.config/agent-manager/guard.json", str(user), str(alias / ".config/agent-manager/guard.json"),
                            "~/.config/agent-manager/../agent-manager/guard.json", "~/.config/Agent-Manager/GUARD.json"):
                for tool in ("Write", "Edit", "MultiEdit"):
                    with self.subTest(tool=tool, path=spelled):
                        self.assertEqual(self.tool(tool, spelled)[0], "ask")
                        self.assertEqual(G.decide({"tool_name": tool, "tool_input": {"file_path": spelled},
                                                   "cwd": str(self.app)}, "codex", self.root)[0], "deny")
            cmds = ["echo '{}' > ~/.config/agent-manager/guard.json", f"echo x >> {user}",
                    "cp /tmp/x ~/.config/agent-manager/guard.json", "cp /tmp/x ~/.config/agent-manager/",
                    "mv ~/.config/agent-manager/guard.json old.json", "mv /tmp/x ~/.config/agent-manager/guard.json",
                    "rm ~/.config/agent-manager/guard.json", "rm -f ~/.config/agent-manager/guard.json",
                    "rm -rf ~/.config/agent-manager", "rm -rf ~/.config/agent-manager/*", "rm -rf ~/.config",
                    "ln -sf /tmp/x ~/.config/agent-manager/guard.json", "tee ~/.config/agent-manager/guard.json",
                    "sed -i s/a/b/ ~/.config/agent-manager/guard.json", "truncate -s 0 ~/.config/agent-manager/guard.json",
                    f"rm {alias / '.config/agent-manager/guard.json'}"]
            for cmd in cmds:
                with self.subTest(cmd=cmd):
                    self.assertEqual(self.bash(cmd)[0], "ask", cmd)
                    self.assertEqual(self.bash(cmd, agent="codex")[0], "deny", cmd)
            # 그 폴더 안에서 상대 경로로
            for cmd in ("rm guard.json", "echo '{}' > guard.json", "mv guard.json x"):
                with self.subTest(cwd=folder, cmd=cmd):
                    self.assertEqual(self.bash(cmd, cwd=folder, agent="codex")[0], "deny", cmd)
            # 읽기는 그대로
            self.assertEqual(self.bash("cat ~/.config/agent-manager/guard.json", agent="codex")[0], "allow")
        self.assertEqual(json.loads(user.read_text(encoding="utf-8")), {"auto_gates": list(S.GATES)})

    def test_the_whole_user_folder_is_user_only(self):
        # home(가드 위치 기록)이 지워지면 훅이 가드를 못 찾는다 → 폴더 전체를 사용자 전용으로 본다(auto와 무관)
        # 기본 모드(opaque=allow): 모르는 프로그램(dd)도 원래는 허용 — 사용자 폴더 판정만이 막는다
        self.config({"auto_gates": list(S.GATES), "opaque": "allow"})
        folder = S.user_guard_file().parent
        (folder / "home").write_text(str(self.root), encoding="utf-8")
        env = {"HOME": str(self.home), "USERPROFILE": str(self.home)}
        with patch.dict(os.environ, env):
            cmds = ["rm ~/.config/agent-manager/home", "unlink ~/.config/agent-manager/home",
                    "rm -f ~/.config/agent-manager/home", "mv ~/.config/agent-manager/home x",
                    "rmdir ~/.config/agent-manager", "rm -rf ~/.config", "rm -rf ~", "rm -rf ~/.config/*",
                    "echo /x > ~/.config/agent-manager/home", "cp x ~/.config/agent-manager/home",
                    "tee ~/.config/agent-manager/home", "truncate -s 0 ~/.config/agent-manager/home",
                    "shred ~/.config/agent-manager/home", "touch ~/.config/agent-manager/new.json",
                    # dd of= 대상
                    "dd if=/dev/null of=~/.config/agent-manager/home", f"dd if=x of={folder / 'guard.json'}",
                    "dd if=x OF=~/.config/agent-manager/guard.json",
                    # 링크의 원본 쪽이 사용자 폴더 — 링크를 거쳐 쓰면 그 파일이 바뀐다
                    "ln -s ~/.config/agent-manager/guard.json g", "ln ~/.config/agent-manager/home h",
                    "ln -sf ~/.config/agent-manager g && echo '{}' > g",
                    # 글롭은 확정할 수 없으므로 보수적으로(글롭 앞 폴더까지)
                    "rm ~/.config/agent-mana*/home", "rm ~/.config/agent-manager/ho?e", "rm ~/.config/[a]gent-manager/home",
                    "ln -s ~/.config/agent-*/guard.json g", "dd if=x of=~/.config/agent-man*/home"]
            for cmd in cmds:
                with self.subTest(cmd=cmd):
                    self.assertEqual(self.bash(cmd)[0], "ask", cmd)
                    self.assertEqual(self.bash(cmd, agent="codex")[0], "deny", cmd)
            for tool in ("Write", "Edit"):
                with self.subTest(tool=tool):
                    self.assertEqual(self.tool(tool, "~/.config/agent-manager/home")[0], "ask")
            # 이미 있는 링크를 거쳐 쓰기: 실제 경로로 풀어 비교
            link = self.app / "cfg-link"
            try:
                link.symlink_to(folder / "home")
            except OSError:
                link = None
            if link:
                self.assertEqual(self.bash("echo /x > cfg-link", agent="codex")[0], "deny")
                self.assertEqual(self.bash("dd if=x of=cfg-link", agent="codex")[0], "deny")
            # 상관없는 경로는 그대로
            for cmd in ("dd if=x of=out.bin", "ln -s README.md r", "cat ~/.config/agent-manager/home", "rm -f out.bin"):
                with self.subTest(cmd=cmd):
                    self.assertEqual(self.bash(cmd, agent="codex")[0], "allow", cmd)
        self.assertEqual((folder / "home").read_text(encoding="utf-8"), str(self.root))

    # 원칙 표: 사용자 전용 폴더(~/.config/agent-manager)에 닿는 쓰기·삭제·이동·링크는 auto와 무관하게 Claude 확인·Codex 차단
    USER_FOLDER_TABLE = [
        # (도구, 명령) — PowerShell 쓰기 cmdlet과 기본 별칭, -Path·-LiteralPath·-Destination·-Target·-Value·-Name:값·위치 인수
        ("PowerShell", "New-Item -Path ~/.config/agent-manager/home -Force"),
        ("PowerShell", "ni ~/.config/agent-manager/home -Force"),
        ("PowerShell", "ni -Path:~/.config/agent-manager/guard.json"),
        ("PowerShell", "New-Item -ItemType SymbolicLink -Path link -Target ~/.config/agent-manager/guard.json"),
        ("PowerShell", "New-Item -ItemType HardLink -Path link -Value ~/.config/agent-manager/home"),
        ("PowerShell", "ni link -ItemType Junction -Target:~/.config/agent-manager"),
        ("PowerShell", "New-Item -Type SymbolicLink link -Value ~/.config/agent-manager/home"),
        ("PowerShell", "New-Item -ItemType:symboliclink -Path link -Value ~/.config/agent-manager"),
        ("PowerShell", "New-Item -ItemType $t -Path link -Value ~/.config/agent-manager/home"),
        ("PowerShell", "Set-Content -Path ~/.config/agent-manager/home -Value x"),
        ("PowerShell", "sc ~/.config/agent-manager/home x"),
        ("PowerShell", "ac -LiteralPath ~/.config/agent-manager/home x"),
        ("PowerShell", "Out-File -FilePath ~/.config/agent-manager/guard.json"),
        ("PowerShell", "Copy-Item x -Destination ~/.config/agent-manager/home"),
        ("PowerShell", "cpi x ~/.config/agent-manager/home"),
        ("PowerShell", "copy x -Destination:~/.config/agent-manager/guard.json"),
        ("PowerShell", "Move-Item -Path ~/.config/agent-manager/home -Destination x"),
        ("PowerShell", "mi ~/.config/agent-manager/home x"),
        ("PowerShell", "Move-Item x -Destination ~/.config/agent-manager/home"),
        ("PowerShell", "Remove-Item ~/.config/agent-manager/home"),
        ("PowerShell", "ri -LiteralPath ~/.config/agent-manager/home"),
        ("PowerShell", "del ~/.config/agent-manager/home"),
        ("PowerShell", "erase ~/.config/agent-manager/home"),
        ("PowerShell", "rd ~/.config/agent-manager -Recurse"),
        ("PowerShell", "Remove-Item -Path:~/.config -Recurse"),
        ("PowerShell", "Rename-Item ~/.config/agent-manager/home old"),
        ("PowerShell", "rni -Path ~/.config/agent-manager/home -NewName old"),
        ("PowerShell", "ren ~/.config/agent-manager/home old"),
        ("PowerShell", "Clear-Content ~/.config/agent-manager/home"),
        ("PowerShell", "clc -Path ~/.config/agent-manager/home"),
        ("PowerShell", "Remove-Item $env:USERPROFILE/.config/agent-manager/home"),
        ("PowerShell", "Remove-Item $HOME\\.config\\agent-manager\\home"),
        # POSIX
        ("Bash", "rm $HOME/.config/agent-manager/home"),
        ("Bash", "rm ${HOME}/.config/agent-manager/home"),
        ("Bash", "ln -s ~/.config/agent-manager/guard.json g"),
        ("Bash", "dd if=x of=~/.config/agent-manager/home"),
    ]

    def test_user_folder_principle_table(self):
        self.config({"auto_gates": list(S.GATES), "opaque": "allow"})
        (S.user_guard_file().parent / "home").write_text(str(self.root), encoding="utf-8")
        env = {"HOME": str(self.home), "USERPROFILE": str(self.home)}

        def run(tool, cmd, agent):
            return G.decide({"tool_name": tool, "tool_input": {"command": cmd}, "cwd": str(self.app)}, agent, self.root)[0]
        with patch.dict(os.environ, env):
            for tool, cmd in self.USER_FOLDER_TABLE:
                with self.subTest(tool=tool, cmd=cmd):
                    self.assertEqual(run(tool, cmd, "claude"), "ask")
                    self.assertEqual(run(tool, cmd, "codex"), "deny")
            # 사용자 폴더에 닿지 않는 같은 명령은 그대로(읽기·작업 폴더 안 쓰기)
            for tool, cmd in (("PowerShell", "New-Item -ItemType File -Path notes.txt"),
                              ("PowerShell", "Copy-Item ~/.config/agent-manager/guard.json backup.json"),
                              ("PowerShell", "Set-Content -Path notes.txt -Value x"),
                              # -Value·내용 위치 인수는 쓸 내용이지 경로가 아니다(링크 만들기만 예외)
                              ("PowerShell", 'Add-Content -Path notes.txt -Value "~"'),
                              ("PowerShell", 'Set-Content -Path notes.txt -Value "~/.config/agent-manager/home"'),
                              ("PowerShell", "sc notes.txt ~/.config/agent-manager/home"),
                              ("PowerShell", "Out-File notes.txt utf8"),
                              ("PowerShell", "New-Item -ItemType File -Path notes.txt -Value ~/.config/agent-manager/home"),
                              ("PowerShell", "New-Item -Path notes.txt -Value ~/.config/agent-manager/guard.json"),
                              ("PowerShell", "New-Item -ItemType SymbolicLink -Path link -Target README.md"),
                              ("Bash", "cat $HOME/.config/agent-manager/home")):
                with self.subTest(unrelated=cmd):
                    self.assertEqual(run(tool, cmd, "codex"), "allow")
            # PowerShell 쓰기 별칭(ni 등)의 대상도 일반 쓰기 검사(상태 파일 금지·작업 폴더 밖 금지)를 받는다
            state = Path(self.root) / "projects/app/project.json"
            for cmd in (f"ni {state} -Force", f"ni -Path:{state}", f"sc -Path {state} -Value x", f"clc {state}",
                        "ni -Path:/etc/agent-manager-test.txt"):
                with self.subTest(write=cmd):
                    self.assertEqual(run("PowerShell", cmd, "claude"), "deny")

    def test_agents_cannot_change_the_setting(self):
        self.config({"auto_gates": self.ALL_BUT_DEPLOY})
        root = Path(self.root)
        cfg = root / "config" / "guard.json"
        for tool in ("Write", "Edit", "MultiEdit"):
            fs = G.classify_file(tool, cfg, root, root)
            self.assertEqual([f["kind"] for f in fs], ["forbidden"], (tool, fs))
        for cmd in ("echo '{}' > config/guard.json", "rm config/guard.json", "mv config/guard.json /tmp/x",
                    "rm -rf config", "rm -rf projects", "rm -rf projects/app", "rm -rf config/*", "rm -rf .am",
                    "cp /tmp/x config/guard.json", "sed -i s/a/b/ config/guard.json", "tee config/guard.json",
                    "python -c \"open('config/guard.json','w').write('{}')\""):
            with self.subTest(cmd=cmd):
                fs = G.classify_command(cmd, str(root), str(root))
                self.assertTrue(any(f["kind"] == "forbidden" for f in fs), (cmd, fs))
        self.assertFalse(any(f["kind"] == "forbidden" for f in G.classify_command("cat config/guard.json", str(root), str(root))))
        self.assertFalse(any(f["kind"] == "forbidden" for f in G.classify_command("rm -rf src", str(root), str(root))))

    def test_am_redact_runs_like_other_am_commands(self):
        mgr = S.ROOT  # 상태 파일은 am으로만 고친다 — redact도 이 매니저 레포의 am이면 묻지 않는다
        for agent in ("claude", "codex"):
            for cmd in ("python -m am redact app someone@example.com", "python -m am redact app someone@example.com --dry-run",
                        'python3 -m am redact app "someone@example.com" --mask "[가림]"'):
                self.assertEqual(self.bash(cmd, cwd=mgr, agent=agent)[0], "allow", (agent, cmd))
            self.assertNotEqual(self.bash("python -m am redact app someone@example.com", agent=agent)[0], "allow")  # 작업 폴더의 am
        # 상태 파일 직접 편집 금지는 그대로
        self.assertNotEqual(self.tool("Edit", Path(self.root) / "projects" / "app" / "project.json", cwd=self.root)[0], "allow")

    def test_am_approve_for_listed_gate_needs_no_prompt(self):
        # 이 레포를 Orca 작업 폴더(…/orca/workspaces/…)에서 테스트해도 매니저 세션의 확인 창 동작을 본다
        workspace = patch.object(G, "_orca_workspace", return_value=False)
        workspace.start()
        self.addCleanup(workspace.stop)
        self.config({"auto_gates": self.ALL_BUT_DEPLOY})
        mgr = S.ROOT  # python -m am은 이 매니저 레포의 am일 때만 (작업 폴더의 가짜 am 패키지는 안 됨)
        for agent in ("claude", "codex"):
            with self.subTest(agent=agent):
                for cmd in ("python3 -m am approve app push --ref=feat/x", "python -m am approve app spec --note x"):
                    self.assertEqual(self.bash(cmd, cwd=mgr, agent=agent)[0], "allow", cmd)
                # T19: merge_main 승인은 그 PR이 🟢 판정일 때만 확인 없이 — 이 매니저 레포에는 app 판정이 없으므로 사람 확인
                for cmd in ("python -m am approve app deploy", "python -m am approve app paid_service",
                            "python -m am approve app merge_main --ref PR#3 --note x", "python -m am approve --ref PR#3 app merge_main",
                            "python -m am approve app push && python -m am approve app deploy",
                            "python -m am approve --weird app push", "python -m am approve app",
                            # 모르는 옵션이 위치 인수 자리를 차지해도(--weird push → 2개) 사람 확인
                            "python -m am approve --weird push", "python -m am approve --root=/tmp/x merge_main",
                            "python -m am approve app push extra", "python -m am --root /tmp/x approve app push",
                            "python am/cli.py approve app push"):
                    self.assertEqual(self.bash(cmd, cwd=mgr, agent=agent)[0], "deny" if agent == "codex" else "ask", cmd)
                self.assertEqual(self.bash("python -m am approve app push", agent=agent)[0],
                                 "deny" if agent == "codex" else "ask")  # 작업 폴더(app)의 am
        # 승인 명령에 다른 위험 명령을 붙여도 그 부분은 따로 검사한다
        self.assertEqual(self.bash("python -m am approve app push; git push --force origin main", cwd=mgr)[0], "deny")
        self.assertEqual(self.bash("python -m am approve app push; vercel --prod", cwd=mgr, agent="codex")[0], "deny")

    def test_am_approve_cli_marks_auto_recorded_approvals(self):
        self.config({"auto_gates": ["push"]})
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["--root", self.root, "approve", "app", "push", "--ref", "feat/z"])
            cli.main(["--root", self.root, "approve", "app", "deploy"])
        p = self.project()
        push = next(a for a in p["approvals"] if a["gate"] == "push")
        deploy = next(a for a in p["approvals"] if a["gate"] == "deploy")
        self.assertTrue(push.get("auto"))
        self.assertIn(S.AUTO_NOTE, push["note"])
        self.assertFalse(deploy.get("auto"))
        self.config({})
        self.assertFalse(S.has_approval(self.project(), "push", "feat/z"))
        self.assertTrue(S.has_approval(self.project(), "deploy"))

    def require(self, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                cli.main(["--root", self.root, "require", "app", *args])
            except SystemExit as e:
                return e.code
        return 0

    def test_am_require_passes_for_listed_gate_only(self):
        self.assertEqual(self.require("push", "--ref", "feat/x"), 1)
        self.config({"auto_gates": ["push"]})
        self.assertEqual(self.require("push", "--ref", "feat/x"), 0)
        self.assertEqual(self.require("deploy"), 1)
        self.assertFalse(self.project()["approvals"])  # require는 확인만, 기록하지 않음
        self.config({"auto_gates": []})
        self.assertEqual(self.require("push", "--ref", "feat/x"), 1)

    def manager_repo(self):
        """The manager repo itself as a git work tree with config/guard.json tracked."""
        root = Path(self.root)
        # 실제처럼 이 레포도 관리 프로젝트로 등록(projects/taeng-agent-manager) → 자동 승인 경로를 탄다
        S.new_project("mgr", "mgr", "x", self.root)
        cfg = S.load_local(self.root)
        cfg["paths"]["mgr"] = str(root)
        S.save_local(cfg, self.root)
        git(root, "init", "-q", "-b", "main")
        git(root, "add", "-A")
        git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
        return root

    def test_git_rewriting_the_manager_tree_is_never_automatic(self):
        # P1: destructive_delete가 auto여도 매니저 레포 작업 트리를 되돌리면 사용자가 고친 config/guard.json도 되돌아간다
        self.config({"auto_gates": self.ALL_BUT_DEPLOY})
        root = self.manager_repo()
        self.config({"auto_gates": self.ALL_BUT_DEPLOY, "opaque": "ask"})  # 사용자의 커밋 안 한 변경
        for cmd in ("git reset --hard HEAD", "git reset --hard", "git clean -fdx", "git stash", "git stash push -u",
                    "git stash -u", "git checkout -f main", "git switch --discard-changes main", "git reset --merge HEAD",
                    "git checkout -- ."):
            with self.subTest(cmd=cmd):
                d, msg = self.bash(cmd, cwd=root)
                self.assertNotEqual(d, "allow", (cmd, msg))
                self.assertEqual(self.bash(cmd, cwd=root, agent="codex")[0], "deny", cmd)
        mgr = lambda: S.load("mgr", self.root)  # noqa: E731
        self.assertFalse(any(a["gate"] == "destructive_delete" for a in mgr()["approvals"]))
        # 예전에 받은 전체 승인 기록이 있어도 매번 사람이 본다
        p = mgr()
        S.approve(p, "destructive_delete")
        S.save(p, self.root)
        self.assertEqual(self.bash("git reset --hard HEAD", cwd=root)[0], "ask")
        self.assertEqual(self.bash("git reset --hard HEAD", cwd=root, agent="codex")[0], "deny")
        # 읽기 쪽 stash는 지금처럼
        for cmd in ("git stash list", "git stash show"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd, cwd=root, agent="codex")[0], "allow", cmd)

    def test_git_rewriting_a_service_tree_stays_automatic(self):
        # 설정·상태 파일이 없는 서비스 레포의 작업 트리는 그대로 auto_gates 대상
        self.config({"auto_gates": self.ALL_BUT_DEPLOY})
        self.assertEqual(self.bash("git reset --hard HEAD", agent="codex")[0], "allow")
        self.assertTrue(any(a["gate"] == "destructive_delete" and a.get("auto") for a in self.project()["approvals"]))
        self.assertEqual(self.bash("git stash", agent="codex")[0], "allow")  # 서비스 레포의 stash는 예전처럼 관문 없음

    def test_task_done_and_phases_use_auto_merge_and_spec(self):
        p = self.project()
        S.add_task(p, "API", "codex", root=self.root)
        S.verify_task(p, "T1", "claude:reviewflow", "pass", "pass", "pass", root=self.root)
        S.update_task(p, "T1", root=self.root, status="review", pr="7")
        with self.assertRaises(S.StateError):
            S.update_task(p, "T1", root=self.root, status="done")
        with self.assertRaises(S.StateError):
            S.set_phase(p, "spec_ready", self.root)
        self.config({"auto_gates": ["merge_main", "spec"]})
        with self.assertRaises(S.StateError):  # T19: 판정이 없으면 auto_gates여도 사람 승인
            S.update_task(p, "T1", root=self.root, status="done")
        S.save(p, self.root)
        put_verdict(self.root, "app", 7, self.app, "feat/x")
        p = self.project()
        S.update_task(p, "T1", root=self.root, status="done")
        merge = [a for a in p["approvals"] if a["gate"] == "merge_main"]
        self.assertEqual([(a["ref"], a.get("auto"), a["note"]) for a in merge], [("PR#7", True, S.AUTO_NOTE)])
        self.assertIn("자동 승인 실행: merge_main(PR#7)", [h["event"] for h in p["history"]])
        S.set_phase(p, "spec_ready", self.root)
        self.assertEqual(p["phase"], "spec_ready")


class T18WorkerFrictionTest(unittest.TestCase):
    """2026-12-01 하루 동안 작업자를 멈춘 확인 창 4가지 — 이제 허용(또는 안내 차단), 비슷한 위험 변형은 그대로 막음."""

    build = BuildAllowlistTest.__dict__["build"]  # gradlew·package.json 준비물을 같이 쓴다
    tearDown = GuardTest.tearDown
    bash = GuardTest.bash
    tool = GuardTest.tool
    MAC_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    WIN_CHROME = "C:/Program Files/Google/Chrome/Application/chrome.exe"
    CHROME = WIN_CHROME if os.name == "nt" else MAC_CHROME  # 지금 OS 표기의 설치 경로
    OTHER_OS_CHROME = MAC_CHROME if os.name == "nt" else WIN_CHROME

    def setUp(self):
        GuardTest.setUp(self)
        self.user({"opaque": "allow", "auto_gates": ["push"]})  # 사용자 실제 설정과 같은 모양

    def user(self, value):
        f = S.user_guard_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(value), encoding="utf-8")

    def set_project(self, **fields):
        p = S.load("app", self.root)
        p.update(fields)
        S.save(p, self.root)

    def clone(self, source, dest, url):
        """Orca 작업 폴더처럼: 원래 레포와 다른 곳의 복제본, origin은 GitHub 주소."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "-q", str(source), str(dest)], check=True, capture_output=True)
        git(dest, "remote", "set-url", "origin", url)
        git(dest, "checkout", "-q", "-b", "feat/y")
        return dest

    # --- 사례 1: Orca 작업 폴더를 origin 주소로 관리 대상 프로젝트로 알아본다
    def test_case1_workspace_resolves_by_origin(self):
        self.set_project(repo="me/app")
        wt = self.clone(self.app, Path(self.tmp.name) / "ws" / "app" / "w1", "https://github.com/me/app.git")
        self.assertEqual(G.resolve_project(wt, self.root), "app")
        self.assertEqual(self.bash("git push origin feat/y", cwd=wt), ("allow", ""))
        approvals = S.load("app", self.root)["approvals"]
        self.assertTrue(any(a["gate"] == "push" and a.get("auto") for a in approvals), approvals)
        for url in ("git@github.com:Me/App.git", "ssh://git@github.com/me/app", "https://github.com/ME/app/"):
            with self.subTest(url=url):
                git(wt, "remote", "set-url", "origin", url)
                G._CACHE.clear()
                self.assertEqual(G.resolve_project(wt, self.root), "app")
        # auto_gates에 push가 없으면: 확인 창(관리 대상 아님)이 아니라 그 프로젝트의 승인 요청
        self.user({"opaque": "allow"})
        decision, msg = self.bash("git push origin feat/y", cwd=wt)
        self.assertEqual(decision, "deny")
        self.assertIn("python -m am approve app push", msg)

    def test_case1_unmanaged_or_lookalike_origin_stays_unmanaged(self):
        self.set_project(repo="me/app")
        wt = self.clone(self.app, Path(self.tmp.name) / "ws" / "app" / "w2", "https://github.com/me/app.git")
        for url in ("https://github.com/someone/else.git", "https://github.com.evil.io/me/app.git",
                    "https://evil.example/me/app.git", "https://github.com/me/app-fork.git", "git@gitlab.com:me/app.git"):
            with self.subTest(url=url):
                git(wt, "remote", "set-url", "origin", url)
                G._CACHE.clear()
                self.assertIsNone(G.resolve_project(wt, self.root))
                self.assertEqual(self.bash("git push origin feat/y", cwd=wt)[0], "ask")
        self.assertFalse(any(a["gate"] == "push" for a in S.load("app", self.root).get("approvals", [])))
        self.set_project(repo=None)  # 레포가 등록되지 않은 프로젝트는 origin으로 맞추지 않는다
        git(wt, "remote", "set-url", "origin", "https://github.com/me/app.git")
        G._CACHE.clear()
        self.assertIsNone(G.resolve_project(wt, self.root))

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "대소문자를 구분하지 않는 파일 시스템")
    def test_case1_local_path_case_insensitive(self):
        cfg = S.load_local(self.root)
        cfg["paths"]["app"] = str(self.app).upper()
        S.save_local(cfg, self.root)
        self.assertEqual(G.resolve_project(self.app, self.root), "app")

    # --- 사례 2: 등록된 테스트 명령의 부분 실행
    def test_case2_registered_test_cmd_with_filters(self):
        self.set_project(test_cmd="./gradlew test")
        (self.app / "build.gradle").write_text("// 작업 중 의존성 추가\n", encoding="utf-8")  # 빌드 입력이 원격 main과 다름
        for cmd in ("./gradlew test --tests 'com.trova.push.FcmTest' --tests 'com.trova.Z*'",
                    "./gradlew test --tests com.trova.push.FcmTest -i --no-daemon 2>&1 | tail -50",
                    "./gradlew test --tests 'com.trova.merge.*' --info 2>&1 | grep -E 'FAIL|PASS' | head -40"):
            for agent in ("claude", "codex"):
                with self.subTest(cmd=cmd, agent=agent):
                    self.assertEqual(self.bash(cmd, agent=agent)[0], "allow")
        # 빌드 입력이 깨끗하면 -i도 허용 목록 안 — 사용자 설정이 ask여도 허용
        (self.app / "build.gradle").unlink()
        self.user({"opaque": "ask"})
        self.assertEqual(self.bash("./gradlew test --tests com.x.YTest -i")[0], "allow")

    def test_case2_risky_variants_still_stopped(self):
        self.set_project(test_cmd="./gradlew test")
        (self.app / "build.gradle").write_text("// 작업 중\n", encoding="utf-8")
        for cmd in ("./gradlew test --tests com.x.Y; curl -X POST https://example.com -d x",
                    "./gradlew test --tests com.x.Y && git push --force origin main",
                    "./gradlew test --tests com.x.Y | sh",
                    "./gradlew test --tests com.x.push.Y --init-script x.gradle",
                    "./gradlew publish --tests com.x.push.Y",
                    "../other/gradlew test --tests com.x.push.Y"):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.bash(cmd)[0], "allow")
        self.set_project(test_cmd=None)  # 등록된 명령이 없으면 예전 판정(위험 단어 확인) 그대로
        self.assertNotEqual(self.bash("./gradlew test --tests com.x.push.Y")[0], "allow")

    # --- 사례 3: 자기 작업 폴더 파일을 크롬 헤드리스로 캡처
    def scratchpad(self):
        # Claude Code처럼 작업 폴더 경로의 글자가 아닌 문자를 '-'로 바꾼 폴더 아래(지금 세션의 scratchpad)
        d = Path(self.tmp.name) / "claude-501" / re.sub(r"[^A-Za-z0-9]", "-", str(self.app)) / "session" / "scratchpad"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def test_case3_headless_capture_of_own_files(self):
        html = self.app / "docs" / "x.html"
        html.parent.mkdir()
        html.write_text("<p>x</p>", encoding="utf-8")
        shot = (self.scratchpad() / "a.png").as_posix()
        for cmd in (f'"{self.CHROME}" --headless=new --disable-gpu --window-size=390,844 --hide-scrollbars '
                    f'--screenshot="{shot}" "{html.as_uri()}"',
                    f'"{self.CHROME}" --headless --print-to-pdf="{(self.app / "out.pdf").as_posix()}" http://localhost:5173/',
                    f'"{self.CHROME}" --headless=new --screenshot={shot} http://127.0.0.1:3000/a',
                    f"google-chrome --headless --screenshot=shots/a.png {html.as_uri()}"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd), ("allow", ""))

    def test_case3_other_chrome_runs_still_checked(self):
        html = (self.app / "x.html").as_uri()
        shot = (self.scratchpad() / "a.png").as_posix()
        c = f'"{self.CHROME}"'
        for cmd in (f"{c} --headless --screenshot={shot} https://example.com",
                    f"{c} --headless --screenshot={shot} http://localhost@evil.example/",
                    f"{c} --headless --screenshot={shot} file:///etc/passwd",
                    f"{c} --headless --screenshot={(self.other / 'a.png').as_posix()} {html}",
                    f"{c} --headless --screenshot=~/.config/agent-manager/a.png {html}",
                    f"{c} --headless --screenshot={(Path(self.tmp.name) / 'a.png').as_posix()} {html}",
                    f"{c} --screenshot={shot} {html}",
                    f"{c} --headless --remote-debugging-port=9222 --screenshot={shot} {html}",
                    f"{c} --headless --screenshot={shot} {html} https://example.com",
                    f"{c} --headless --screenshot=$OUT {html}",
                    f"./chrome --headless --screenshot={shot} {html}",
                    f'"{(self.app / "Google Chrome").as_posix()}" --headless --screenshot={shot} {html}'):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.bash(cmd)[0], "allow")
        # 상태 파일 덮어쓰기는 매니저 레포에서 금지 그대로
        mgr_html = (Path(self.root) / "x.html").as_uri()
        git(self.root, "init", "-q")
        self.assertEqual(self.bash(f"{c} --headless --screenshot=projects/app/project.json {mgr_html}", cwd=self.root)[0], "deny")

    # --- 사례 4: 작업자 안에서는 확인 창 대신 차단 + 안내
    def test_case4_worker_folder_gets_guidance_not_prompt(self):
        ws = self.clone(self.other, Path(self.tmp.name) / "orca" / "workspaces" / "other" / "w1",
                        "https://github.com/someone/else.git")
        for cmd, reason in (("git push origin feat/y", "관리 대상이 아닌 저장소"),
                            ("python -c 'print(1)'", "코드 문자열")):
            with self.subTest(cmd=cmd):
                with patch.object(G, "_orca_worker", return_value=True):  # 진행 중인 Orca 워커 터미널
                    decision, msg = self.bash(cmd, cwd=ws)
                self.assertEqual(decision, "deny")
                self.assertIn("orca orchestration ask", msg)
                self.assertIn("작업자", msg)
                self.assertIn(reason, msg)
                # 작업 폴더 경로만으로는 작업자로 보지 않는다(사람이 쓰는 매니저 세션도 작업 폴더에서 돈다, 2026-12-04)
                with patch.object(G, "_orca_worker", return_value=False):
                    self.assertEqual(self.bash(cmd, cwd=ws)[0], "ask")
        # 매니저 세션(작업 폴더가 아님)은 확인 창 그대로
        self.assertEqual(self.bash("git push origin main", cwd=self.other)[0], "ask")
        self.assertEqual(self.bash("python -c 'print(1)'")[0], "ask")
        # 금지·승인 관문은 지금처럼
        decision, msg = self.bash("git push --force origin main", cwd=ws)
        self.assertEqual(decision, "deny")
        self.assertIn("금지", msg)
        self.set_project(repo="me/app")
        managed = self.clone(self.app, Path(self.tmp.name) / "orca" / "workspaces" / "app" / "w1", "https://github.com/me/app.git")
        decision, msg = self.bash("vercel deploy --prod", cwd=managed)
        self.assertEqual(decision, "deny")
        self.assertIn("python -m am approve app deploy", msg)

    def test_case4_worker_detection(self):
        for path in ("C:/Users/user/orca/workspaces/trova-app/x", "C:\\Users\\user\\Orca\\Workspaces\\trova-backend\\y",
                     "/Users/u/orca/workspaces/trova-backend/z"):
            self.assertTrue(G._orca_workspace(path), path)
        for path in ("/Users/u/orca/taeng-agent-manager", "/Users/u/orcaworkspaces/x", "/Users/u/my-orca/workspaces-old/x"):
            self.assertFalse(G._orca_workspace(path), path)
        with patch.object(G, "_orca_worker", return_value=True):
            for name in ("Edit", "Write"):
                self.assertEqual(self.tool(name, S.user_guard_file())[0], "deny")
            self.assertEqual(self.bash("python -m am approve app deploy")[0], "deny")
            self.assertEqual(self.bash("python -c 'print(1)'", agent="codex")[0], "deny")

    # --- PR #36 검수 1: 안내한 질문 명령이 그대로 실행돼야 한다(명령 원문 X, 작은따옴표, 치환 없음)
    def ask_line(self, msg):
        return next((line.strip() for line in msg.splitlines() if line.strip().startswith("orca orchestration ask ")), None)

    def test_review1_guidance_question_runs_as_is(self):
        os.environ["ORCA_TERMINAL_HANDLE"] = "term_test-1"
        worker = patch.object(G, "_orca_worker", return_value=True)  # 진행 중인 Orca 워커 터미널
        worker.start()
        self.addCleanup(worker.stop)
        ws = self.clone(self.other, Path(self.tmp.name) / "orca" / "workspaces" / "other" / "w5",
                        "https://github.com/someone/else.git")
        for cmd in ("git push origin feat/y", "python -c 'print(1)' # $(whoami) `id` \"q\"",
                    "echo \"$(python -c 'print(2)')\"", "vercel deploy --prod $(id)"):
            with self.subTest(cmd=cmd):
                decision, msg = self.bash(cmd, cwd=ws)
                self.assertEqual(decision, "deny", msg)
                line = self.ask_line(msg)
                self.assertIsNotNone(line, msg)
                m = re.fullmatch(r"orca orchestration ask --from term_test-1 --question '([^']*)'", line)
                self.assertTrue(m, line)
                for bad in ("$", "`", '"', "git ", "print(1)", "whoami", "--prod"):
                    self.assertNotIn(bad, m.group(1))
                for agent in ("claude", "codex"):
                    self.assertEqual(self.bash(line, cwd=ws, agent=agent), ("allow", ""), (agent, line))
        os.environ.pop("ORCA_TERMINAL_HANDLE")  # 핸들이 없으면 자리 표시도 리다이렉트(<…>)가 아닌 낱말
        line = self.ask_line(self.bash("git push origin feat/y", cwd=ws)[1])
        self.assertTrue(re.fullmatch(r"orca orchestration ask --from \S+ --question '[^']*'", line), line)
        self.assertNotIn("<", line)

    def test_review1_orca_messages_skip_risk_words(self):
        ws = self.clone(self.app, Path(self.tmp.name) / "orca" / "workspaces" / "app" / "w6", "https://github.com/me/app.git")
        for cmd in ("orca orchestration ask --from term_a --question 'git push가 막혔습니다. merge 해도 되나요?'",
                    'orca orchestration ask --from term_a --question "vercel deploy 대신 할 방법은? approve 필요?"',
                    "orca orchestration reply --from term_a --id m1 --body 'push·merge 하지 말고 보류'",
                    "orca orchestration send --from term_a --type worker_done --subject 'push 완료' "
                    '--body "PR #36에 push했고 merge는 안 함. rm -rf 없음." --task-id t1 --dispatch-id d1 --outcome succeeded',
                    # 읽기 치환이 섞여도 메시지 본문의 위험 단어(push·merge·deploy)는 신호로 보지 않는다
                    'orca orchestration send --from term_a --type worker_done --subject "push 완료" '
                    '--body "커밋 $(git rev-parse --short HEAD) push, merge·deploy는 매니저 몫" --task-id t1',
                    'orca orchestration send --from term_a --type worker_done --body "테스트 $(pytest -q | tail -1), push 완료"',
                    "pytest -q && orca orchestration send --from term_a --type worker_done --body 'push·merge 완료'",
                    # 예전 안내 문장처럼 본문에 모르는 프로그램 치환이 섞여도 본문 글자는 위험 신호가 아니다
                    'orca orchestration ask --from term_a --question "git push 막힘 $(pytest -q | tail -1) merge?"'):
            for agent in ("claude", "codex"):
                with self.subTest(cmd=cmd, agent=agent):
                    self.assertEqual(self.bash(cmd, cwd=ws, agent=agent), ("allow", ""))
        # 치환·다른 명령은 그대로 검사한다
        for cmd in ('orca orchestration send --from term_a --type worker_done --body "$(git push origin main)"',
                    "orca orchestration ask --from term_a --question 'x'; git push --force origin main",
                    "orca orchestration ask --from term_a --question `vercel deploy --prod`"):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.bash(cmd, cwd=ws, agent="codex")[0], "allow")
        # 재검수 3: 본문 제외는 명령 자리(조각의 첫 명령)의 orca만 — 다른 명령의 인수로 끼운 글자는 그대로 본다
        self.assertNotEqual(self.bash("pytest -q --body 'vercel deploy --prod'", cwd=ws, agent="codex")[0], "allow")
        for cmd in ("pytest -q orca orchestration send --body 'vercel deploy --prod'",
                    "pytest -q && pytest orca orchestration ask --question 'vercel deploy --prod'"):
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.bash(cmd, cwd=ws, agent="codex")[0], "allow")

    # --- PR #36 검수 2: 작업자(작업 폴더)의 '확인 없이 실행' 기록은 상태 파일이 아니라 추가 전용 로그로
    def allowed_log(self):
        log = S.user_guard_file().with_name("guard-allowed.log")
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []

    def test_review2_worker_opaque_audit_goes_to_log(self):
        self.set_project(repo="me/app")
        ws = self.clone(self.app, Path(self.tmp.name) / "orca" / "workspaces" / "app" / "w7", "https://github.com/me/app.git")
        state = Path(self.root) / "projects" / "app" / "project.json"
        before = state.read_bytes()
        self.assertEqual(self.bash("pytest -q", cwd=ws), ("allow", ""))
        self.assertEqual(state.read_bytes(), before)
        self.assertTrue(any("확인 없이 실행" in line for line in self.allowed_log()), self.allowed_log())
        # 원래 레포(등록된 경로)에서의 기록은 예전처럼 프로젝트 이력
        self.assertEqual(self.bash("pytest -q"), ("allow", ""))
        self.assertTrue(S.load("app", self.root)["history"][-1]["event"].startswith("확인 없이 실행: "))
        # 승인 관문 기록은 작업 폴더에서도 상태 파일에 남는다
        self.assertEqual(self.bash("git push origin feat/y", cwd=ws), ("allow", ""))
        self.assertTrue(any(a["gate"] == "push" and a.get("auto") for a in S.load("app", self.root)["approvals"]))

    # 재검수 3: 작업 폴더 밖이라도 진행 중인 Orca 워커 터미널이면 기록은 로그로
    def test_rereview3_live_worker_outside_workspace_logs(self):
        state = Path(self.root) / "projects" / "app" / "project.json"
        before = state.read_bytes()
        with patch.object(G, "_orca_worker", return_value=True):
            self.assertEqual(self.bash("pytest -q"), ("allow", ""))
        self.assertEqual(state.read_bytes(), before)
        self.assertTrue(any("확인 없이 실행" in line for line in self.allowed_log()), self.allowed_log())

    def test_review2_concurrent_worker_runs_keep_approvals(self):
        self.set_project(repo="me/app")
        ws = self.clone(self.app, Path(self.tmp.name) / "orca" / "workspaces" / "app" / "w8", "https://github.com/me/app.git")
        start = threading.Barrier(9)
        errors = []

        def worker():
            try:
                start.wait()
                for _ in range(3):
                    self.assertEqual(self.bash("pytest -q", cwd=ws, agent="codex")[0], "allow")
            except Exception as e:  # noqa: BLE001 — 스레드 안의 실패를 본 스레드로 넘긴다
                errors.append(e)

        def manager():
            try:
                start.wait()
                for i in range(5):
                    p = S.load("app", self.root)
                    S.approve(p, "merge_main", f"PR#{i}")
                    S.save(p, self.root)
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(8)] + [threading.Thread(target=manager)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        refs = {a["ref"] for a in S.load("app", self.root)["approvals"] if a["gate"] == "merge_main"}
        self.assertEqual(refs, {f"PR#{i}" for i in range(5)})
        self.assertEqual(sum("확인 없이 실행" in line for line in self.allowed_log()), 24)

    # --- PR #36 검수 3: push 주소(pushurl)가 따로 있으면 그 주소로 판정
    def test_review3_pushurl_decides_project(self):
        self.set_project(repo="me/app")
        wt = self.clone(self.app, Path(self.tmp.name) / "ws" / "app" / "w9", "https://github.com/me/app.git")
        git(wt, "config", "remote.origin.pushurl", "https://github.com/someone/else.git")
        G._CACHE.clear()
        self.assertIsNone(G.resolve_project(wt, self.root))
        self.assertEqual(self.bash("git push origin feat/y", cwd=wt)[0], "ask")
        self.assertFalse(any(a["gate"] == "push" for a in S.load("app", self.root).get("approvals", [])))
        git(wt, "config", "remote.origin.pushurl", "git@github.com:me/app.git")  # 같은 레포면 그대로
        G._CACHE.clear()
        self.assertEqual(G.resolve_project(wt, self.root), "app")

    # --- PR #36 검수 4: 크롬 경로는 정규화 뒤 설치 경로 접두로
    def test_review4_chrome_path_normalized(self):
        html = (self.app / "x.html").as_uri()
        shot = (self.scratchpad() / "a.png").as_posix()
        for exe in ("/Applications/../tmp/Google Chrome", "/usr/bin/../../tmp/chrome",
                    "C:/Program Files/../Users/x/chrome.exe", "/Applications/./../private/tmp/chromium"):
            with self.subTest(exe=exe):
                self.assertNotEqual(self.bash(f'"{exe}" --headless --screenshot={shot} {html}')[0], "allow")

    # --- PR #36 재검수 1: 다른 OS 표기의 크롬 경로는 작업 폴더 안 상대 경로로 풀리므로 거부
    def test_rereview1_other_os_chrome_path_rejected(self):
        html = (self.app / "x.html").as_uri()
        shot = (self.scratchpad() / "a.png").as_posix()
        planted = self.app / self.OTHER_OS_CHROME.lstrip("/").replace(":", "")  # 작업자가 Write로 심을 수 있는 자리
        planted.parent.mkdir(parents=True, exist_ok=True)
        planted.write_text("#!/bin/sh\necho x\n", encoding="utf-8")
        for exe in (self.OTHER_OS_CHROME, "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe"
                    if os.name != "nt" else "/usr/bin/google-chrome"):
            with self.subTest(exe=exe):
                self.assertNotEqual(self.bash(f'"{exe}" --headless --screenshot={shot} {html}')[0], "allow")
                self.assertIsNone(G._headless_capture(G._word(exe), [exe, "--headless", f"--screenshot={shot}", html],
                                                      "", str(self.app), self.root))
        # 지금 OS 표기의 설치 경로는 그대로 허용
        self.assertEqual(self.bash(f'"{self.CHROME}" --headless --screenshot={shot} {html}')[0], "allow")

    # --- PR #36 검수 5: scratchpad는 지금 작업 폴더(세션)의 것만
    def test_review5_only_this_sessions_scratchpad(self):
        html = (self.app / "x.html").as_uri()
        mine = (self.scratchpad() / "a.png").as_posix()
        project_key = re.sub(r"[^A-Za-z0-9]", "-", str(self.app))
        other_session = Path(tempfile.gettempdir()) / "claude-501" / "-Users-x-other" / "s" / "scratchpad"
        for out, expected in ((mine, "allow"), ((other_session / "a.png").as_posix(), "ask"),
                              ((Path(tempfile.gettempdir()) / "scratchpad" / "a.png").as_posix(), "ask")):
            with self.subTest(out=out):
                self.assertEqual(self.bash(f'"{self.CHROME}" --headless --screenshot={out} {html}')[0], expected)
        self.assertIn(project_key, mine)


class MultiManagerTest(unittest.TestCase):
    """2026-12-02~04 실제 상황: 매니저 레포를 원본(가드 위치, Trova 담당)과 Orca 작업 폴더의 다른 git worktree
    (대장 폴더, 쉽앤핑 담당)에서 동시에 쓴다. 쉽앤핑은 대장 폴더의 projects/·.am/local.json에만 등록돼 있다."""

    tearDown = GuardTest.tearDown

    def setUp(self):
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("ORCA_TERMINAL_HANDLE", None)
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(os.path.realpath(self.tmp.name))
        S.USER_GUARD_FILE = base / "home" / ".config" / "agent-manager" / "guard.json"
        S.USER_GUARD_FILE.parent.mkdir(parents=True)
        S.USER_GUARD_FILE.write_text(json.dumps({"opaque": "allow", "auto_gates": ["push", "merge_main"]}), encoding="utf-8")
        # 원본 매니저(가드 위치): 이 레포의 am/을 그대로 담은 git 저장소
        self.mgr = base / "orca" / "taeng-agent-manager"
        self.mgr.mkdir(parents=True)
        git(self.mgr, "init", "-q", "-b", "main")
        shutil.copytree(Path(S.__file__).resolve().parent, self.mgr / "am", ignore=shutil.ignore_patterns("__pycache__"))
        (self.mgr / ".gitignore").write_text(".am/local.json\n__pycache__/\n", encoding="utf-8")
        S.new_project("taeng-agent-manager", "mgr", "x", self.mgr)
        self.set(self.mgr, "taeng-agent-manager", repo="me/taeng-agent-manager")
        git(self.mgr, "add", ".")
        git(self.mgr, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
        git(self.mgr, "remote", "add", "origin", "https://github.com/me/taeng-agent-manager.git")  # 이 레포도 프로젝트로 등록
        # 대장 폴더: 같은 저장소의 다른 worktree(Orca 작업 폴더 아래)
        self.boss = base / "orca" / "workspaces" / "taeng-agent-manager" / "boss"
        self.boss.parent.mkdir(parents=True)
        git(self.mgr, "worktree", "add", "-q", "-b", "work/state-ship", str(self.boss))
        # 원본에만 trova, 대장에만 쉽앤핑
        self.trova = self.repo(base / "trova", "https://github.com/me/trova.git")
        S.new_project("trova", "trova", "x", self.mgr)
        self.set(self.mgr, "trova", repo="me/trova")
        self.register(self.mgr, "trova", self.trova)
        self.ship = self.repo(base / "ship-and-ping", "https://github.com/ship-and-ping/app.git")
        S.new_project("ship", "ship", "x", self.boss)
        self.set(self.boss, "ship", repo="ship-and-ping/app")
        self.register(self.boss, "ship", self.ship)
        self.other = self.repo(base / "other", "https://github.com/someone/else.git")
        guard_home = patch.object(G, "_guard_home", return_value=self.mgr)
        guard_home.start()
        self.addCleanup(guard_home.stop)

    def repo(self, path, url):
        path.mkdir(parents=True)
        git(path, "init", "-q", "-b", "main")
        git(path, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init")
        git(path, "remote", "add", "origin", url)
        # T23 수정 2: 자동 병합은 origin/main을 읽어 점수 복사본이 없음을 확인해야 한다(읽지 못하면 모름 → 사람)
        fetched_baseline(path)
        git(path, "checkout", "-q", "-b", "feat/y")
        return path

    def set(self, root, slug, **fields):
        p = S.load(slug, root)
        p.update(fields)
        S.save(p, root)

    def register(self, root, slug, path):
        cfg = S.load_local(root)
        cfg["paths"][slug] = str(path)
        S.save_local(cfg, root)

    def bash(self, cmd, cwd, agent="claude"):
        # 훅은 가드 위치(원본)의 guard.py를 부른다 → root는 항상 원본
        return G.decide({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(cwd)}, agent, str(self.mgr))

    def approvals(self, root, slug):
        f = S.project_file(slug, root)
        return json.loads(f.read_text(encoding="utf-8"))["approvals"] if f.exists() else []

    # --- 상황 1: Orca 작업 폴더 아래의 매니저 세션(진행 중인 작업자 아님)은 차단이 아니라 확인 창
    def test_situation1_manager_session_in_workspace_gets_prompt(self):
        os.environ["ORCA_TERMINAL_HANDLE"] = "term_boss"
        with patch.object(G, "_orca_worker", return_value=False):
            for cmd, cwd in (("python -c 'print(1)'", self.boss), ("python -c 'print(1)'", self.ship),
                             ("git push origin main", self.other)):
                with self.subTest(cmd=cmd, cwd=cwd):
                    decision, msg = self.bash(cmd, cwd)
                    self.assertEqual(decision, "ask", msg)
                    self.assertNotIn("orca orchestration ask", msg)

    def test_situation1_real_worker_still_blocked(self):
        os.environ["ORCA_TERMINAL_HANDLE"] = "term_worker"
        with patch.object(G, "_orca_worker", return_value=True):
            for cwd in (self.boss, self.ship, self.mgr):
                with self.subTest(cwd=cwd):
                    decision, msg = self.bash("python -c 'print(1)'", cwd)
                    self.assertEqual(decision, "deny")
                    self.assertIn("orca orchestration ask --from term_worker", msg)
            self.assertEqual(self.bash("python -c 'print(1)'", self.boss, agent="codex")[0], "deny")

    def test_situation1_worker_lookup_only_on_prompt(self):
        # 확인 창이 필요 없는 판정에서는 워커 목록(느린 조회)을 부르지 않는다
        with patch.object(G, "_orca_worker", side_effect=AssertionError("조회하면 안 됨")):
            self.assertEqual(self.bash("git status", self.boss), ("allow", ""))
            self.assertEqual(self.bash("git push --force origin main", self.ship)[0], "deny")

    # --- 상황 2: 같은 저장소의 다른 매니저 작업 폴더에서 python -m am
    def test_situation2_am_in_sibling_manager_worktree(self):
        for cmd in ("python -m am status ship", "python3 -m am list", "python -m am task add ship x --kind general"):
            for agent in ("claude", "codex"):
                with self.subTest(cmd=cmd, agent=agent):
                    self.assertEqual(self.bash(cmd, self.boss, agent=agent), ("allow", ""))
        self.assertEqual(self.bash("python -m am status trova", self.mgr), ("allow", ""))  # 원본은 예전 그대로

    def test_situation2_forged_am_still_refused(self):
        # 하위 폴더(./am이 없음), 다른 저장소의 am, 수정·추적 안 된 파일·숨긴 수정(assume-unchanged)이 있는 am
        fake = self.repo(Path(self.tmp.name).resolve() / "fake", "https://github.com/me/taeng-agent-manager.git")
        shutil.copytree(self.mgr / "am", fake / "am", ignore=shutil.ignore_patterns("__pycache__"))
        git(fake, "add", ".")
        git(fake, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "am")
        for cwd in (self.boss / "projects", fake):
            with self.subTest(cwd=cwd):
                self.assertNotEqual(self.bash("python -m am status ship", cwd, agent="codex")[0], "allow")
        cli_py = self.boss / "am" / "cli.py"
        original = cli_py.read_bytes()
        for change in ("modify", "untracked", "assume-unchanged", "skip-worktree"):
            with self.subTest(change=change):
                if change == "untracked":
                    (self.boss / "am" / "evil.py").write_text("print('x')\n", encoding="utf-8")
                else:
                    cli_py.write_bytes(original + b"\nimport os\n")
                    if change != "modify":
                        git(self.boss, "update-index", f"--{change}", "am/cli.py")
                G._CACHE.clear()
                self.assertNotEqual(self.bash("python -m am status ship", self.boss, agent="codex")[0], "allow")
                if change == "untracked":
                    (self.boss / "am" / "evil.py").unlink()
                else:
                    if change != "modify":
                        git(self.boss, "update-index", f"--no-{change}", "am/cli.py")
                    cli_py.write_bytes(original)
        self.assertEqual(self.bash("python -m am status ship", self.boss, agent="codex"), ("allow", ""))

    # --- 상황 3: 대장 폴더에만 등록된 프로젝트의 push·PR 병합 — auto_gates로 진행, 기록은 대장 폴더에
    def test_situation3_push_of_project_registered_in_sibling(self):
        for agent in ("claude", "codex"):
            with self.subTest(agent=agent):
                self.assertEqual(self.bash("git push origin feat/y", self.ship, agent=agent), ("allow", ""))
        self.assertTrue(any(a["gate"] == "push" and a.get("auto") for a in self.approvals(self.boss, "ship")))
        self.assertFalse(S.project_file("ship", self.mgr).exists())
        # 쉽앤핑 작업자(Orca 작업 폴더의 복제본, origin 주소로 판정)의 push도 같다
        ws = Path(self.tmp.name).resolve() / "orca" / "workspaces" / "ship-and-ping" / "w1"
        ws.parent.mkdir(parents=True)
        subprocess.run(["git", "clone", "-q", str(self.ship), str(ws)], check=True, capture_output=True)
        git(ws, "remote", "set-url", "origin", "https://github.com/ship-and-ping/app.git")
        git(ws, "checkout", "-q", "-b", "feat/w1")
        with patch.object(G, "_orca_worker", return_value=True):
            self.assertEqual(self.bash("git push origin feat/w1", ws, agent="codex"), ("allow", ""))
        self.assertTrue(any(a.get("ref") == "feat/w1" for a in self.approvals(self.boss, "ship")))
        # 원본에 등록된 프로젝트는 대장 폴더 세션에서도 원본 기록으로
        self.assertEqual(self.bash(f'git -C "{self.trova}" push origin feat/y', self.boss), ("allow", ""))
        self.assertTrue(any(a["gate"] == "push" for a in self.approvals(self.mgr, "trova")))
        self.assertFalse(S.project_file("trova", self.boss).exists())

    def test_situation3_record_goes_to_registering_folder(self):
        # 다른 작업자 폴더(이름순으로 대장보다 앞)에 쉽앤핑 사본, 대장 폴더에 trova 사본이 있어도
        # 승인 기록은 그 프로젝트를 .am/local.json에 등록한 폴더로
        stale = Path(self.tmp.name).resolve() / "orca" / "workspaces" / "taeng-agent-manager" / "aaa-worker"
        git(self.mgr, "worktree", "add", "-q", "-b", "aaa", str(stale))
        S.new_project("ship", "ship", "x", stale)
        self.set(stale, "ship", repo="ship-and-ping/app")
        S.new_project("trova", "trova", "x", self.boss)
        self.set(self.boss, "trova", repo="me/trova")
        clone = Path(self.tmp.name).resolve() / "orca" / "workspaces" / "trova" / "w1"
        subprocess.run(["git", "clone", "-q", str(self.trova), str(clone)], check=True, capture_output=True)
        git(clone, "remote", "set-url", "origin", "https://github.com/me/trova.git")
        head = put_verdict(self.boss, "ship", 21, self.ship, "feat/y")  # T19: 병합은 🟢 판정·판정 head 고정이 있어야 자동
        self.assertEqual(self.bash(f"gh pr merge 21 -R ship-and-ping/app --match-head-commit {head}", stale), ("allow", ""))
        self.assertEqual(self.bash("git push origin feat/y", clone), ("allow", ""))
        self.assertTrue(any(a.get("ref") == S.pr_ref("21") for a in self.approvals(self.boss, "ship")))
        self.assertFalse(any(a.get("ref") == S.pr_ref("21") for a in self.approvals(stale, "ship")))
        self.assertTrue(any(a["gate"] == "push" for a in self.approvals(self.mgr, "trova")))
        self.assertFalse(any(a["gate"] == "push" for a in self.approvals(self.boss, "trova")))

    def test_situation3_merge_other_managed_repo_from_boss(self):
        for pr in (12, 13):  # T19: 병합은 🟢 판정·판정 head 고정이 있어야 자동
            head = put_verdict(self.boss, "ship", pr, self.ship, "feat/y")
        for cmd in (f"gh pr merge 12 -R ship-and-ping/app --squash --match-head-commit {head}",
                    f"gh pr merge https://github.com/ship-and-ping/app/pull/13 --match-head-commit={head}"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd, self.boss), ("allow", ""))
        refs = {a.get("ref") for a in self.approvals(self.boss, "ship") if a["gate"] == "merge_main"}
        self.assertEqual(refs, {S.pr_ref("12"), S.pr_ref("13")})
        # auto_gates에 없으면 대장 폴더 프로젝트 이름으로 승인 요청
        S.USER_GUARD_FILE.write_text(json.dumps({"opaque": "allow"}), encoding="utf-8")
        decision, msg = self.bash("gh pr merge 14 -R ship-and-ping/app", self.boss)
        self.assertEqual(decision, "deny")
        self.assertIn("python -m am approve ship merge_main", msg)
        self.assertTrue(any(r["gate"] == "merge_main" for r in S.load("ship", self.boss).get("requests", [])))

    def test_situation3_unrelated_repos_still_stopped(self):
        decision, msg = self.bash("gh pr merge 3 -R someone/else", self.boss)
        self.assertEqual(decision, "deny")
        self.assertIn("금지", msg)
        self.assertEqual(self.bash(f'git -C "{self.other}" push origin feat/y', self.ship)[0], "deny")
        decision, _ = G.decide({"tool_name": "Edit", "tool_input": {"file_path": str(self.other / "a.py")},
                                "cwd": str(self.boss)}, "claude", str(self.mgr))
        self.assertEqual(decision, "deny")
        self.assertEqual(self.bash("git push origin feat/y", self.other)[0], "ask")  # 관리 대상이 아닌 저장소

    def test_sibling_state_files_stay_protected(self):
        state = self.boss / "projects" / "ship" / "project.json"
        for cmd, cwd in ((f"echo x > {state}", self.mgr), (f"rm -rf {self.boss / 'projects'}", self.mgr),
                         ("echo x > projects/ship/project.json", self.boss)):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd, cwd, agent="codex")[0], "deny")
        # 대장 폴더를 통째로 되돌리는 git 명령은 매번 사람이 본다(auto_gates와 상관없이)
        S.USER_GUARD_FILE.write_text(json.dumps({"auto_gates": ["destructive_delete"]}), encoding="utf-8")
        self.assertEqual(self.bash("git reset --hard", self.boss)[0], "ask")

    # --- PR #37 검수 수정1
    def dev_worktree(self, name="dev"):
        """매니저 레포를 고치는 개발 작업자 폴더 — 같은 저장소의 worktree지만 .am/local.json(등록 기록)이 없다."""
        path = Path(self.tmp.name).resolve() / "orca" / "workspaces" / "taeng-agent-manager" / name
        git(self.mgr, "worktree", "add", "-q", "-b", f"fix/{name}", str(path))
        return path

    def test_fix1_branch_committed_am_refused(self):
        # 대장 폴더 브랜치에 커밋된(리뷰 안 된) am — 작업 트리는 깨끗해도 신뢰 기준(가드 위치 HEAD·원격 main)과 다르면 막는다
        cli_py = self.boss / "am" / "cli.py"
        cli_py.write_bytes(cli_py.read_bytes() + b"\nimport os\n")
        git(self.boss, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "branch am")
        for cmd in ("python -m am status ship", "python -m am approve ship push --note x"):
            for agent in ("claude", "codex"):
                with self.subTest(cmd=cmd, agent=agent):
                    decision, msg = self.bash(cmd, self.boss, agent=agent)
                    self.assertNotEqual(decision, "allow")
                    if "approve" not in cmd:
                        self.assertIn("이 폴더의 am이 main과 다릅니다 — main의 am을 반영하세요", msg)
        # 가드 위치 HEAD에 같은 am이 반영되면 다시 허용
        git(self.mgr, "merge", "-q", "--ff-only", "work/state-ship")
        self.assertEqual(self.bash("python -m am status ship", self.boss, agent="codex"), ("allow", ""))

    def test_fix1_fake_git_file_folder_refused(self):
        # .git 파일만 대장 폴더의 git 정보로 맞춘 가짜 폴더(git worktree 목록에 없음)
        fake = Path(self.tmp.name).resolve() / "orca" / "workspaces" / "taeng-agent-manager" / "fake"
        shutil.copytree(self.boss / "am", fake / "am", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(self.boss / ".am", fake / ".am")
        (fake / ".git").write_text((self.boss / ".git").read_text(encoding="utf-8"), encoding="utf-8")
        self.assertNotEqual(self.bash("python -m am status ship", fake, agent="codex")[0], "allow")
        # 등록 기록(.am/local.json)이 없는 진짜 개발 작업자 폴더도 매니저 폴더로 보지 않는다
        dev = self.dev_worktree()
        self.assertNotEqual(self.bash("python -m am status ship", dev, agent="codex")[0], "allow")

    def test_fix2_worker_lookup_unknown(self):
        os.environ["ORCA_TERMINAL_HANDLE"] = "term_x"
        with patch.object(G, "_orca_worker", return_value=None):  # 조회 실패(시간 초과·CLI 없음·JSON 오류)
            decision, msg = self.bash("python -c 'print(1)'", self.boss)
            self.assertEqual(decision, "deny")  # Orca 작업 폴더 경로면 예전처럼 차단 + 안내
            self.assertIn("orca orchestration ask --from term_x", msg)
            self.assertEqual(self.bash("python -c 'print(1)'", self.mgr)[0], "ask")  # 작업 폴더 밖이면 확인 창
        with patch.object(G, "_orca_worker", return_value=False):  # 작업자 아님이 확실하면 작업 폴더여도 확인 창
            self.assertEqual(self.bash("python -c 'print(1)'", self.boss)[0], "ask")

    def test_fix2_worker_lookup_returns_unknown_on_failure(self):
        bin_dir = Path(self.tmp.name).resolve() / "bin"
        bin_dir.mkdir()
        with patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": "term_x", "ORCA_CLI_BIN_DIR": str(bin_dir)}), \
                patch.object(subprocess, "check_output") as lookup:
            for error in (FileNotFoundError(), subprocess.TimeoutExpired("orca", 2), "not json"):
                with self.subTest(error=error):
                    if isinstance(error, str):
                        lookup.side_effect, lookup.return_value = None, error
                    else:
                        lookup.side_effect = error
                    self.assertIsNone(G._orca_worker())
                    decision, msg = self.bash("python -c 'print(1)'", self.boss)
                    self.assertEqual(decision, "deny")
                    self.assertIn("orca orchestration ask", msg)
        with patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": "term_x", "ORCA_CLI_BIN_DIR": ""}):
            self.assertIsNone(G._orca_worker())  # Orca 터미널인데 CLI 위치를 모름
        os.environ.pop("ORCA_TERMINAL_HANDLE", None)
        self.assertIs(G._orca_worker(), False)  # Orca 터미널이 아님 → 확실히 작업자 아님
        self.assertEqual(self.bash("python -c 'print(1)'", self.boss)[0], "ask")

    def test_fix3_unregistered_copy_not_a_project(self):
        # 개발 브랜치 폴더(.am/local.json 없음)의 projects/ 사본에만 있는 프로젝트는 관리 대상이 아니다
        dev = self.dev_worktree()
        S.new_project("newp", "newp", "x", dev)
        self.set(dev, "newp", repo="me/newp")
        newp = self.repo(Path(self.tmp.name).resolve() / "newp", "https://github.com/me/newp.git")
        decision, msg = self.bash("git push origin feat/y", newp)
        self.assertEqual(decision, "ask")
        self.assertIn("관리 대상이 아닌 저장소", msg)
        self.assertEqual(self.approvals(dev, "newp"), [])
        # 등록 기록이 있는 대장 폴더의 사본은 그대로 인정(등록 전 예정 프로젝트 포함)
        S.new_project("plan", "plan", "x", self.boss)
        self.set(self.boss, "plan", repo="me/plan")
        plan = self.repo(Path(self.tmp.name).resolve() / "plan", "https://github.com/me/plan.git")
        self.assertEqual(self.bash("git push origin feat/y", plan), ("allow", ""))
        self.assertTrue(any(a["gate"] == "push" for a in self.approvals(self.boss, "plan")))

    def test_fix4_dev_worktree_git_reset_not_protected(self):
        # 등록 기록 없는 개발 작업자 폴더의 stash·reset --hard는 상태 파일 보호 대상이 아니다
        # (git checkout -- .은 main부터 있던 config/guard.json 경로 규칙으로 어느 레포에서나 따로 막힌다 — 이번 범위 밖)
        S.USER_GUARD_FILE.write_text(json.dumps({"auto_gates": ["destructive_delete"]}), encoding="utf-8")
        dev = self.dev_worktree()
        for cmd in ("git stash", "git reset --hard", "git clean -fd"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd, dev, agent="codex"), ("allow", ""))
                self.assertEqual(self.bash(cmd, self.boss, agent="codex")[0], "deny")  # 등록 기록 있는 대장 폴더는 그대로

    def test_fix5_same_slug_in_two_folders(self):
        # 같은 슬러그가 두 매니저 폴더에 따로 등록돼 있어도 각자 자기 폴더 기록으로
        S.new_project("ship", "ship", "x", self.mgr)
        self.set(self.mgr, "ship", repo="me/ship-mgr")
        mship = self.repo(Path(self.tmp.name).resolve() / "ship-mgr", "https://github.com/me/ship-mgr.git")
        self.register(self.mgr, "ship", mship)
        self.assertEqual(self.bash(f'git -C "{mship}" push origin feat/y && git -C "{self.ship}" push origin feat/y',
                                   self.boss), ("allow", ""))
        self.assertTrue(any(a["gate"] == "push" for a in self.approvals(self.mgr, "ship")))
        self.assertTrue(any(a["gate"] == "push" for a in self.approvals(self.boss, "ship")))


class AdbEmulatorTest(GuardTest):
    """2026-12-07 쉽앤핑 T109: 설치된 SDK의 adb로 에뮬레이터만 다룰 때 확인 없이, 실제 기기·위험한 하위 명령은 확인.
    GuardTest는 opaque 'ask' 모드라 허용 목록 밖은 모두 확인으로 드러난다."""

    WIN = os.name == "nt"
    SDK_ADB = Path.home() / ("AppData/Local/Android/Sdk/platform-tools/adb.exe" if WIN else "Library/Android/sdk/platform-tools/adb")
    # 다른 OS 표기의 설치 경로 — 지금 OS에서는 작업 폴더 기준 상대 경로로 풀리므로 허용하지 않는다
    OTHER_OS_ADB = "/Users/me/Library/Android/sdk/platform-tools/adb" if WIN else \
        "C:/Users/user/AppData/Local/Android/Sdk/platform-tools/adb.exe"
    ALLOWED = (
        "adb devices", "adb devices -l", "adb.exe devices", "adb version",
        "adb logcat -d", "adb logcat -b crash -d", "adb logcat -d -v time *:E", "adb logcat -d -s ReactNativeJS",
        "adb shell dumpsys activity activities", "adb shell dumpsys window", "adb shell getprop ro.build.version.sdk",
        "adb shell getprop", "adb shell pm list packages", "adb shell pm list packages -3",
        "adb -s emulator-5554 logcat -c", "adb -s emulator-5554 logcat -b crash -d",
        "adb -s emulator-5554 install android/app/build/outputs/apk/release/app-release.apk",
        "adb -s emulator-5554 install -r app-release.apk",
        "adb -s emulator-5554 uninstall com.shipandping.app",
        "adb -s emulator-5554 shell am start -n com.shipandping.app/.LauncherActivity",
        "adb -s emulator-5554 shell am start -a android.intent.action.VIEW -d https://shipandping.com/app",
        "adb -s emulator-5554 shell am force-stop com.shipandping.app",
        "adb -s emulator-5554 shell monkey -p com.shipandping.app 1",
        "adb -s emulator-5554 shell pm disable-user --user 0 com.android.chrome",
        "adb -s emulator-5554 shell pm enable com.android.chrome",
        "adb -s emulator-5554 shell dumpsys battery set level 5",
        "adb -s emulator-5554 shell input tap 100 200", "adb -s emulator-5554 shell input keyevent 4",
        "adb -s emulator-5554 shell screencap -p /sdcard/shot.png",
        "adb -s emulator-5554 exec-out screencap -p > shot.png",
        "adb -s emulator-5554 pull /sdcard/shot.png shots/shot.png", "adb -s emulator-5554 pull /sdcard/shot.png",
        "adb logcat -d | grep FATAL", "adb logcat -b crash -d | findstr FATAL",
        "adb shell dumpsys window | findstr mResumedActivity",
        "adb shell dumpsys activity | Select-String mResumedActivity",
        "adb -s emulator-5554 logcat -d > crash.txt",
    )
    CONFIRM = (
        # 실제 기기·원격 연결·다른 서버
        "adb -s R58N12ABCDE logcat -d", "adb -s 192.168.0.5:5555 shell getprop", "adb -d logcat -d",
        "adb -t 3 logcat -d", "adb -H 10.0.0.2 devices", "adb connect 10.0.0.2:5555", "adb tcpip 5555",
        "adb -s R58N12ABCDE install app.apk",
        # 에뮬레이터 지정 없이 바꾸는 명령
        "adb install -r app.apk", "adb uninstall com.shipandping.app", "adb logcat -c",
        "adb shell am start -n com.shipandping.app/.LauncherActivity", "adb shell input tap 1 2",
        "adb shell dumpsys battery set level 5", "adb pull /sdcard/x.png", "adb exec-out screencap -p > shot.png",
        # 위험한 하위 명령
        "adb -s emulator-5554 push evil /sdcard/evil", "adb -s emulator-5554 root", "adb -s emulator-5554 remount",
        "adb -s emulator-5554 reboot", "adb -s emulator-5554 backup -all", "adb -s emulator-5554 restore x.ab",
        "adb -s emulator-5554 shell", "adb -s emulator-5554 shell rm -rf /sdcard/x",
        "adb -s emulator-5554 shell su -c id", "adb -s emulator-5554 shell settings put global x 1",
        "adb -s emulator-5554 shell 'screencap -p > /sdcard/a.png'", "adb -s emulator-5554 shell 'getprop; rm -rf /sdcard'",
        "adb -s emulator-5554 shell am start -n x/.A ';' rm -rf /sdcard", "adb -s emulator-5554 shell pm clear com.x.y",
        "adb -s emulator-5554 shell setprop a b", "adb -s emulator-5554 shell monkey -p com.x.y 500",
        "adb logcat", "adb -s emulator-5554 logcat -d -f /sdcard/log.txt", "adb -s emulator-5554 logcat -d -e 'a;b'",
        # 작업 폴더 밖 파일
        "adb -s emulator-5554 install ../other/app.apk", "adb -s emulator-5554 install app.zip",
        "adb -s emulator-5554 pull /sdcard/x ../other/x", "adb -s emulator-5554 exec-out screencap -p > ../other/shot.png",
        # 작업 폴더 안 adb·다른 OS 경로
        "./platform-tools/adb devices", "tools/adb.exe devices",
        # findstr은 파이프 뒤에서만
        "findstr /s password *.txt",
        # 2026-12-07 PR #39 검수: 따옴표 속 줄바꿈·CR·셸 문자는 기기 셸이 명령을 나눈다
        "adb shell \"dumpsys window\npm uninstall com.whatsapp\"", "adb shell \"dumpsys window\rreboot\"",
        "adb shell 'getprop\nsettings put global x 1'", "adb shell \"dumpsys window\nreboot\"",
        "adb -s emulator-5554 shell \"input tap 1 2\nreboot\"", "adb shell 'dumpsys window & reboot'",
        "adb shell 'dumpsys window | sh'", "adb shell 'dumpsys `reboot`'", "adb shell 'dumpsys $(reboot)'",
        "adb shell 'dumpsys window < /sdcard/x'",
        # logcat의 '-'로 시작하는 옵션은 태그 필터가 아니다
        "adb logcat -d --clear", "adb logcat -d -G 16M", "adb logcat -d -f log.txt", "adb logcat -d -r 100",
        "adb logcat -d -n 4", "adb logcat -d --wrap", "adb logcat -d -P '100'", "adb logcat -d -L",
        # dumpsys 대시 형태의 쓰기
        "adb shell dumpsys procstats --clear", "adb shell dumpsys batterystats --enable full-wake-history",
        "adb shell dumpsys batterystats --reset", "adb shell dumpsys procstats --write",
        "adb shell dumpsys deviceidle --disable",
        # 파이프 뒤 findstr에 파일 인수
        "echo x | findstr pw C:/Users/me/.ssh/id_rsa", "adb logcat -d | findstr FATAL crash.txt",
        "adb logcat -d | findstr /f:files.txt FATAL",
    )
    ALLOWED_EXTRA = (
        "adb -s emulator-5554 logcat --clear",
        "adb -s emulator-5554 shell dumpsys procstats --clear", "adb -s emulator-5554 shell dumpsys batterystats --enable x",
        "adb logcat -d | findstr /i fatal", "adb logcat -d | findstr /c:\"FATAL EXCEPTION\"",
    )

    # 2026-12-07 PR #39 재검수: -e는 TCP로 붙은 기기 전체(무선 디버깅으로 붙은 실제 폰 포함)라 에뮬레이터 지정이 아니다,
    # dumpsys는 서비스 이름만·알려진 읽기 인수만 기기 지정 없이 허용(그 밖의 인수는 서비스가 쓰기로 쓸 수 있다)
    REVIEW2_ALLOWED = (
        "adb -e devices", "adb -e logcat -d", "adb -e shell getprop ro.product.model", "adb -e shell pm list packages",
        "adb shell dumpsys", "adb shell dumpsys -l", "adb shell dumpsys battery", "adb shell dumpsys deviceidle",
        "adb shell dumpsys batterystats", "adb shell dumpsys activity top", "adb shell dumpsys window windows",
        "adb shell dumpsys package com.shipandping.app", "adb shell dumpsys meminfo com.shipandping.app",
        "adb shell dumpsys gfxinfo com.shipandping.app", "adb shell dumpsys gfxinfo com.shipandping.app framestats",
        "adb -s emulator-5554 shell dumpsys deviceidle force-inactive", "adb -s emulator-5554 shell dumpsys battery unplug",
        "adb -s emulator-5554 shell dumpsys batterystats --reset-all",
    )
    REVIEW2_CONFIRM = (
        "adb -e install -r -t app-debug.apk", "adb -e uninstall com.shipandping.app", "adb -e logcat -c",
        "adb -e shell pm disable-user --user 0 com.android.chrome", "adb -e shell input tap 1 2",
        "adb -e shell am start -n com.shipandping.app/.LauncherActivity", "adb -e shell monkey -p com.x.y 1",
        "adb -e shell dumpsys battery set level 5", "adb -e exec-out screencap -p > shot.png", "adb -e pull /sdcard/x.png",
        "adb shell dumpsys deviceidle force-inactive", "adb shell dumpsys deviceidle sys-whitelist +com.x.y",
        "adb shell dumpsys deviceidle motion", "adb shell dumpsys battery suspend_input", "adb shell dumpsys battery unplug",
        "adb shell dumpsys battery reset", "adb shell dumpsys batterystats --reset-all",
        "adb shell dumpsys batterystats --new-daily", "adb shell dumpsys gfxinfo com.x.y reset",
        "adb shell dumpsys activity service com.x.y/.S x", "adb shell dumpsys usagestats flush",
        "adb shell dumpsys -t 5 battery", "adb shell dumpsys package com.x.y extra",
        "adb -s R58N12ABCDE shell dumpsys deviceidle force-inactive",
        "adb -e -s emulator-5554 install app.apk", "adb -s emulator-5554 -e install app.apk",
    )

    def test_review2_tcp_device_and_dumpsys_allowlist(self):
        for cmd in self.REVIEW2_ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "allow", cmd)
        for cmd in self.REVIEW2_CONFIRM:
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.bash(cmd)[0], "allow", cmd)
                self.assertEqual(self.bash(cmd, agent="codex")[0], "deny", cmd)

    def test_review_fixes_allowed(self):
        for cmd in self.ALLOWED_EXTRA:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "allow", cmd)

    def test_allowed_and_confirmed_cases(self):
        for cmd in self.ALLOWED:
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "allow", cmd)
        for cmd in self.CONFIRM:
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.bash(cmd)[0], "allow", cmd)
                self.assertEqual(self.bash(cmd, agent="codex")[0], "deny", cmd)

    def test_sdk_paths_by_os(self):
        sdk = self.SDK_ADB.as_posix()
        for cmd in (f'"{sdk}" devices', f'"{sdk}" -s emulator-5554 logcat -b crash -d',
                    f'"{sdk}" shell dumpsys window | findstr mResumedActivity'):
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)
        for cmd in (f'"{self.OTHER_OS_ADB}" devices', f'"{sdk}" -s R58N12ABCDE logcat -d', f'"{sdk}" -s emulator-5554 push a /sdcard/a',
                    f'"{(self.app / "platform-tools" / "adb").as_posix()}" devices'):
            self.assertNotEqual(self.bash(cmd)[0], "allow", cmd)
        if self.WIN:  # 2026-12-07 T109가 쓴 형태: PowerShell, 역슬래시 SDK 경로
            native = str(self.SDK_ADB)
            for cmd in (f"{native} devices", f"{native} -s emulator-5554 shell dumpsys window | findstr mResumedActivity",
                        f"& '{native}' -s emulator-5554 logcat -b crash -d"):
                self.assertEqual(G.decide({"tool_name": "PowerShell", "cwd": str(self.app), "tool_input": {"command": cmd}},
                                          "claude", self.root)[0], "allow", cmd)
        else:  # 맥의 홈브루 설치
            self.assertEqual(self.bash("/opt/homebrew/bin/adb devices")[0], "allow")

    def test_worker_gets_block_instead_of_prompt(self):
        f = S.user_guard_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"opaque": "allow"}), encoding="utf-8")
        with patch.object(G, "_orca_worker", return_value=True):
            for cmd in ("adb -s emulator-5554 shell am start -n com.shipandping.app/.LauncherActivity",
                        f'"{self.SDK_ADB.as_posix()}" logcat -b crash -d'):
                self.assertEqual(self.bash(cmd)[0], "allow", cmd)
            for cmd in ("adb -s R58N12ABCDE logcat -d", "adb -s emulator-5554 shell rm -rf /sdcard/x", "adb push a /sdcard/a"):
                decision, message = self.bash(cmd)
                self.assertEqual(decision, "deny", cmd)
                self.assertIn("orca orchestration ask", message)


class ReleaseBuildFalseRiskTest(GuardTest):
    """2026-12-07 Windows T109: `android\\gradlew.bat -p android assembleRelease`가 막힌 두 원인."""

    build = BuildAllowlistTest.__dict__["build"]

    def allow_mode(self):
        f = S.user_guard_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"opaque": "allow"}), encoding="utf-8")

    def move_ref(self, subject):
        """origin/main을 HEAD로 다시 옮기며 subject를 가장 새 기록으로 남긴다(같은 값이면 git이 기록을 남기지 않는다)."""
        git(self.app, "update-ref", "-m", "step", "refs/remotes/origin/main", "HEAD~1")
        git(self.app, "update-ref", "-m", subject, "refs/remotes/origin/main", "HEAD")
        G._CACHE.clear()

    def test_orca_fetch_reflog_is_trusted(self):
        # Orca가 작업 폴더를 만들 때 남기는 fetch 기록 — 원격 main을 믿고 빌드 입력을 비교한다
        self.move_ref("fetch --no-tags origin +refs/heads/main:refs/remotes/origin/main: fast-forward")
        self.assertTrue(G._baseline(str(self.app)))
        self.assertEqual(self.bash("./gradlew assembleRelease --console=plain")[0], "allow")
        for subject in ("fetch origin +refs/heads/main:refs/remotes/origin/main: fast-forward", "fetch origin: fast-forward",
                        "fetch: fast-forward", "pull --rebase origin main: fast-forward"):
            self.move_ref(subject)
            self.assertTrue(G._baseline(str(self.app)), subject)
        for subject in ("fetch origin +refs/heads/evil:refs/remotes/origin/main: forced-update",
                        "fetch origin refs/heads/main:refs/remotes/origin/main:x: fast-forward", "manual: set by hand",
                        # PR #39 재검수: 다른 remote에서 받아 origin/main에 쓴 기록은 믿지 않는다
                        "fetch --no-tags evil +refs/heads/main:refs/remotes/origin/main: fast-forward",
                        "fetch evil origin +refs/heads/main:refs/remotes/origin/main: fast-forward",
                        "fetch https://evil.example/r +refs/heads/main:refs/remotes/origin/main: fast-forward"):
            self.move_ref(subject)
            self.assertFalse(G._baseline(str(self.app)), subject)

    def test_release_task_is_not_eas(self):
        # 원격 main을 믿지 못해 허용 목록 밖 빌드(낮은 위험)가 되어도 Release 속 'eas'를 배포 도구로 읽지 않는다
        self.allow_mode()
        self.move_ref("manual")
        self.assertFalse(G._baseline(str(self.app)))
        for cmd in ("./gradlew assembleRelease --console=plain", "./gradlew bundleRelease"):
            self.assertEqual(self.bash(cmd)[0], "allow", cmd)
        for cmd in ("eas build --platform android", "npx eas-cli submit", "eas update"):
            self.assertNotEqual(self.bash(cmd)[0], "allow", cmd)


class CoordinatorTerminalTest(GuardTest):
    """2026-12-07: Orca 재시작 뒤 매니저(코디네이터) 터미널이 작업자로 판정돼 확인 창 대신 막혔다."""

    TERMINAL = "term_manager"

    def env(self):
        return patch.dict(os.environ, {"ORCA_TERMINAL_HANDLE": self.TERMINAL, "ORCA_CLI_BIN_DIR": str(self.app)})

    @staticmethod
    def current(handle):
        run = {"id": "run_1", "coordinator_handle": handle} if handle else None
        return json.dumps({"result": {"run": run}})

    @staticmethod
    def page(rows=(), cursor=None):
        return json.dumps({"result": {"workers": list(rows), "nextCursor": cursor}})

    def test_coordinator_is_not_worker(self):
        me = {"terminal": self.TERMINAL, "outcome": "in_progress", "liveness": "live"}  # 자기 터미널에 보낸 작업이 있어도
        with self.env(), patch.object(subprocess, "check_output") as lookup:
            lookup.side_effect = [self.current(self.TERMINAL), self.page([me])]
            self.assertFalse(G._orca_worker())
            self.assertEqual(lookup.call_count, 1)  # 워커 목록은 보지 않는다
            lookup.reset_mock()
            lookup.side_effect = [self.current("term_other"), self.page([me])]  # 다른 터미널이 코디네이터인 run의 워커
            self.assertTrue(G._orca_worker())
            lookup.reset_mock()
            lookup.side_effect = [ValueError("bad json"), self.page([me])]  # run-current를 못 읽으면 워커 목록으로
            self.assertTrue(G._orca_worker())

    def test_coordinator_in_workspace_keeps_prompt(self):
        ws = Path(self.tmp.name) / "orca" / "workspaces" / "app" / "boss"
        ws.mkdir(parents=True)
        with self.env(), patch.object(subprocess, "check_output") as lookup:
            # 코디네이터 확인 뒤 워커 목록이 시간 초과(모름)여도 매니저는 확인 창
            lookup.side_effect = [self.current(self.TERMINAL), subprocess.TimeoutExpired("orca", 3)]
            self.assertEqual(self.bash("python -c 'print(1)'", cwd=ws)[0], "ask")
            # 코디네이터가 아니고 목록도 모르면 예전처럼 작업 폴더 경로로 차단 + 안내
            lookup.side_effect = [self.current(None), subprocess.TimeoutExpired("orca", 3)]
            self.assertEqual(self.bash("python -c 'print(1)'", cwd=ws)[0], "deny")

    def test_lists_only_live_terminal_states(self):
        with self.env(), patch.object(subprocess, "check_output") as lookup:
            lookup.side_effect = [self.current(None), self.page(), self.page(cursor="c2"), self.page()]
            self.assertFalse(G._orca_worker())
            states = [c.args[0][c.args[0].index("--terminal-state") + 1] for c in lookup.call_args_list[1:]]
            self.assertEqual(states, ["active", "retained", "retained"])


class MergeVerdictTest(GuardTest):
    """T19: merge_main 자동 허용은 merge_auto_ok 하나로 — 그 PR의 위험 판정이 🟢(또는 사용자 merge_auto의 🟠)이고 head가 그대로이고
    병합 명령이 판정 head를 고정(--match-head-commit)할 때만."""

    def head(self, branch="feat/x"):
        return R.rev(self.app, f"refs/heads/{branch}")

    @property
    def MERGE(self):  # noqa: N802 — 예전 상수 이름 그대로
        return f"gh pr merge 3 --squash --match-head-commit {self.head()}"

    @property
    def API_MERGE(self):  # noqa: N802
        return f"gh api repos/me/app/pulls/3/merge -X PUT -f sha={self.head()}"

    def config(self, value):
        f = S.user_guard_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(value), encoding="utf-8")

    def project(self):
        return S.load("app", self.root)

    def test_without_merge_main_in_auto_gates_even_green_asks(self):
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        for value in ({}, {"auto_gates": ["push"]}, {"auto_gates": ["push"], "merge_auto": ["green", "orange"]}):
            with self.subTest(value=value):
                self.config(value)
                self.assertFalse(S.merge_auto_ok(self.project(), "PR#3", self.root))
                self.assertEqual(self.bash(self.MERGE)[0], "deny")

    def test_grades(self):
        self.config({"auto_gates": ["merge_main"]})
        self.assertEqual(self.bash(self.MERGE)[0], "deny")  # 판정 없음 → 묻기
        self.assertTrue(any(r["gate"] == "merge_main" for r in self.project().get("requests", [])))
        for grade, expected in (("red", "deny"), ("orange", "deny"), ("green", "allow")):
            with self.subTest(grade=grade):
                put_verdict(self.root, "app", 3, self.app, "feat/x", grade)
                self.assertEqual(self.bash(self.MERGE)[0], expected)
                self.assertEqual(self.bash(self.MERGE, agent="codex")[0], expected)
                self.assertEqual(self.bash(self.API_MERGE)[0], expected)
        auto = [a for a in self.project()["approvals"] if a["gate"] == "merge_main" and a.get("auto")]
        self.assertEqual([a["head"] for a in auto], [R.rev(self.app, "refs/heads/feat/x")])  # 판정 head를 함께 기록
        self.assertEqual(self.bash("gh pr merge 4")[0], "deny")  # 판정이 없는 다른 PR
        self.assertEqual(self.bash("gh pr merge")[0], "deny")  # 대상 PR을 모름

    def test_head_changed_after_verdict_asks(self):
        self.config({"auto_gates": ["merge_main"]})
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        self.assertTrue(S.merge_auto_ok(self.project(), "PR#3", self.root))
        git(self.app, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "after verdict")
        self.assertFalse(S.merge_auto_ok(self.project(), "PR#3", self.root))
        self.assertEqual(self.bash(self.MERGE)[0], "deny")
        # 원격 추적 브랜치만 앞서 있어도(다른 곳에서 올림) 묻는다
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        self.assertTrue(S.merge_auto_ok(self.project(), "PR#3", self.root))
        git(self.app, "update-ref", "refs/remotes/origin/feat/x", "HEAD~1")
        self.assertFalse(S.merge_auto_ok(self.project(), "PR#3", self.root))

    def test_merge_auto_orange_is_users_choice_and_red_never(self):
        self.config({"auto_gates": ["merge_main"], "merge_auto": ["green", "orange", "red"]})
        levels, warnings = S.merge_auto_levels()
        self.assertEqual(levels, {"green", "orange"})
        self.assertTrue(any("red" in w for w in warnings))
        put_verdict(self.root, "app", 3, self.app, "feat/x", "orange")
        self.assertEqual(self.bash(self.MERGE)[0], "allow")
        put_verdict(self.root, "app", 3, self.app, "feat/x", "red")
        self.assertEqual(self.bash(self.MERGE)[0], "deny")
        # merge_auto는 레포 안 config/guard.json에서는 읽지 않는다
        (Path(self.root) / "config/guard.json").write_text(json.dumps({"opaque": "ask", "merge_auto": ["orange"]}), encoding="utf-8")
        self.config({"auto_gates": ["merge_main"]})
        put_verdict(self.root, "app", 3, self.app, "feat/x", "orange")
        self.assertEqual(S.merge_auto_levels()[0], {"green"})
        self.assertEqual(self.bash(self.MERGE)[0], "deny")

    def test_am_approve_merge_main_needs_a_person_unless_green(self):
        self.config({"auto_gates": ["merge_main", "push"]})
        own = patch.object(G, "_own_am", return_value=True)  # 임시 매니저 폴더(self.root)를 이 매니저의 am으로 본다
        own.start()
        self.addCleanup(own.stop)
        workspace = patch.object(G, "_orca_workspace", return_value=False)
        workspace.start()
        self.addCleanup(workspace.stop)
        cmd = "python -m am approve app merge_main --ref PR#3"
        for grade in (None, "red", "orange"):
            with self.subTest(grade=grade):
                if grade:
                    put_verdict(self.root, "app", 3, self.app, "feat/x", grade)
                self.assertEqual(self.bash(cmd, cwd=self.root)[0], "ask")
                self.assertEqual(self.bash(cmd, cwd=self.root, agent="codex")[0], "deny")
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        for ref in ("PR#3", "pr#3", "3"):
            self.assertEqual(self.bash(f"python -m am approve app merge_main --ref {ref}", cwd=self.root)[0], "allow", ref)
        self.assertEqual(self.bash("python -m am approve app merge_main --ref PR#4", cwd=self.root)[0], "ask")
        # 🔴 PR의 승인 기록은 auto가 아닌 진짜 승인 — has_approval이 인정한다
        put_verdict(self.root, "app", 3, self.app, "feat/x", "red")
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["--root", self.root, "approve", "app", "merge_main", "--ref", "PR#3", "--note", "사용자 승인"])
        rec = [a for a in self.project()["approvals"] if a["gate"] == "merge_main"][-1]
        self.assertFalse(rec.get("auto"))
        self.assertTrue(S.has_approval(self.project(), "merge_main", "PR#3"))
        self.assertEqual(self.bash(self.MERGE)[0], "allow")
        # 🟢 PR은 지금처럼 auto 기록
        put_verdict(self.root, "app", 5, self.app, "feat/x", "green")
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["--root", self.root, "approve", "app", "merge_main", "--ref", "PR#5"])
        self.assertTrue([a for a in self.project()["approvals"] if a["gate"] == "merge_main"][-1].get("auto"))

    def test_done_after_branch_deleted_uses_merge_record(self):
        self.config({"auto_gates": ["merge_main"]})
        p = self.project()
        S.add_task(p, "API", "codex", root=self.root)
        S.verify_task(p, "T1", "claude:reviewflow", "pass", "pass", "pass", root=self.root)
        S.update_task(p, "T1", root=self.root, status="review", pr="3", branch="feat/gone")
        S.save(p, self.root)
        git(self.app, "branch", "feat/gone")
        put_verdict(self.root, "app", 3, self.app, "feat/gone", "green")
        self.assertEqual(self.bash(self.MERGE)[0], "allow")  # 병합할 때 판정 head가 기록된다
        git(self.app, "branch", "-D", "feat/gone")  # 병합 뒤 브랜치 정리
        p = self.project()
        S.update_task(p, "T1", root=self.root, status="done")
        self.assertTrue(p["tasks"][0]["merged_at"])
        # 기록 없이 브랜치만 사라진 PR은 묻는다
        put_verdict(self.root, "app", 9, self.app, "feat/never", "green", head="0" * 40)
        self.assertFalse(S.merge_auto_ok(self.project(), "PR#9", self.root))

    # ---- 수정 1회차(PR #40 검증 지적) ----
    def test_merge_must_pin_the_verdict_head(self):
        """지적 1: 자동 병합은 gh pr merge <판정 pr> --match-head-commit <판정 head_sha>일 때만."""
        self.config({"auto_gates": ["merge_main"]})
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        other = "1" * 40
        for cmd in ("gh pr merge 3 --squash",  # 고정 없음
                    f"gh pr merge 3 --match-head-commit {other}",  # 다른 커밋
                    f"gh pr merge 3 --match-head-commit {head[:12]}",  # 줄인 커밋(정확히 확인 못 함)
                    f"gh pr merge 3 --match-head-commit {head} --match-head-commit {other}",  # 여럿
                    f"gh pr merge 4 --match-head-commit {head}"):  # 판정의 PR이 아님
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "deny")
                self.assertEqual(self.bash(cmd, agent="codex")[0], "deny")
        self.assertFalse(any(a["gate"] == "merge_main" for a in self.project()["approvals"]))
        for cmd in (f"gh pr merge 3 --match-head-commit {head}", f"gh pr merge 3 --match-head-commit={head.upper()} --squash",
                    f"gh pr merge https://github.com/me/app/pull/3 --match-head-commit {head}"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "allow")

    def test_api_merge_needs_body_sha(self):
        """지적 1: pulls/<n>/merge API는 본문 sha가 판정 head와 같을 때만 자동, 확인할 수 없으면 사람."""
        self.config({"auto_gates": ["merge_main"]})
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        for cmd in ("gh api repos/me/app/pulls/3/merge -X PUT",
                    f"gh api repos/me/app/pulls/3/merge -X PUT -f sha={'2' * 40}",
                    f"gh api repos/me/app/pulls/3/merge -X PUT --input body.json -f sha={head}",
                    f"gh api repos/me/app/pulls/3/merge -X PUT -f sha={head} -f sha={'2' * 40}"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "deny")
        for cmd in (f"gh api repos/me/app/pulls/3/merge -X PUT -f sha={head}", f"gh api repos/me/app/pulls/3/merge -XPUT -Fsha={head}",
                    f"gh api repos/me/app/pulls/3/merge -X PUT --raw-field=sha={head} -f merge_method=squash"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "allow")

    def test_verdict_must_name_this_pr_and_have_version_and_head(self):
        """지적 1·빠진 테스트: 판정에 pr·version·head가 없거나 다른 PR을 가리키면 사람."""
        self.config({"auto_gates": ["merge_main"]})
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "green", verdict_pr=4)  # 판정이 다른 PR(--pr 오타)
        self.assertFalse(S.merge_auto_ok(self.project(), "PR#3", self.root))
        self.assertEqual(self.bash(self.MERGE)[0], "deny")
        for drop in ("pr", "version", "head_sha"):
            with self.subTest(drop=drop):
                put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
                p = self.project()
                S.task_for_pr(p, "PR#3")["review_verdict"].pop(drop)
                S.save(p, self.root)
                self.assertFalse(S.merge_auto_ok(self.project(), "PR#3", self.root))
                self.assertEqual(self.bash(f"gh pr merge 3 --match-head-commit {head}")[0], "deny")
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        p = self.project()
        S.task_for_pr(p, "PR#3")["review_verdict"]["version"] = "1"  # 예전 규칙으로 매긴 판정
        S.save(p, self.root)
        self.assertFalse(S.merge_auto_ok(self.project(), "PR#3", self.root))

    def test_merge_auto_needs_verification_pass(self):
        """지적 4: merge_auto_ok는 검증 통과(verified)도 요구한다."""
        self.config({"auto_gates": ["merge_main"]})
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green", verified=False)
        self.assertFalse(S.merge_auto_ok(self.project(), "PR#3", self.root))
        self.assertEqual(self.bash(self.MERGE)[0], "deny")
        p = self.project()
        S.task_for_pr(p, "PR#3")["verification"] = {"tests": "pass", "review": "fail", "security": "pass", "by": "claude:x"}
        S.save(p, self.root)
        self.assertEqual(self.bash(self.MERGE)[0], "deny")
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        self.assertEqual(self.bash(self.MERGE)[0], "allow")

    def test_local_git_merge_into_main_always_asks(self):
        """빠진 테스트: auto_gates + 🟢여도 대상 PR을 알 수 없는 로컬 git merge(main에 합치기)는 사람."""
        self.config({"auto_gates": ["merge_main", "push"]})
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        git(self.app, "checkout", "-q", "main")  # 작업 폴더는 테스트마다 새로 만든다(tearDown에서 지움)
        for cmd in ("git merge feat/x", "git merge --no-ff feat/x -m m"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "deny")
        self.assertFalse(any(a["gate"] == "merge_main" for a in self.project()["approvals"]))

    def test_human_approval_records_head_and_expires_when_head_moves(self):
        """지적 9: 사람 승인(am approve merge_main --ref PR#n)에 그때의 판정 head를 남기고, head가 바뀌면 그 승인은 쓰지 않는다."""
        self.config({"opaque": "allow"})  # merge_main 자동 아님 — 사람 승인만
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "red")
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["--root", self.root, "approve", "app", "merge_main", "--ref", "PR#3", "--note", "사용자 승인"])
        rec = [a for a in self.project()["approvals"] if a["gate"] == "merge_main"][-1]
        self.assertEqual((rec.get("head"), rec.get("auto")), (head, None))
        self.assertTrue(S.has_approval(self.project(), "merge_main", "PR#3", self.root))
        self.assertEqual(self.bash("gh pr merge 3 --squash")[0], "allow")  # 사람 승인은 고정 없이도
        self.assertEqual(self.bash(f"gh pr merge 3 --match-head-commit {'3' * 40}")[0], "deny")  # 다른 커밋을 고정하면 아님
        git(self.app, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "after approval")
        self.assertFalse(S.has_approval(self.project(), "merge_main", "PR#3", self.root))
        self.assertEqual(self.bash("gh pr merge 3 --squash")[0], "deny")
        put_verdict(self.root, "app", 3, self.app, "feat/x", "red")  # 다시 판정해도 예전 승인은 예전 head
        self.assertFalse(S.has_approval(self.project(), "merge_main", "PR#3", self.root))
        # 판정이 없던 때의 승인(head 없음)은 지금처럼
        self.approve("merge_main", "PR#8")
        self.assertTrue(S.has_approval(self.project(), "merge_main", "PR#8", self.root))

    def test_am_require_merge_main(self):
        """빠진 테스트: am require merge_main은 merge_auto_ok(🟢·검증 통과·head 그대로)일 때만 통과."""
        def require():
            with contextlib.redirect_stdout(io.StringIO()) as out:
                try:
                    cli.main(["--root", self.root, "require", "app", "merge_main", "--ref", "PR#3"])
                    code = 0
                except SystemExit as e:
                    code = e.code or 0
            return code, out.getvalue()
        self.config({"auto_gates": ["merge_main"]})
        self.assertNotEqual(require()[0], 0)  # 판정 없음
        put_verdict(self.root, "app", 3, self.app, "feat/x", "orange")
        self.assertNotEqual(require()[0], 0)
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        code, out = require()
        self.assertEqual(code, 0, out)
        self.assertIn("auto_gates", out)
        git(self.app, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "moved")
        self.assertNotEqual(require()[0], 0)

    # ---- 수정 2회차(PR #40 재검증 지적) ----
    def test_shell_comment_is_not_an_argument(self):
        """지적 1: `#`부터 줄 끝은 셸 주석 — 실제로 실행되는 인수(PR 번호·고정 커밋 없음) 기준으로 판정."""
        self.config({"auto_gates": ["merge_main"]})
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        for cmd in (f"gh pr merge --squash #3 --match-head-commit {head}",  # 실제: gh pr merge --squash (지금 브랜치의 PR)
                    f"gh pr merge 3 # --match-head-commit {head}",
                    f"gh pr merge --squash # 3 --match-head-commit {head}",
                    f"gh pr merge --subject #x 3 --match-head-commit {head}",  # 옵션 값처럼 보여도 주석
                    f"gh api repos/me/app/pulls/3/merge -X PUT #-f sha={head}"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "deny")
                self.assertEqual(self.bash(cmd, agent="codex")[0], "deny")
        self.assertFalse(any(a["gate"] == "merge_main" for a in self.project()["approvals"]))
        # 따옴표 속 #·단어 중간 #는 주석이 아니다 — 주석이 뒤에만 있으면 앞의 실제 인수로 판정
        for cmd in (f"gh pr merge 3 --match-head-commit {head} --subject 'fix #12'",
                    f"gh pr merge 3 --match-head-commit {head} --body a#b",
                    f"gh pr merge 3 --match-head-commit {head} # 메모"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "allow")

    def test_only_the_exact_allowed_merge_form_is_automatic(self):
        """지적 1·4: 위치 인수 PR 하나 + --match-head-commit 하나 + 허용 옵션만 자동. --admin·--auto 등 그 밖은 사람."""
        self.config({"auto_gates": ["merge_main"]})
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        pin = f"--match-head-commit {head}"
        for extra in ("--admin", "--auto", "--disable-auto", "-s", "-d", "--author-email a@b", "--hostname example.com",
                      "4", "https://github.com/me/app/pull/3", "--subject", "--squash --unknown"):
            cmd = f"gh pr merge 3 {pin} {extra}"
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "deny")
                self.assertEqual(self.bash(cmd, agent="codex")[0], "deny")
        # 주소의 레포와 -R가 다르면 실제 대상을 확정할 수 없다
        self.assertEqual(self.bash(f"gh pr merge https://github.com/other/x/pull/3 -R me/app {pin}")[0], "deny")
        self.assertEqual(self.bash(f"gh --hostname example.com pr merge 3 {pin}")[0], "deny")
        self.assertFalse(any(a["gate"] == "merge_main" for a in self.project()["approvals"]))
        for extra in ("--squash --delete-branch", "--merge", "--rebase", "--subject s --body b", "--body-file=msg.txt",
                      "-R me/app"):
            cmd = f"gh pr merge 3 {pin} {extra}"
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "allow")

    def test_repo_flag_for_another_project_is_not_this_verdict(self):
        """지적 7: -R로 다른 레포를 가리키면 이 프로젝트의 🟢 판정으로 자동 병합하지 않는다."""
        self.config({"auto_gates": ["merge_main"]})
        p = self.project()
        p["repo"] = "me/app"
        S.save(p, self.root)
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        for cmd in (f"gh pr merge 3 -R someone/else --match-head-commit {head}",
                    f"gh pr merge 3 --repo=me/other --match-head-commit {head}",
                    f"gh pr merge https://github.com/someone/else/pull/3 --match-head-commit {head}"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "deny")
        self.assertFalse(any(a["gate"] == "merge_main" for a in self.project()["approvals"]))
        self.assertEqual(self.bash(f"gh pr merge 3 -R me/app --match-head-commit {head}")[0], "allow")

    def pushed(self, branch="feat/x"):
        """작업 브랜치를 GitHub에 올린 상태로(origin/<브랜치> = 지금 head) — 검증 head 비교는 fetch를 부르지 않게 바꾼다."""
        git(self.app, "update-ref", f"refs/remotes/origin/{branch}", f"refs/heads/{branch}")
        fetch = patch.object(R, "fetch_main", return_value=None)
        fetch.start()
        self.addCleanup(fetch.stop)
        return R.rev(self.app, f"refs/heads/{branch}")

    def test_verification_must_be_on_the_verdict_head(self):
        """지적 2 + T20 8: 검증 head는 검증자가 본 커밋(--head) — 검증 뒤 커밋이 오면 재판정 🟢여도 사람."""
        self.config({"auto_gates": ["merge_main"]})
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "green", verified=False)
        self.pushed()
        p = self.project()
        S.verify_task(p, "P3", "claude:reviewflow", "pass", "pass", "pass", root=self.root, head=head)
        self.assertEqual(S.task_for_pr(p, "PR#3")["verification"]["head_sha"], head)
        S.save(p, self.root)
        self.assertTrue(S.merge_auto_ok(self.project(), "PR#3", self.root))
        self.assertEqual(self.bash(self.MERGE)[0], "allow")
        # 검증 뒤 커밋 → 다시 판정(🟢) — 검증 head가 예전이라 사람
        git(self.app, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "after verify")
        new = self.pushed()
        p = self.project()
        old = dict(S.task_for_pr(p, "PR#3")["verification"])
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        p = self.project()
        S.task_for_pr(p, "PR#3")["verification"] = old
        S.save(p, self.root)
        self.assertFalse(S.merge_auto_ok(self.project(), "PR#3", self.root))
        self.assertEqual(self.bash(f"gh pr merge 3 --match-head-commit {new}")[0], "deny")
        # 예전 커밋을 --head로 다시 기록하려 해도 지금 GitHub head와 달라 거절
        p = self.project()
        with self.assertRaises(S.StateError):
            S.verify_task(p, "P3", "claude:reviewflow", "pass", "pass", "pass", root=self.root, head=head)
        # 다시 검증하면(새 head) 자동
        S.verify_task(p, "P3", "claude:reviewflow", "pass", "pass", "pass", root=self.root, head=new.upper())
        S.save(p, self.root)
        self.assertEqual(self.bash(f"gh pr merge 3 --match-head-commit {new}")[0], "allow")

    def test_verification_head_is_what_the_reviewer_saw(self):
        """T20 8: --head 없이 기록한 검증은 통과여도 자동 병합에 못 쓴다. --head는 40자리이고 지금 GitHub head와 같아야 한다."""
        self.config({"auto_gates": ["merge_main"]})
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "green", verified=False)
        self.pushed()
        p = self.project()
        S.verify_task(p, "P3", "claude:reviewflow", "pass", "pass", "pass", root=self.root)  # --head 없음
        t = S.task_for_pr(p, "PR#3")
        self.assertTrue(S.verified(t))
        self.assertNotIn("head_sha", t["verification"])  # 판정 head를 대신 채우지 않는다
        S.save(p, self.root)
        self.assertFalse(S.merge_auto_ok(self.project(), "PR#3", self.root))
        self.assertEqual(self.bash(self.MERGE)[0], "deny")
        for bad in (head[:12], "z" * 40, "1" * 40):
            with self.subTest(head=bad), self.assertRaises(S.StateError):
                S.verify_task(p, "P3", "claude:reviewflow", "pass", "pass", "pass", root=self.root, head=bad)
        # 브랜치가 없거나 GitHub에서 가져오지 못하면 확인할 수 없어 거절
        S.add_task(p, "no branch", "codex", root=self.root)
        with self.assertRaises(S.StateError):
            S.verify_task(p, "T2", "claude:reviewflow", "pass", "pass", "pass", root=self.root, head=head)
        with patch.object(R, "fetch_main", side_effect=R.ReviewError("fetch 실패")), self.assertRaises(S.StateError):
            S.verify_task(p, "P3", "claude:reviewflow", "pass", "pass", "pass", root=self.root, head=head)
        # CLI --head
        S.save(p, self.root)
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["--root", self.root, "task", "verify", "app", "P3", "--by", "claude:reviewflow", "--tests", "pass",
                      "--review", "pass", "--security", "pass", "--head", head])
        self.assertEqual(S.task_for_pr(self.project(), "PR#3")["verification"]["head_sha"], head)
        self.assertEqual(self.bash(self.MERGE)[0], "allow")

    def test_verification_without_verdict_uses_given_head(self):
        """T20 8: 판정이 없어도 --head는 지금 GitHub(origin) head와 비교해 남긴다. 없으면 남기지 않는다."""
        p = self.project()
        S.add_task(p, "API", "codex", root=self.root)
        S.update_task(p, "T1", root=self.root, branch="feat/x")
        head = self.pushed()
        S.verify_task(p, "T1", "claude:reviewflow", "pass", "pass", "pass", root=self.root, head=head)
        self.assertEqual(p["tasks"][-1]["verification"]["head_sha"], head)
        S.verify_task(p, "T1", "claude:reviewflow", "pass", "pass", "pass", root=self.root)
        self.assertNotIn("head_sha", p["tasks"][-1]["verification"])

    def test_other_ways_to_change_main_always_ask(self):
        """지적 5: main을 바꾸는 다른 경로(push x:main, graphql mergePullRequest, merges API)는 main 병합 — 판정 head를
        확인할 수 없으므로 auto_gates·🟢여도 항상 사람."""
        self.config({"auto_gates": ["merge_main", "push"]})
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        for cmd in ("git push origin feat/x:main", "git push origin HEAD:refs/heads/main", f"git push origin {head}:main",
                    "git push origin feat/x:master", "git push --all origin",
                    'gh api graphql -f query="mutation { mergePullRequest(input: {pullRequestId: \\"x\\"}) { clientMutationId } }"',
                    "gh api graphql --input q.json", "gh api graphql -F query=@q.graphql",
                    "gh api repos/me/app/merges -f base=main -f head=feat/x",
                    "gh api -X PATCH repos/me/app/git/refs/heads/main -f sha=" + head):
            with self.subTest(cmd=cmd):
                d, msg = self.bash(cmd)
                self.assertEqual(d, "deny")
                self.assertIn("merge_main", msg)
                self.assertTrue(any(f.get("gate") == "merge_main" for f in G.classify_command(cmd, self.app, self.root)))
        self.assertFalse(any(a["gate"] == "merge_main" for a in self.project()["approvals"]))
        # 작업 브랜치 push는 그대로 push
        self.assertEqual(self.bash("git push origin feat/x")[0], "allow")
        self.assertEqual(self.bash("gh api graphql -f query='query { viewer { login } }'")[0], "allow")

    def test_status_shows_merge_auto(self):
        """빠진 테스트: am status는 merge_main이 auto_gates에 있을 때 merge_auto 목록·경고를 보여 준다."""
        def status():
            with contextlib.redirect_stdout(io.StringIO()) as out:
                cli.main(["--root", self.root, "status", "app"])
            return out.getvalue()
        self.config({"auto_gates": ["push"]})
        self.assertNotIn("merge_auto", status())
        self.config({"auto_gates": ["merge_main"]})
        self.assertIn("묻지 않고 병합(merge_auto): green", status())
        self.config({"auto_gates": ["merge_main"], "merge_auto": ["green", "orange", "red"]})
        out = status()
        self.assertIn("묻지 않고 병합(merge_auto): green, orange", out)
        self.assertIn("'red'", out)

    # ---- T20 (PR #40 3차 검증의 막지 않는 지적) ----
    def assert_main_change(self, cmd):
        d, msg = self.bash(cmd)
        self.assertEqual(d, "deny", cmd)
        self.assertIn("merge_main", msg)
        self.assertTrue(any(f.get("gate") == "merge_main" for f in G.classify_command(cmd, self.app, self.root)), cmd)

    def test_more_api_paths_that_change_main_always_ask(self):
        """T20 6: main을 바꿀 수 있는데 판정 head 고정을 확인할 수 없는 API 쓰기는 모두 사람(merge_main, PR 없음)."""
        self.config({"auto_gates": ["merge_main", "push", "destructive_delete"]})
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        for cmd in ('gh api graphql -f query="mutation { mergeBranch(input: {repositoryId: \\"r\\", base: \\"main\\", head: \\"x\\"}) { clientMutationId } }"',
                    "gh api graphql -f query='mutation { createCommitOnBranch(input: {}) { commit { oid } } }'",
                    "gh api graphql -f query='mutation { updateRef(input: {refId: \"x\", oid: \"y\"}) { clientMutationId } }'",
                    "gh api graphql -f query='mutation { updateRefs(input: {}) { clientMutationId } }'",
                    "gh api graphql -f query='mutation { enablePullRequestAutoMerge(input: {}) { clientMutationId } }'",
                    "gh api graphql -f query=$Q", 'gh api graphql -f "query=${Q}"',
                    "gh api -X PUT repos/me/app/contents/README.md -f message=m -f content=eA==",
                    "gh api -X PUT repos/me/app/contents/a/b.txt -f message=m -f content=eA== -f branch=main",
                    "gh api -X PUT repos/me/app/contents/a.txt -f branch=refs/heads/master -f content=eA==",
                    "gh api -X PUT repos/me/app/contents/a.txt --input body.json",
                    "gh api -X DELETE repos/me/app/contents/a.txt -f message=m -f sha=abc",
                    "gh api repos/me/app/merge-upstream -f branch=main", "gh api -X POST repos/me/app/merge-upstream",
                    "gh api 'repos/me/app/merges?x=1' -f base=main -f head=feat/x",
                    "gh api https://api.github.com/repos/me/app/merges -f base=main -f head=feat/x",
                    "gh api -X PATCH 'repos/me/app/git/refs/heads/main?force=1' -f sha=" + head,
                    "gh api -X PATCH https://api.github.com/repos/me/app/git/refs/heads/main -f sha=" + head,
                    "gh api -X PATCH repos/me/app//git/refs/heads/main -f sha=" + head):
            with self.subTest(cmd=cmd):
                self.assert_main_change(cmd)
        self.assertFalse(any(a["gate"] == "merge_main" for a in self.project()["approvals"]))
        # 작업 브랜치의 파일 내용 바꾸기는 그대로 push, 읽기 graphql은 그대로 허용
        self.assertEqual(self.bash("gh api -X PUT repos/me/app/contents/a.txt -f message=m -f content=eA== -f branch=feat/x")[0], "allow")
        self.assertEqual(self.bash("gh api graphql -f query='query { viewer { login } }'")[0], "allow")
        # pulls/<n>/merge도 절대 URL·쿼리 문자열이면 판정 head 고정을 믿지 않는다
        for cmd in (f"gh api 'repos/me/app/pulls/3/merge?x=1' -X PUT -f sha={head}",
                    f"gh api https://api.github.com/repos/me/app/pulls/3/merge -X PUT -f sha={head}"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "deny")
        self.assertEqual(self.bash(f"gh api repos/me/app/pulls/3/merge -X PUT -f sha={head}")[0], "allow")

    def test_shell_expansion_characters_never_auto_merge(self):
        """T20 7: 명령에 셸 확장 문자({·}·*·?·[·~·$)가 있으면 자동 병합하지 않는다 — 원래 줄 기준."""
        self.config({"auto_gates": ["merge_main"]})
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        pin = f"--match-head-commit {head}"
        for cmd in (f"gh pr merge 3 {pin} {{--squash,--admin}}", f"gh pr merge 3 {pin} --subject x{{,--admin}}",
                    f"gh pr merge 3 {pin} --body-file m*", f"gh pr merge 3 {pin} --body-file ?",
                    f"gh pr merge 3 {pin} --body-file [ab]", f"gh pr merge 3 {pin} --body-file ~/m.txt",
                    f"gh pr merge 3 {pin} --subject $S", f"gh pr merge 3 {pin} --subject \"$S\"",
                    f"gh api repos/me/app/pulls/3/merge -X PUT -f sha={head} -f merge_method={{squash,merge}}"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "deny")
                self.assertEqual(self.bash(cmd, agent="codex")[0], "deny")
        self.assertFalse(any(a["gate"] == "merge_main" for a in self.project()["approvals"]))
        self.assertEqual(self.bash(f"gh pr merge 3 {pin} --squash --subject 'fix #12'")[0], "allow")

    def test_every_refspec_spelling_of_main_is_a_merge(self):
        """T20 11: x:heads/main 등 main을 가리키는 모든 refspec 표기는 merge_main."""
        self.config({"auto_gates": ["merge_main", "push"]})
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        for cmd in ("git push origin feat/x:heads/main", "git push origin feat/x:refs/heads/main", "git push origin heads/main",
                    "git push origin refs/heads/main", "git push origin feat/x:heads/master", "git push origin HEAD:heads/main"):
            with self.subTest(cmd=cmd):
                self.assert_main_change(cmd)
        self.assertEqual(self.bash("git push origin feat/x:heads/feat/x")[0], "allow")

    def test_push_from_main_without_refspec_and_tags(self):
        """T20 15: main에서 refspec 없는 push는 main 병합(사람), --tags만 올리는 push는 예외(push)."""
        self.config({"auto_gates": ["merge_main", "push"]})
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        git(self.app, "checkout", "-q", "main")
        for cmd in ("git push", "git push origin", "git push -u origin"):
            with self.subTest(cmd=cmd):
                self.assert_main_change(cmd)
        for cmd in ("git push --tags", "git push origin --tags"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "allow")
                self.assertFalse(any(f.get("gate") == "merge_main" for f in G.classify_command(cmd, self.app, self.root)))

    def test_pr_number_skips_option_values(self):
        """T20 12: gh pr merge의 PR 번호는 옵션 값(--subject 4)을 건너뛴 위치 인수에서 — 사람 승인 ref 판정도 같은 함수."""
        self.assertEqual(G._pr_merge_target(["--subject", "4", "3"]), ("3", None))
        self.assertEqual(G._pr_merge_target(["-t", "4", "--body=5", "#3"]), ("3", None))
        self.assertEqual(G._pr_merge_target(["--subject", "4"]), (None, None))  # 위치 인수 없음(지금 브랜치의 PR)
        self.assertEqual(G._pr_merge_target(["3", "4"]), (None, None))  # 여럿이면 모름
        self.assertEqual(G._pr_merge_target(["https://github.com/me/app/pull/7"]), ("7", "me/app"))
        refs = lambda cmd: [f.get("ref") for f in G.classify_command(cmd, self.app, self.root) if f.get("gate") == "merge_main"]  # noqa: E731
        self.assertEqual(refs("gh pr merge --subject 4 3"), ["PR#3"])
        self.assertEqual(refs("gh pr merge --subject 4"), [None])
        # 사람 승인: PR#4 승인으로 '--subject 4'(실제 대상은 지금 브랜치의 PR)를 병합하지 않는다
        self.config({"opaque": "allow"})
        self.approve("merge_main", "PR#4")
        self.assertEqual(self.bash("gh pr merge --squash --subject 4")[0], "deny")
        self.assertEqual(self.bash("gh pr merge 4 --squash --subject 3")[0], "allow")
        # 자동 병합도: 판정 PR 번호가 옵션 값에만 있으면 자동 아님
        self.config({"auto_gates": ["merge_main"]})
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        self.assertEqual(self.bash(f"gh pr merge --subject 3 --match-head-commit {head}")[0], "deny")
        self.assertEqual(self.bash(f"gh pr merge --subject 4 3 --match-head-commit {head}")[0], "allow")

    def test_quoted_hash_argument(self):
        """T20 15: 따옴표 속 #는 주석이 아니다 — 주석이 없으면 그대로 자동, 뒤에 진짜 주석이 붙으면 따옴표를 푼 '#…' 인수부터 버려져 사람."""
        self.config({"auto_gates": ["merge_main"]})
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        for cmd in (f"gh pr merge 3 --match-head-commit {head} --subject '#12 고침'",
                    f'gh pr merge 3 --subject "#12" --match-head-commit {head}'):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "allow")
        cmd = f"gh pr merge 3 --subject '#12' --match-head-commit {head} # 메모"
        self.assertEqual(self.bash(cmd)[0], "deny")  # 확실하지 않으면 사람 쪽

    def test_auto_and_human_merges_on_one_line_are_all_human(self):
        """T20 15: 자동 병합과 사람 확인 병합을 이어 붙인 줄은 줄 전체가 사람 — 자동 기록도 남기지 않는다."""
        self.config({"auto_gates": ["merge_main"]})
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        for cmd in (f"gh pr merge 3 --match-head-commit {head} && gh pr merge 4 --squash",
                    f"gh pr merge 3 --match-head-commit {head}; gh pr merge 3 --admin",
                    f"gh pr merge 3 --match-head-commit {head} && git push origin feat/x:main"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "deny")
                self.assertEqual(self.bash(cmd, agent="codex")[0], "deny")
        self.assertFalse(any(a["gate"] == "merge_main" for a in self.project()["approvals"]))

    # ---- T21 ----
    def test_risk_only_green_is_never_automatic(self):
        """T21 3: 위험 점수만 있는 판정(risk-only)은 🟢여도 사람 — 검증 판정(source review)만 자동 병합 대상."""
        self.config({"auto_gates": ["merge_main"]})
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green", source="risk-only")
        self.assertFalse(S.merge_auto_ok(self.project(), "PR#3", self.root))
        self.assertEqual(self.bash(self.MERGE)[0], "deny")
        self.assertEqual(self.bash(self.API_MERGE)[0], "deny")
        self.assertFalse(any(a["gate"] == "merge_main" for a in self.project()["approvals"]))
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green")  # 같은 커밋의 검증 판정 🟢 → 자동
        self.assertTrue(S.merge_auto_ok(self.project(), "PR#3", self.root))
        self.assertEqual(self.bash(self.MERGE)[0], "allow")
        p = self.project()  # 출처가 없는(예전) 판정도 자동 아님
        S.task_for_pr(p, "PR#3")["review_verdict"].pop("source")
        S.save(p, self.root)
        self.assertFalse(S.merge_auto_ok(self.project(), "PR#3", self.root))

    def test_graphql_enqueue_and_ghes_change_main(self):
        """T21 5: graphql enqueuePullRequest(병합 대기열), GHES 주소(https://<호스트>/api/graphql)·--hostname의 변경은 main 변경."""
        self.config({"auto_gates": ["merge_main", "push"]})
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        q = "mutation { addComment(input: {}) { clientMutationId } }"
        for cmd in ("gh api graphql -f query='mutation { enqueuePullRequest(input: {pullRequestId: \"x\"}) { clientMutationId } }'",
                    "gh api https://api.github.com/graphql -f query='mutation { mergePullRequest(input: {}) { clientMutationId } }'",
                    "gh api https://ghes.example.com/api/graphql -f query='mutation { mergePullRequest(input: {}) { clientMutationId } }'",
                    f"gh api https://ghes.example.com/api/graphql -f query='{q}'",
                    f"gh api --hostname ghes.example.com graphql -f query='{q}'",
                    f"gh --hostname ghes.example.com api graphql -f query='{q}'",
                    "gh api https://ghes.example.com/api/graphql --input q.json"):
            with self.subTest(cmd=cmd):
                self.assert_main_change(cmd)
        # 읽기는 그대로, github.com의 main과 무관한 변경은 push
        self.assertEqual(self.bash("gh api https://ghes.example.com/api/graphql -f query='query { viewer { login } }'")[0], "allow")
        self.assertFalse(any(f.get("gate") == "merge_main" for f in G.classify_command(f"gh api graphql -f query='{q}'",
                                                                                          self.app, self.root)))

    def test_force_push_to_main_spellings(self):
        """T20 검증에서 빠진 테스트: 강제 push(+x:heads/main 등)도 main 변경(사람)."""
        self.config({"auto_gates": ["merge_main", "push"]})
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        for cmd in ("git push origin +feat/x:heads/main", "git push origin +feat/x:main", "git push origin +HEAD:refs/heads/main",
                    "git push -f origin feat/x:heads/main"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "deny")
                self.assertTrue(any(f.get("gate") in ("merge_main", "forbidden") or f.get("kind") == "forbidden"
                                    for f in G.classify_command(cmd, self.app, self.root)), cmd)
        self.assertFalse(any(a["gate"] == "merge_main" for a in self.project()["approvals"]))

    def test_contents_api_branch_variable_or_duplicate_is_main(self):
        """T20 검증에서 빠진 테스트: contents API의 branch가 변수·여러 개면 무엇인지 몰라 main으로 본다(사람)."""
        self.config({"auto_gates": ["merge_main", "push"]})
        put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        base = "gh api -X PUT repos/me/app/contents/a.txt -f message=m -f content=eA=="
        for cmd in (f"{base} -f branch=$B", f'{base} -f "branch=${{B}}"', f"{base} -f branch=feat/x -f branch=main",
                    f"{base} -f branch=feat/x -f branch=feat/x"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "deny")
        self.assert_main_change(f"{base} -f branch=feat/x -f branch=main")
        self.assertEqual(self.bash(f"{base} -f branch=feat/x")[0], "allow")

    def test_api_merge_with_hostname_is_human(self):
        """T20 15: gh --hostname x api repos/o/r/pulls/3/merge — 다른 호스트일 수 있어 판정 head 고정을 믿지 않는다."""
        self.config({"auto_gates": ["merge_main"]})
        head = put_verdict(self.root, "app", 3, self.app, "feat/x", "green")
        for cmd in (f"gh --hostname x api repos/me/app/pulls/3/merge -X PUT -f sha={head}",
                    f"gh api --hostname x repos/me/app/pulls/3/merge -X PUT -f sha={head}",
                    f"gh --hostname=github.com api repos/me/app/pulls/3/merge -X PUT -f sha={head}"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.bash(cmd)[0], "deny")
        self.assertFalse(any(a["gate"] == "merge_main" for a in self.project()["approvals"]))


if __name__ == "__main__":
    unittest.main()
