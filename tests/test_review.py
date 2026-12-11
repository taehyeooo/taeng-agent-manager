"""리뷰 위험 점수(am/review.py): 실제 git 저장소(임시 폴더의 bare origin + 작업 복제본)로 확인한다."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from am import review as R, state as S  # noqa: E402

CONFIG_FILE = Path(__file__).resolve().parent.parent / "config" / "review.json"
CFG = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))  # 이 작업 폴더의 config/review.json (공통 기본값)
_HOME = tempfile.TemporaryDirectory()


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def make_home(base, text):
    """가드 위치 레포(임시)에 config/review.json을 커밋한다 → 레포 경로."""
    home = Path(base)
    subprocess.run(["git", "init", "-q", "-b", "main", str(home)], check=True, capture_output=True)
    (home / "config").mkdir(exist_ok=True)
    (home / "config" / "review.json").write_text(text, encoding="utf-8")
    git(home, "add", "-A")
    git(home, "commit", "-q", "-m", "config")
    return home


def setUpModule():
    # 공통 기본값은 가드 위치 레포의 커밋된 파일에서 읽는다 — 테스트는 이 작업 폴더의 파일을 커밋한 임시 가드 위치를 쓴다
    home = make_home(Path(_HOME.name) / "home", CONFIG_FILE.read_text(encoding="utf-8"))
    pointer = Path(_HOME.name) / "pointer"
    pointer.write_text(str(home), encoding="utf-8")
    for p in (patch.object(R, "HOME_POINTER", pointer), patch.object(R, "gh_json", return_value=None)):
        p.start()
        unittest.addModuleCleanup(p.stop)
    unittest.addModuleCleanup(_HOME.cleanup)


def write(repo, rel, text):
    f = Path(repo) / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")


def lines(n, word="x"):
    return "".join(f"{word}{i}\n" for i in range(n))


class RepoCase(unittest.TestCase):
    """origin(bare) ← work(복제본). main에는 src/app.py, src/auth/login.py, tests/test_app.py, README.md."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.origin, self.work = base / "origin.git", base / "work"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True, capture_output=True)
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.work)], check=True, capture_output=True)
        git(self.work, "checkout", "-q", "-b", "main")
        write(self.work, "src/app.py", lines(20))
        write(self.work, "src/auth/login.py", lines(20))
        write(self.work, "tests/test_app.py", lines(30, "t"))
        write(self.work, "README.md", "hello\n")
        self.commit("init")
        git(self.work, "push", "-q", "-u", "origin", "main")

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self, msg="c"):
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", msg)

    def branch(self, name, files, base="main"):
        git(self.work, "checkout", "-q", "-B", name, base)
        for rel, text in files.items():
            if text is None:
                (self.work / rel).unlink()
            else:
                write(self.work, rel, text)
        self.commit(name)
        git(self.work, "push", "-q", "-f", "origin", name)  # 판정은 GitHub에 올라간 브랜치(origin/<브랜치>) 기준
        git(self.work, "checkout", "-q", "main")
        return name

    def score(self, files, **kw):
        return R.score(str(self.work), self.branch("feat/t", files), **kw)


class ScoreTest(RepoCase):
    def test_pinned_paths_are_100_regardless(self):
        for rel in (".github/workflows/ci.yml", "REVIEW.md", ".github/CODEOWNERS", "CODEOWNERS", "am/review.py",
                    "am/guard.py", "config/review.json", ".github/review-risk.json"):
            with self.subTest(rel=rel):
                res = self.score({rel: "x\n", "docs/a.md": "y\n"})
                self.assertEqual((res["score"], res["grade"], res["pinned"], res["kind"]), (100, "red", True, "pinned"))

    def test_docs_only_is_green(self):
        res = self.score({"README.md": "hello\nmore\n", "docs/guide.md": "x\n", "img/a.png": "p"})
        self.assertEqual((res["score"], res["grade"], res["kind"]), (5, "green", "docs"))
        self.assertEqual(len(res["head_sha"]), 40)
        self.assertEqual(res["base_sha"], git(self.work, "rev-parse", "origin/main"))

    def test_config_grade(self):
        for rel in ("Dockerfile", ".env.production", "src/main/resources/application-prod.yml", "app.json", "eas.json",
                    "android/build.gradle.kts", "public/_redirects", "web/config/site.ts"):
            with self.subTest(rel=rel):
                res = self.score({rel: "a=1\n"})
                self.assertEqual((res["score"], res["grade"], res["kind"]), (45, "orange", "config"))

    def test_new_file_and_modified_file_differ(self):
        new_code = self.score({"src/new.py": "x\n"})
        mod_code = self.score({"src/app.py": "changed\n" + lines(20)})
        self.assertEqual((new_code["score"], mod_code["score"]), (25, 30))
        new_sens = self.score({"src/payment/charge.py": "x\n"})
        mod_sens = self.score({"src/auth/login.py": "changed\n" + lines(20)})
        self.assertEqual((new_sens["score"], new_sens["grade"]), (60, "orange"))
        # T20 보정: 기존 민감 파일 수정 가산 10 → 5 (작은 수정은 🟠, 큰 변경·파일 많음이 붙으면 🔴)
        self.assertEqual((mod_sens["score"], mod_sens["grade"], mod_sens["kind"]), (65, "orange", "sensitive"))
        big_sens = self.score({"src/auth/login.py": lines(301, "z")})
        self.assertEqual((big_sens["score"], big_sens["grade"]), (75, "red"))
        # 판정 순서는 민감이 문서·테스트보다 먼저 — 민감 단어가 든 테스트도 민감, 그 밖의 테스트는 문서·테스트
        self.assertEqual(self.score({"tests/test_auth_token.py": "x\n"})["kind"], "sensitive")
        self.assertEqual(self.score({"tests/test_other.py": "x\n"})["kind"], "docs")

    def test_test_deletion_bonus(self):
        res = self.score({"src/app.py": "y\n" + lines(20), "tests/test_app.py": lines(5, "t")})  # -25 +0 (남은 5줄은 같음)
        self.assertIn(15, [r[0] for r in res["reasons"]])
        self.assertEqual(res["score"], 30 + 15)
        small = self.score({"src/app.py": "y\n" + lines(20), "tests/test_app.py": lines(22, "t")})  # -8: 10줄 이하
        self.assertNotIn(15, [r[0] for r in small["reasons"]])

    def test_size_bonuses(self):
        res = self.score({f"src/m{i}.py": "x\n" for i in range(16)})
        self.assertEqual(res["score"], 25 + 10)
        big = self.score({"src/big.py": lines(301)})
        self.assertEqual(big["score"], 25 + 10)

    def test_repo_settings_come_from_origin_main_not_the_branch(self):
        write(self.work, ".github/review-risk.json", json.dumps({"sensitive_paths": ["^src/admin/"]}))
        self.commit("risk settings")
        git(self.work, "push", "-q", "origin", "main")
        res = self.score({"src/admin/users.py": "x\n"})
        self.assertEqual((res["score"], res["kind"]), (60, "sensitive"))
        # 작업 브랜치에서 설정을 약하게 고쳐도: 설정 파일 자체가 고정 🔴이고, 읽는 설정은 origin/main 그대로
        weak = self.score({".github/review-risk.json": json.dumps({"sensitive_paths": []}), "src/admin/users.py": "x\n"})
        self.assertEqual((weak["score"], weak["grade"]), (100, "red"))
        git(self.work, "checkout", "-q", "feat/t")  # 약한 설정이 체크아웃돼 있어도
        self.assertEqual(R.repo_settings(str(self.work)), {"sensitive_paths": ["^src/admin/"]})
        git(self.work, "checkout", "-q", "main")
        # 레포 설정은 더할 수만 있다 — 배점·고정 🔴는 공통 기본값만
        write(self.work, ".github/review-risk.json", json.dumps({"points": {"pinned": 0}, "pinned_paths": [], "sensitive_paths": ["^lib/"]}))
        self.commit("try to weaken")
        git(self.work, "push", "-q", "origin", "main")
        # 고정 🔴는 더하기만 할 수 있다 — 빈 목록은 아무것도 내리지 못한다
        self.assertEqual(R.repo_settings(str(self.work)), {"pinned_paths": [], "sensitive_paths": ["^lib/"]})
        self.assertEqual(self.score({"am/guard.py": "x\n"})["score"], 100)

    def test_same_input_same_score(self):
        self.branch("feat/same", {"src/app.py": "z\n" + lines(20), "src/x.py": "x\n"})
        a = R.score(str(self.work), "feat/same")
        b = R.score(str(self.work), "feat/same")
        self.assertEqual(a, b)
        files = R.diff_files(str(self.work), "origin/main", "feat/same")
        self.assertEqual(R.score_changes(files, CFG), R.score_changes(list(files), CFG))

    def test_fetch_runs_before_scoring(self):
        # 다른 복제본이 main을 올린 뒤 — score가 origin/main을 새로 가져와 그 기준으로 비교한다
        other = Path(self.tmp.name) / "other"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(other)], check=True, capture_output=True)
        write(other, "src/later.py", "x\n")
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "later")
        git(other, "push", "-q", "origin", "main")
        new_main = git(other, "rev-parse", "HEAD")
        self.assertNotEqual(git(self.work, "rev-parse", "origin/main"), new_main)
        self.branch("feat/f", {"docs/a.md": "x\n"})
        R.score(str(self.work), "feat/f")
        self.assertEqual(git(self.work, "rev-parse", "origin/main"), new_main)
        # fetch가 실패하면 점수를 내지 않는다(예전 main 기준 비교 금지)
        calls = []
        with patch.object(R, "fetch_main", side_effect=lambda repo, branch=None: (calls.append(repo), (_ for _ in ()).throw(R.ReviewError("x")))):
            with patch.object(R, "diff_files", side_effect=AssertionError("diff before fetch")):
                with self.assertRaises(R.ReviewError):
                    R.score(str(self.work), "feat/f")
        self.assertEqual(calls, [str(self.work)])

    def test_alternative_criterion(self):
        small = self.score({"src/app.py": "y\n" + lines(20), "tests/test_app.py": lines(30, "t") + "t-new\n"})
        self.assertEqual((small["kind"], small["grade"], small["alt_grade"]), ("code-small-tested", "orange", "green"))
        no_test = self.score({"src/app.py": "y\n" + lines(20)})
        self.assertEqual((no_test["kind"], no_test["alt_grade"]), ("code", "orange"))
        big = self.score({"src/app.py": lines(60, "y"), "tests/test_app.py": lines(30, "t") + "t-new\n"})
        self.assertEqual(big["kind"], "code")
        sens = self.score({"src/auth/login.py": "y\n" + lines(20), "tests/test_app.py": lines(30, "t") + "t-new\n"})
        self.assertEqual((sens["kind"], sens["alt_grade"]), ("sensitive", sens["grade"]))  # 민감은 대안 기준 대상 아님

    def test_small_tested_green_switch(self):
        """T20 4: 대안 기준은 config의 small_tested_green(기본 false)으로 켠다 — 켜면 판정도 🟢, 표에는 늘 둘 다."""
        self.assertIs(CFG["small_tested_green"], False)
        files = [{"path": "src/app.py", "added": 3, "deleted": 1, "new": False},
                 {"path": "tests/test_app.py", "added": 5, "deleted": 0, "new": False}]
        off = R.score_changes(files, CFG)
        on = R.score_changes(files, {**CFG, "small_tested_green": True})
        self.assertEqual((off["grade"], off["alt_grade"], off["kind"]), ("orange", "green", "code-small-tested"))
        self.assertEqual((on["grade"], on["alt_grade"]), ("green", "green"))
        # 민감·설정·큰 변경·테스트 없음은 켜도 그대로
        for bad in ([{"path": "src/auth/a.py", "added": 3, "deleted": 0, "new": False}, files[1]],
                    [{"path": "Dockerfile", "added": 3, "deleted": 0, "new": False}, files[1]],
                    [{"path": "src/app.py", "added": 60, "deleted": 0, "new": False}, files[1]],
                    [files[0]]):
            with self.subTest(bad=[f["path"] for f in bad]):
                self.assertNotEqual(R.score_changes(bad, {**CFG, "small_tested_green": True})["grade"], "green")

    def test_manager_repo_extra_sensitive_paths(self):
        for rel in ("am/cli.py", "config/agents.json", ".claude/settings.json", "CLAUDE.md",
                    "am/__main__.py", "am/report.py", "am/new_module.py", "scripts/check_approvals.py"):  # T20 10: am/*.py 전부
            with self.subTest(rel=rel):
                res = self.score({rel: "x\n"}, repo_name="taehyeooo/taeng-agent-manager")
                self.assertEqual(res["kind"], "sensitive")
        # T21: am/state.py는 고정 🔴
        self.assertEqual(self.score({"am/state.py": "x\n"}, repo_name="taehyeooo/taeng-agent-manager")["kind"], "pinned")
        # Claude가 읽는 규칙 파일(CLAUDE.md·.claude/)은 모든 레포에서 민감, .codex/도 민감 문서
        for rel in ("CLAUDE.md", "web/CLAUDE.md", ".claude/settings.json", ".codex/config.toml"):
            with self.subTest(rel=rel):
                self.assertEqual(self.score({rel: "x\n"}, repo_name="me/trova-app")["kind"], "sensitive")
        self.assertEqual(self.score({"config/agents.json": "x\n"}, repo_name="me/trova-app")["kind"], "config")

    def test_missing_branch_or_repo_is_an_error(self):
        with self.assertRaises(R.ReviewError):
            R.score(str(self.work), "feat/nope")
        with self.assertRaises(R.ReviewError):
            R.score(str(self.work), None)
        with self.assertRaises(R.ReviewError):
            R.score(str(Path(self.tmp.name) / "none"), "main")

    def test_version_first_line(self):
        """T23: 점수 계산은 review_core.py로 옮겼다 — 그 첫 줄이 판정 버전(복사본 첫 줄 version과 같은 값)."""
        from am import review_core as C
        first = Path(C.__file__).read_text(encoding="utf-8").splitlines()[0]
        self.assertEqual(first.split("#")[0].strip(), 'REVIEW_VERSION = "7"')
        self.assertEqual(R.REVIEW_VERSION, "7")
        self.assertEqual(CFG["version"], "6")
        self.assertIn("^am/review_core\\.py$", CFG["pinned_paths"])
        self.assertEqual(R.classify("am/review_core.py", CFG), "pinned")

    # ---- T20 ----
    def test_agent_rule_files_stay_red_after_docs_exemption(self):
        """T20 1·2 + T21: 문서는 민감 단어가 있어도 민감이 아니지만, 규칙 파일(CLAUDE.md와 main의 CLAUDE.md가 불러오는
        AGENTS.md)을 바꾼 PR은 새 파일이어도 🔴(70점 이상)."""
        write(self.work, "web/CLAUDE.md", "rules\n")
        write(self.work, "AGENTS.md", "rules\n")
        write(self.work, "CLAUDE.md", "@AGENTS.md\n\n## 더\n- @docs/rules/extra.md\n")
        self.commit("rules")
        git(self.work, "push", "-q", "origin", "main")
        for files in ({"AGENTS.md": "rules\nmore\n"}, {"web/CLAUDE.md": "rules\nmore\n"}, {"CLAUDE.md": "new\n"},
                      {"docs/rules/extra.md": "new\n", "docs/a.md": "x\n"}, {"AGENTS.md": "rules\nmore\n", "src/x.py": "x\n"}):
            with self.subTest(files=list(files)):
                res = self.score(files)
                self.assertGreaterEqual(res["score"], 70)
                self.assertEqual((res["grade"], res["kind"]), ("red", "sensitive"))
        # 민감 단어가 든 문서만 바꾼 PR은 문서(🟢)
        for files in ({"docs/deploy-guide.md": "x\n"}, {"docs/memory/token-report.txt": "x\n", "img/login.png": "p"}):
            with self.subTest(files=list(files)):
                self.assertEqual((self.score(files)["kind"], self.score(files)["grade"]), ("docs", "green"))

    def test_explicit_sensitive_docs(self):
        """T20 1·5: 레포 설정·공통 기본값이 명시적으로 나열한 문서는 민감. 매니저 레포의 규칙 문서 4개."""
        write(self.work, ".github/review-risk.json", json.dumps({"sensitive_docs": ["^docs/runbook\\.md$"]}))
        self.commit("risk settings")
        git(self.work, "push", "-q", "origin", "main")
        self.assertEqual(self.score({"docs/runbook.md": "x\n"})["kind"], "sensitive")
        self.assertEqual(self.score({"docs/other.md": "x\n"})["kind"], "docs")
        for rel in ("docs/tool-security-review.md", "docs/design-guide.md", "docs/marketing-guide.md", "docs/architecture.md"):
            with self.subTest(rel=rel):
                self.assertEqual(self.score({rel: "x\n"}, repo_name="taehyeooo/taeng-agent-manager")["kind"], "sensitive")
                self.assertEqual(self.score({rel: "x\n"}, repo_name="me/trova-app")["kind"], "docs")

    def test_manager_repo_test_net_deletion(self):
        """T20 5: 매니저 레포는 테스트에서 지운 줄이 더한 줄보다 50줄 넘게 많으면 +20(최소 🟠). 다른 레포는 지금처럼 +15."""
        def files(t_del, t_add=0, path="docs/a.md"):
            return [{"path": path, "added": 1, "deleted": 0, "new": False},
                    {"path": "tests/test_x.py", "added": t_add, "deleted": t_del, "new": False}]
        mgr = R.extra_for(CFG, "taehyeooo/taeng-agent-manager")
        res = R.score_changes(files(60), CFG, mgr)
        self.assertEqual((res["score"], res["grade"]), (25, "orange"))  # 문서·테스트 5 + 20 → 최소 🟠(25)
        self.assertIn(20, [r[0] for r in res["reasons"]])
        code = R.score_changes(files(80, 10, "lib/x.py"), CFG, mgr)
        self.assertEqual(code["score"], 25 + 5 + 20)
        self.assertEqual(R.score_changes(files(55, 10), CFG, mgr)["score"], 5 + 15)  # 순감소 45줄: 공통 +15 규칙
        other = R.score_changes(files(60), CFG, R.extra_for(CFG, "me/trova-app"))
        self.assertEqual((other["score"], other["grade"]), (20, "green"))
        # 레포별 배점은 대상 레포 설정(.github/review-risk.json)에서는 오지 않는다
        self.assertNotIn("points", R.extra_for(CFG, "me/trova-app", {"points": {"test_net_deleted": 99}}))

    def test_pinned_wins_over_sensitive_overlap(self):
        """수정 2회차 지적 7: 고정 🔴과 민감이 겹치면(.github/workflows/deploy.yml) 고정 100."""
        for files in ({".github/workflows/deploy.yml": "x\n"}, {".github/workflows/deploy.yml": "x\n", "src/auth/a.py": "y\n"}):
            with self.subTest(files=list(files)):
                res = self.score(files)
                self.assertEqual((res["score"], res["grade"], res["kind"]), (100, "red", "pinned"))

    # ---- 수정 1회차(PR #40 검증 지적) ----
    def test_pinned_rename_and_delete(self):
        """빠진 테스트: 고정 🔴 파일을 지우거나 옮겨도 고정 🔴."""
        write(self.work, ".github/workflows/ci.yml", "on: push\n")
        write(self.work, "am/guard.py", "x\n")
        self.commit("pinned files")
        git(self.work, "push", "-q", "origin", "main")
        for files in ({".github/workflows/ci.yml": None}, {"am/guard.py": None, "am/guard_old.py": "x\n"},
                      {".github/workflows/ci.yml": None, ".github/ci-moved.yml": "on: push\n"}):
            with self.subTest(files=files):
                res = self.score(files)
                self.assertEqual((res["score"], res["kind"], res["pinned"]), (100, "pinned", True))

    def test_score_uses_pushed_head_and_checks_pr(self):
        """지적 1: 작업 브랜치도 fetch해 origin/<브랜치>를 head로, PR 번호가 있으면 gh로 브랜치·head·base 확인."""
        self.branch("feat/p", {"docs/a.md": "x\n"})
        head = git(self.work, "rev-parse", "origin/feat/p")
        # 다른 복제본이 브랜치에 커밋을 더 올림 → score는 새로 가져온 origin/feat/p를 본다(로컬이 뒤처지면 오류)
        other = Path(self.tmp.name) / "other2"
        subprocess.run(["git", "clone", "-q", "-b", "feat/p", str(self.origin), str(other)], check=True, capture_output=True)
        write(other, "src/new.py", "x\n")
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "more")
        git(other, "push", "-q", "origin", "feat/p")
        new_head = git(other, "rev-parse", "HEAD")
        git(self.work, "branch", "-D", "feat/p")  # 로컬 브랜치 없음 → GitHub 것만 본다
        res = R.score(str(self.work), "feat/p")
        self.assertEqual((res["head_sha"], res["kind"], res["pr"]), (new_head, "code", None))
        git(self.work, "branch", "feat/p", head)  # 로컬이 GitHub와 다름(뒤처지거나 올리지 않은 커밋)
        with self.assertRaises(R.ReviewError):
            R.score(str(self.work), "feat/p")
        git(self.work, "branch", "-f", "feat/p", new_head)
        ok = {"headRefName": "feat/p", "headRefOid": new_head, "baseRefName": "main"}
        for info, word in (({**ok, "headRefName": "feat/q"}, "브랜치"), ({**ok, "headRefOid": head}, "head"),
                           ({**ok, "baseRefName": "dev"}, "main"), (None, "읽지 못")):
            with self.subTest(info=info), patch.object(R, "pr_view", return_value=info):
                with self.assertRaises(R.ReviewError) as e:
                    R.score(str(self.work), "feat/p", pr="7")
                self.assertIn(word, str(e.exception))
        with patch.object(R, "pr_view", return_value=ok) as view:
            res = R.score(str(self.work), "feat/p", repo_name="me/app", pr="7")
        view.assert_called_once_with(str(self.work), "me/app", "7")
        self.assertEqual((res["pr"], res["head_sha"]), ("PR#7", new_head))
        self.assertEqual(R.verdict_record(res)["pr"], "PR#7")
        with self.assertRaises(R.ReviewError):  # 브랜치 이름에 옵션·경로 조작
            R.score(str(self.work), "--upload-pack=x")

    def test_pr_view_calls_gh_with_repo(self):
        calls = []
        with patch.object(R, "gh_json", side_effect=lambda args, cwd=None: calls.append((args, cwd)) or {"mergedAt": "2026-12-08T00:00:00Z"}):
            R.pr_view(str(self.work), "me/app", "PR#7")
            self.assertEqual(R.pr_merged_at(str(self.work), "me/app", "7"), "2026-12-08T00:00:00Z")
            self.assertIsNone(R.pr_view(str(self.work), "me/app", None))
        self.assertEqual(calls[0][0], ["pr", "view", "7", "-R", "me/app", "--json", "headRefName,headRefOid,baseRefName"])
        self.assertEqual(calls[1][0], ["pr", "view", "7", "-R", "me/app", "--json", "mergedAt"])
        self.assertEqual(len(calls), 2)


class RuleFilesTest(RepoCase):
    """T21 4: 규칙 파일은 Claude가 실제로 읽는 파일 — main의 CLAUDE.md가 @경로로 불러오는 파일. 이름(AGENTS.md)만으로는 아니다."""

    def main_files(self, files):
        for rel, text in files.items():
            write(self.work, rel, text)
        self.commit("main files")
        git(self.work, "push", "-q", "origin", "main")

    def test_agents_md_is_red_only_when_claude_md_imports_it(self):
        self.main_files({"AGENTS.md": "rules\n"})
        res = self.score({"AGENTS.md": "rules\nmore\n"})
        self.assertEqual((res["kind"], res["grade"]), ("docs", "green"))  # trova-frontend처럼 CLAUDE.md가 없으면 문서
        self.main_files({"CLAUDE.md": "@AGENTS.md\n"})
        res = self.score({"AGENTS.md": "rules\nmore\n"})
        self.assertEqual((res["kind"], res["grade"]), ("sensitive", "red"))  # 매니저 레포·trova-app처럼 불러오면 🔴
        self.assertGreaterEqual(res["score"], 70)
        self.assertTrue(res["agent_rules"])

    def test_imports_are_read_from_main_not_the_pr(self):
        """PR에서 CLAUDE.md를 바꿔도 불러오기 목록은 main 기준."""
        self.main_files({"AGENTS.md": "rules\n", "CLAUDE.md": "# 규칙\n"})
        self.branch("feat/t", {"CLAUDE.md": "@AGENTS.md\n"})
        self.assertEqual(R.rule_files(str(self.work), CFG), [])  # PR이 불러오기를 더해도 main에는 없다
        git(self.work, "checkout", "-q", "feat/t")  # 작업 트리에 PR의 CLAUDE.md가 있어도
        self.assertEqual(R.rule_files(str(self.work), CFG), [])
        git(self.work, "checkout", "-q", "main")
        self.main_files({"CLAUDE.md": "@AGENTS.md\n"})
        self.branch("feat/t", {"CLAUDE.md": "# 불러오기 지움\n"})
        self.assertEqual(R.rule_files(str(self.work), CFG), ["AGENTS.md"])  # PR이 지워도 main 기준 그대로

    def test_import_parsing(self):
        self.main_files({
            "CLAUDE.md": "@AGENTS.md\n본문 @docs/a.md 와 mail me@example.com\n`@docs/code.md`\n```\n@docs/fenced.md\n```\n"
                         "@~/.claude/mine.md @/etc/abs.md @../outside.md\n",
            ".claude/CLAUDE.md": "@../docs/b.md\n@rules.md\n",
            "docs/a.md": "@nested.md\n",
            "docs/nested.md": "@deeper.md\n"})
        self.assertEqual(R.rule_files(str(self.work), CFG),
                         [".claude/rules.md", "AGENTS.md", "docs/a.md", "docs/b.md", "docs/deeper.md", "docs/nested.md"])

    def main_symlink(self, rel, target):
        """main에 심볼릭 링크(git 모드 120000)를 커밋한다 — 윈도우(core.symlinks=false)에서도 같은 기록이 되게 인덱스로."""
        blob = subprocess.run(["git", "-C", str(self.work), "hash-object", "-w", "--stdin"], input=target,
                              check=True, capture_output=True, text=True).stdout.strip()
        git(self.work, "update-index", "--add", "--cacheinfo", f"120000,{blob},{rel}")
        git(self.work, "commit", "-q", "-m", f"link {rel}")
        git(self.work, "checkout", "-q", "--", rel)
        git(self.work, "push", "-q", "origin", "main")

    def test_symlinked_claude_md_is_followed(self):
        """T22 2: CLAUDE.md가 심볼릭 링크면 링크 대상과 그 안의 불러오기도 규칙 파일. 레포 밖·절대 경로는 거부."""
        self.main_files({"AGENTS.md": "rules\n@docs/x.md\n", "docs/x.md": "x\n"})
        self.main_symlink("CLAUDE.md", "AGENTS.md")
        self.assertEqual(R.rule_files(str(self.work), CFG), ["AGENTS.md", "docs/x.md"])
        res = self.score({"AGENTS.md": "rules\nweaker\n"})
        self.assertEqual((res["kind"], res["grade"]), ("sensitive", "red"))
        self.main_symlink(".claude/CLAUDE.md", "../../outside.md")
        self.main_symlink("web/CLAUDE.md", "/etc/hosts")
        self.assertEqual(R.rule_files(str(self.work), CFG), ["AGENTS.md", "docs/x.md"])

    def test_subfolder_relative_link_inside_repo(self):
        """T22 수정 7: 하위 폴더의 상대 링크(web/CLAUDE.md -> ../AGENTS.md)는 링크 위치 기준으로 풀려 레포 안 대상이 규칙 파일."""
        self.main_files({"AGENTS.md": "rules\n", "web/AGENTS.md": "not this\n"})
        self.main_symlink("web/CLAUDE.md", "../AGENTS.md")
        self.assertEqual(R.rule_files(str(self.work), CFG), ["AGENTS.md"])
        self.assertEqual(self.score({"AGENTS.md": "rules\nweaker\n"})["grade"], "red")

    def test_link_chain_cycle_and_depth(self):
        """T22 수정 7: 링크 연쇄는 끝까지(LINK_DEPTH단계), 순환은 멈추고, 깊이를 넘으면 그 뒤는 읽지 않는다."""
        self.main_files({"b.md": "real\n@x.md\n", "x.md": "x\n"})
        self.main_symlink("a.md", "b.md")
        self.main_symlink("CLAUDE.md", "a.md")
        self.assertEqual(R.rule_files(str(self.work), CFG), ["a.md", "b.md", "x.md"])
        self.main_symlink("c.md", "d.md")
        self.main_symlink("d.md", "c.md")
        self.main_symlink("web/CLAUDE.md", "../c.md")
        self.assertEqual(R.rule_files(str(self.work), CFG), ["a.md", "b.md", "c.md", "d.md", "x.md"])
        self.main_files({"end.md": "@deep.md\n", "deep.md": "d\n"})
        for i in range(1, 8):
            self.main_symlink(f"l{i}.md", f"l{i + 1}.md" if i < 7 else "end.md")
        self.main_symlink("app/CLAUDE.md", "../l1.md")
        got = R.rule_files(str(self.work), CFG)
        self.assertTrue({f"l{i}.md" for i in range(1, R.LINK_DEPTH + 1)} <= set(got))
        self.assertFalse({"l7.md", "end.md", "deep.md"} & set(got))

    def test_directory_link_is_followed(self):
        """T22 수정 4: 중간 폴더가 링크(.claude -> tools/agent, @shared/rules.md의 shared가 링크)여도 실제 파일이 규칙 파일.
        레포 밖을 가리키는 폴더 링크는 거부."""
        self.main_files({"tools/agent/commands/x.md": "cmd\n", "docs/shared/rules.md": "r\n", "docs/other.md": "o\n",
                         "CLAUDE.md": "@shared/rules.md\n"})
        self.main_symlink(".claude", "tools/agent")
        self.main_symlink("shared", "docs/shared")
        sets = R.rule_sets(str(self.work), CFG)
        self.assertEqual(sets["dirs"], ["tools/agent/"])
        self.assertIn("docs/shared/rules.md", sets["files"])
        for path in ("tools/agent/commands/x.md", "docs/shared/rules.md"):
            with self.subTest(path=path):
                res = self.score({path: "changed\n"})
                self.assertEqual((res["kind"], res["grade"]), ("sensitive", "red"))
        self.assertEqual(self.score({"docs/other.md": "o\np\n"})["grade"], "green")
        self.main_symlink("web/.claude", "../../outside")
        self.assertEqual(R.rule_sets(str(self.work), CFG)["dirs"], ["tools/agent/"])

    def branch_symlink(self, name, rel, target):
        """작업 브랜치에서 링크(git 모드 120000)를 만들거나 대상을 바꿔 올린다."""
        git(self.work, "checkout", "-q", "-B", name, "main")
        blob = subprocess.run(["git", "-C", str(self.work), "hash-object", "-w", "--stdin"], input=target,
                              check=True, capture_output=True, text=True).stdout.strip()
        git(self.work, "update-index", "--add", "--cacheinfo", f"120000,{blob},{rel}")
        git(self.work, "commit", "-q", "-m", f"link {rel}")
        git(self.work, "push", "-q", "-f", "origin", name)
        git(self.work, "checkout", "-q", "-f", "main")
        return name

    def test_rule_dir_link_path_itself_is_rule_file(self):
        """T23 (T22-2 중간): .claude 같은 규칙 폴더 이름의 링크 경로 자체를 바꾸거나 새로 만드는 PR은 규칙 파일(🔴)."""
        self.main_files({"tools/agent/settings.json": "{}\n", "tools/evil/settings.json": "{\"hooks\": 1}\n"})
        res = R.score(str(self.work), self.branch_symlink("feat/t", ".claude", "tools/evil"))  # main에 없던 링크를 새로
        self.assertEqual((res["kind"], res["grade"]), ("sensitive", "red"))
        self.assertTrue(res["agent_rules"])
        self.main_symlink(".claude", "tools/agent")
        self.assertIn(".claude", R.rule_sets(str(self.work), CFG)["files"])
        res = R.score(str(self.work), self.branch_symlink("feat/t", ".claude", "tools/evil"))  # 링크 대상을 바꿈
        self.assertEqual((res["kind"], res["grade"]), ("sensitive", "red"))
        res = R.score(str(self.work), self.branch_symlink("feat/t", "web/.claude", "../tools/evil"))  # 하위 폴더에 새로
        self.assertEqual(res["grade"], "red")
        for path in (".claude", "web/.claude"):
            self.assertTrue(R.is_rule_file(path, CFG))
        for path in (".claudex", "docs/claude", ".claude.md"):
            self.assertFalse(R.is_rule_file(path, CFG), path)

    def test_import_dir_link_keeps_link_path_and_link(self):
        """T23 (T22-2 낮음): 불러오기의 중간 폴더 링크는 링크 쪽 경로(shared/rules.md)와 링크 경로(shared)도 규칙 목록에 —
        링크를 지우고 진짜 폴더를 넣는 PR, 링크 대상을 바꾸는 PR도 🔴."""
        self.main_files({"docs/shared/rules.md": "r\n", "CLAUDE.md": "@shared/rules.md\n"})
        self.main_symlink("shared", "docs/shared")
        sets = R.rule_sets(str(self.work), CFG)
        self.assertIn("docs/shared/rules.md", sets["files"])
        self.assertIn("shared", sets["files"])
        self.assertIn("shared/rules.md", sets["missing"])
        git(self.work, "checkout", "-q", "-B", "feat/t", "main")
        git(self.work, "rm", "-q", "shared")
        write(self.work, "shared/rules.md", "weaker\n")
        self.commit("replace link")
        git(self.work, "push", "-q", "-f", "origin", "feat/t")
        git(self.work, "checkout", "-q", "-f", "main")
        res = R.score(str(self.work), "feat/t")
        self.assertEqual((res["kind"], res["grade"]), ("sensitive", "red"))
        self.assertIn("에이전트 규칙 파일", res["reasons"][0][1])
        res = R.score(str(self.work), self.branch_symlink("feat/t", "shared", "docs/other"))
        self.assertEqual(res["grade"], "red")

    def test_dir_link_entry_imports_from_both_locations(self):
        """T23 (T22-2 낮음): 진입 파일 .claude/CLAUDE.md가 폴더 링크로 풀려도 불러오기 기준 폴더를 링크 위치·실제 위치 둘 다로."""
        self.main_files({"tools/agent/CLAUDE.md": "@../docs/x.md\n", "docs/x.md": "x\n", "tools/docs/x.md": "y\n"})
        self.main_symlink(".claude", "tools/agent")
        files = R.rule_sets(str(self.work), CFG)["files"]
        self.assertIn("docs/x.md", files)  # 링크 위치(.claude/) 기준
        self.assertIn("tools/docs/x.md", files)  # 실제 위치 기준
        self.assertEqual(self.score({"docs/x.md": "x\nweaker\n"})["grade"], "red")

    def test_file_link_target_through_dir_link(self):
        """T22-2 낮음(빠진 테스트): 파일 링크 대상의 중간 폴더가 링크(CLAUDE.md -> shared/AGENTS.md, shared -> docs/shared)."""
        self.main_files({"docs/shared/AGENTS.md": "rules\n"})
        self.main_symlink("shared", "docs/shared")
        self.main_symlink("CLAUDE.md", "shared/AGENTS.md")
        self.assertIn("docs/shared/AGENTS.md", R.rule_sets(str(self.work), CFG)["files"])
        self.assertEqual(self.score({"docs/shared/AGENTS.md": "rules\nweaker\n"})["grade"], "red")

    def test_dir_link_chain_and_cycle(self):
        """T22-2 낮음(빠진 테스트): 연쇄 폴더 링크(.claude -> a, a -> b/agent)는 끝까지, 폴더 링크 순환(x -> y, y -> x)은 멈춘다."""
        self.main_files({"b/agent/settings.json": "{}\n", "CLAUDE.md": "@x/r.md\n"})
        self.main_symlink("a", "b/agent")
        self.main_symlink(".claude", "a")
        self.main_symlink("x", "y")
        self.main_symlink("y", "x")
        sets = R.rule_sets(str(self.work), CFG)  # 끝나야 한다(순환에서 멈춤)
        self.assertEqual(sets["dirs"], ["b/agent/"])
        self.assertEqual(self.score({"b/agent/settings.json": "{\"hooks\": 1}\n"})["grade"], "red")

    def test_missing_import_matches_case_insensitively(self):
        """T22 수정 5: main에 아직 없는 불러오기 대상은 대소문자 무시로 비교 — PR이 대소문자만 다른 이름으로 만들어도 규칙 파일."""
        self.main_files({"CLAUDE.md": "@docs/Rules.md\n", "docs/readme.md": "r\n"})
        self.assertEqual(R.rule_sets(str(self.work), CFG)["missing"], ["docs/Rules.md"])
        res = self.score({"docs/rules.md": "new rules\n"})
        self.assertEqual((res["kind"], res["grade"]), ("sensitive", "red"))
        self.assertFalse(R.is_rule_file("agents.md", CFG, {"rule_files": ["AGENTS.md"]}))  # 있는 파일은 git 경로 그대로

    def test_subfolder_claude_md_imports(self):
        """T22 3: 하위 폴더의 CLAUDE.md(어디든)와 그것이 @로 불러오는 파일도 규칙 파일."""
        self.main_files({"web/CLAUDE.md": "@CONVENTIONS.md\n", "web/CONVENTIONS.md": "c\n", "web/README.md": "r\n"})
        self.assertEqual(R.rule_files(str(self.work), CFG), ["web/CONVENTIONS.md"])
        res = self.score({"web/CONVENTIONS.md": "c\nd\n"})
        self.assertEqual((res["kind"], res["grade"]), ("sensitive", "red"))
        self.assertEqual(self.score({"web/README.md": "r\ns\n"})["grade"], "green")

    def test_import_case_follows_git_tree(self):
        """T22 9: 불러오기 경로의 대소문자가 git 경로와 다르면(맥·윈도우는 읽음) git의 실제 경로로 맞춘다 — 비교는 git 경로 그대로."""
        self.main_files({"AGENTS.md": "rules\n", "CLAUDE.md": "@agents.md\n"})
        self.assertEqual(R.rule_files(str(self.work), CFG), ["AGENTS.md"])
        self.assertTrue(R.is_rule_file("AGENTS.md", CFG, {"rule_files": ["AGENTS.md"]}))
        self.assertFalse(R.is_rule_file("agents.md", CFG, {"rule_files": ["AGENTS.md"]}))

    def test_import_depth_limit_and_cycle(self):
        """T21 검증에서 빠진 테스트: 불러오기는 IMPORT_DEPTH(5)단계까지, 순환은 한 번만 읽고 끝난다."""
        chain = {"CLAUDE.md": "@d1.md\n", **{f"d{i}.md": f"@d{i + 1}.md\n" for i in range(1, 7)}}
        self.main_files(chain)
        self.assertEqual(R.rule_files(str(self.work), CFG), [f"d{i}.md" for i in range(1, R.IMPORT_DEPTH + 1)])
        self.main_files({"CLAUDE.md": "@a.md\n", "a.md": "@b.md\n", "b.md": "@a.md\n@CLAUDE.md\n"})
        self.assertEqual(R.rule_files(str(self.work), CFG), ["CLAUDE.md", "a.md", "b.md"])

    def test_resource_text_is_code(self):
        res = self.score({"src/main/resources/prompts/analyze.txt": "프롬프트\n"})
        self.assertEqual((res["kind"], res["grade"]), ("code", "orange"))

    def test_sensitive_doc_only_is_not_labelled_modified(self):
        """민감 문서만 고친 PR은 이유·🟠 종류가 '기존 파일 수정'으로 나오지 않는다."""
        self.main_files({"docs/architecture.md": "x\n"})
        res = self.score({"docs/architecture.md": "x\ny\n"}, repo_name="taehyeooo/taeng-agent-manager")
        self.assertEqual((res["kind"], res["score"]), ("sensitive", 60))
        self.assertNotIn("기존 파일 수정", res["reasons"][0][1])
        self.assertEqual(R.orange_type(res, [], set()), "민감 경로(새 파일·문서)")
        code = self.score({"src/auth/login.py": "y\n" + lines(20)})
        self.assertIn("(기존 파일 수정)", code["reasons"][0][1])
        self.assertEqual(R.orange_type(code, [], set()), "민감 경로(기존 파일 수정)")

    def test_small_tested_green_with_test_deletion(self):
        """T20 검증에서 빠진 테스트: small_tested_green이 켜져도 테스트 줄이 줄면 🟢가 아니다."""
        files = [{"path": "src/app.py", "added": 3, "deleted": 1, "new": False},
                 {"path": "tests/test_app.py", "added": 0, "deleted": 20, "new": False}]
        res = R.score_changes(files, {**CFG, "small_tested_green": True})
        self.assertNotEqual(res["grade"], "green")
        self.assertEqual(res["kind"], "code")
        mgr = R.extra_for(CFG, "taehyeooo/taeng-agent-manager")
        files[1]["deleted"] = 60
        self.assertNotEqual(R.score_changes(files, {**CFG, "small_tested_green": True}, mgr)["grade"], "green")


HEAD = "a" * 40


def review_doc(**over):
    doc = {"version": 1, "pr": 5, "head_sha": HEAD, "reviewer": "claude:ctx_abc1",
           "intent": "문서 한 줄을 고친다", "architecture": "변경 없음",
           "assessments": {k: {"grade": "green", "reason": "맞음"} for k in ("intent", "architecture", "tests")},
           "findings": [], "dropped": 0}
    doc.update(over)
    return doc


def finding(severity="낮음", lens="정확성", location="src/app.py:3"):
    return {"severity": severity, "lens": lens, "location": location, "summary": "요약", "scenario": "실패 상황"}


RISK = {"grade": "green", "score": 5, "kind": "docs"}


class ReviewJsonTest(unittest.TestCase):
    """T21 2: review.json 형식 검사와 전체 판정."""

    def test_valid(self):
        no_scenario = {k: v for k, v in finding().items() if k != "scenario"}
        doc = review_doc(findings=[finding(), {**finding(), "verdict": "PLAUSIBLE"}, no_scenario])
        self.assertIs(R.validate_review(doc), doc)

    def test_format_errors_rejected(self):
        long = "x" * 2001
        bad = {
            "빠진 키": {k: v for k, v in review_doc().items() if k != "intent"},
            "알 수 없는 키": review_doc(extra=1),
            "version": review_doc(version=2),
            "pr 문자열": review_doc(pr="5"), "pr bool": review_doc(pr=True), "pr 0": review_doc(pr=0),
            "head 짧음": review_doc(head_sha="a" * 39), "head 대문자": review_doc(head_sha="A" * 40),
            "reviewer 형식": review_doc(reviewer="claude:reviewflow"), "reviewer 모델": review_doc(reviewer="gpt:ctx_1"),
            "intent 빈": review_doc(intent=" "), "intent 길이": review_doc(intent=long),
            "architecture 길이": review_doc(architecture=long),
            "평가 칸": review_doc(assessments={"intent": {"grade": "green", "reason": "x"}}),
            "평가 enum": review_doc(assessments={k: {"grade": "blue", "reason": "x"} for k in ("intent", "architecture", "tests")}),
            "평가 이유 길이": review_doc(assessments={k: {"grade": "green", "reason": "x" * 1001}
                                               for k in ("intent", "architecture", "tests")}),
            "지적 목록 아님": review_doc(findings={}),
            "지적 많음": review_doc(findings=[finding()] * 201),
            "심각도": review_doc(findings=[finding(severity="치명")]), "관점": review_doc(findings=[finding(lens="성능")]),
            "위치 길이": review_doc(findings=[finding(location="x" * 301)]),
            "지적 빠짐": review_doc(findings=[{"severity": "높음", "lens": "보안"}]),
            "내용 길이": review_doc(findings=[{**finding(), "summary": "x" * 1001}]),
            "verdict": review_doc(findings=[{**finding(), "verdict": "REJECTED"}]),
            "dropped": review_doc(dropped=-1), "dropped bool": review_doc(dropped=False),
            "객체 아님": [],
        }
        for name, doc in bad.items():
            with self.subTest(name=name), self.assertRaises(R.ReviewError):
                R.validate_review(doc)

    def test_load_review_file(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "review.json"
            f.write_text(json.dumps(review_doc(), ensure_ascii=False), encoding="utf-8")
            doc, data = R.load_review(f)
            self.assertEqual((doc["pr"], data), (5, f.read_bytes()))
            for text in ("{", "x" * (R.LIMITS["file_bytes"] + 1)):
                f.write_text(text, encoding="utf-8")
                with self.subTest(text=text[:5]), self.assertRaises(R.ReviewError):
                    R.load_review(f)
            with self.assertRaises(R.ReviewError):
                R.load_review(Path(d) / "none.json")

    def test_binding_head_pr_reviewer(self):
        doc = review_doc()
        R.check_binding(doc, HEAD, "PR#5", "claude:ctx_abc1")
        for args, word in (((("b" * 40), "5", "claude:ctx_abc1"), "head_sha"), ((HEAD, "6", "claude:ctx_abc1"), "pr"),
                           ((HEAD, "5", "claude:ctx_other"), "reviewer")):
            with self.subTest(word=word), self.assertRaises(R.ReviewError) as e:
                R.check_binding(doc, *args)
            self.assertIn(word, str(e.exception))

    def test_combine_findings(self):
        """지적 높음 → 🔴(검증 내용), 중간 → 🟠, 낮음 → 영향 없음."""
        for sev, grade, cause in (("높음", "red", "review"), ("중간", "orange", None), ("낮음", "green", None)):
            with self.subTest(sev=sev):
                c = R.combine(RISK, review_doc(findings=[finding(sev)]))
                self.assertEqual((c["grade"], c["red_cause"]), (grade, cause))
                self.assertEqual(c["counts"][sev], 1)

    def test_combine_assessments(self):
        for k in ("intent", "architecture", "tests"):
            for g in ("orange", "red"):
                with self.subTest(k=k, g=g):
                    doc = review_doc()
                    doc["assessments"][k]["grade"] = g
                    self.assertEqual(R.combine(RISK, doc)["grade"], g)

    def test_high_finding_outside_diff_stays_red(self):
        c = R.combine(RISK, review_doc(findings=[finding("높음", location="src/elsewhere/not_in_pr.py:10")]))
        self.assertEqual((c["grade"], c["red_cause"]), ("red", "review"))

    def test_reviewer_cannot_lower_risk(self):
        for risk_grade in ("orange", "red"):
            with self.subTest(risk=risk_grade):
                c = R.combine({**RISK, "grade": risk_grade}, review_doc())
                self.assertEqual(c["grade"], risk_grade)
        c = R.combine({**RISK, "grade": "red"}, review_doc())
        self.assertEqual(c["red_cause"], "risk")  # 위험 점수만으로 🔴 — review=pass, 사람 병합
        c = R.combine({**RISK, "grade": "red"}, review_doc(findings=[finding("높음")]))
        self.assertEqual(c["red_cause"], "review")

    def test_reviewflow_extra_finding_keys_are_ignored(self):
        """T22: reviewflow가 남기는 추가 키(evidence·id·검증 결과 등)는 넣어도 되고 판정에 쓰지 않는다."""
        doc = review_doc(findings=[{**finding("중간"), "id": "F1", "evidence": "코드 줄", "verification": "맞음", "fix": "x"}])
        self.assertIs(R.validate_review(doc), doc)
        self.assertEqual(R.combine(RISK, doc)["grade"], "orange")

    def test_plausible_high_counts_as_high(self):
        c = R.combine(RISK, review_doc(findings=[{**finding("높음"), "verdict": "PLAUSIBLE"}]))
        self.assertEqual((c["grade"], c["red_cause"]), ("red", "review"))

    def test_assessment_only_red_is_review_cause(self):
        """T21 검증에서 빠진 테스트: 지적 없이 평가만 red면 위험 점수가 red여도 원인은 검증 내용(review)."""
        for k in ("intent", "architecture", "tests"):
            with self.subTest(k=k):
                doc = review_doc()
                doc["assessments"][k]["grade"] = "red"
                c = R.combine({**RISK, "grade": "red"}, doc)
                self.assertEqual((c["grade"], c["review_grade"], c["red_cause"]), ("red", "red", "review"))

    def test_security_high(self):
        self.assertTrue(R.security_high(review_doc(findings=[finding("높음", "보안")])))
        self.assertFalse(R.security_high(review_doc(findings=[finding("중간", "보안"), finding("높음", "정확성")])))


class ClassifyTest(unittest.TestCase):
    """지적 2·3·5: 판정 순서(고정 🔴 → 민감 → 설정 → 일반 코드 → 문서·테스트)와 테스트 경로 경계."""
    TABLE = {
        # Claude가 읽는 규칙 파일(CLAUDE.md·.claude/)은 모든 레포에서 민감. AGENTS.md는 CLAUDE.md가 불러올 때만(T21)
        "CLAUDE.md": "sensitive", "web/CLAUDE.md": "sensitive", ".claude/settings.json": "sensitive",
        ".claude/agents/x.md": "sensitive", ".codex/config.toml": "sensitive",
        "AGENTS.md": "docs", "sub/AGENTS.md": "docs", "docs/AGENTS.md": "docs",
        # T21: 고정 🔴에 am/state.py, scripts/check_approvals.py는 민감
        "am/state.py": "pinned", "scripts/check_approvals.py": "sensitive",
        # T21: 실행 중 읽는 리소스 아래 .txt·.md는 코드 (이미지는 그대로 문서)
        "src/main/resources/prompts/analyze.txt": "code", "app/src/main/resources/a.md": "code",
        "src/main/assets/x.txt": "code", "app/src/main/res/raw/terms.txt": "code",
        "src/main/resources/static/logo.png": "docs", "docs/prompts/a.txt": "docs",
        # 의존성 목록은 설정
        "requirements.txt": "config", "requirements-dev.txt": "config", "api/requirements/base.txt": "config",
        "package.json": "config", "web/package-lock.json": "config", "pnpm-lock.yaml": "config", "yarn.lock": "config",
        "pyproject.toml": "config",
        # 수정 2회차 지적 6: 빌드·의존성 파일은 설정 (.txt라도 CMakeLists.txt는 문서가 아님)
        "CMakeLists.txt": "config", "app/src/main/cpp/CMakeLists.txt": "config", "pom.xml": "config", "api/pom.xml": "config",
        "gradle/libs.versions.toml": "config", "go.mod": "config", "Cargo.toml": "config", "crates/x/Cargo.toml": "config",
        # 문서는 실행되지 않는 확장자만 — docs/ 아래 실행 파일·.mdx는 일반 코드
        "docs/build.js": "code", "docs/gen.py": "code", "docs/run.sh": "code", "docs/x.ts": "code", "docs/page.mdx": "code",
        "knowledge-base/tool.py": "code", "docs/guide.md": "docs", "notes.txt": "docs", "img/a.png": "docs",
        # 테스트 경로 경계 — Latest.kt·Contest.java는 테스트가 아님
        "app/src/main/java/a/Latest.kt": "code", "src/Contest.java": "code", "src/attest_x.py": "code", "contest/a.py": "code",
        "lib/a/LatestTest.kt": "docs", "web/FooTests.java": "docs", "pkg/FooTest.java": "docs",
        "web/a.test.ts": "docs", "web/a.spec.tsx": "docs", "pkg/a_test.go": "docs", "tests/helpers.py": "docs",
        "scripts/test_utils.py": "docs", "app/src/test/java/a/Util.kt": "docs", "__tests__/a.js": "docs",
        "src/a.test.ts": "docs", "app/x.spec.tsx": "docs", "app/src/test/java/a/UtilTest.kt": "docs",
        # T20 9: 파일 이름 형태의 테스트는 운영 소스 루트(src/main/, app/, src/)에서는 코드
        "src/main/java/a/ABTest.java": "code", "app/src/main/java/a/LatestTest.kt": "code", "app/test_mode.py": "code",
        "src/FooTests.java": "code", "src/FooTest.java": "code", "src/test_utils.py": "code", "src/pkg/x_test.go": "code",
        # T20 13: 의존성 목록 .txt는 설정
        "dev-requirements.txt": "config", "api/requirements-lock.txt": "config", "constraints.txt": "config",
        "constraints-dev.txt": "config",
        # T20 10·14: 검증 판정 코드와 서비스 레포 점수 코드 복사본(어디에 있든)은 고정 🔴
        "am/verification.py": "pinned", ".github/review/review_risk.py": "pinned", "tools/review_risk.py": "pinned",
        # T20 1: 실행되지 않는 문서는 민감 단어가 있어도 민감이 아님 — 에이전트 규칙 파일만 예외
        "docs/deploy.md": "docs", "docs/memory-diet/00-baseline/auth-token.png": "docs", "notes/login.txt": "docs",
        "docs/deploy.sh": "sensitive", "docs/memory-diet/seed.sql": "code", "db/supabase/x.sql": "sensitive",
        "test/fixtures.js": "docs", "app/src/androidTest/java/a/Ui.kt": "docs", "pkg/tests/test_a.py": "docs",
        # 수정 2회차 지적 3: 테스트는 테스트 소스 루트와 파일 이름 형태만 — 운영 코드 속 test/ 폴더는 일반 코드
        "src/main/java/a/test/DebugController.java": "code", "pages/api/test/dump.ts": "code", "lib/test/helper.js": "code",
        "pkg/tests/helpers.py": "code", "web/__tests__/a.js": "code", "src/TestFoo.java": "code",
        # config/ 아래라도 민감 단어가 들면 민감(설정보다 먼저)
        "config/SecurityConfig.kt": "sensitive", "src/main/java/a/config/SecurityConfig.java": "sensitive",
        "config/site.ts": "config", "src/main/resources/application.yml": "config",
        # 민감이 문서·테스트보다 먼저
        "src/test/java/a/AuthServiceTest.kt": "sensitive",
        # 고정 🔴가 가장 먼저
        "am/guard.py": "pinned", ".github/workflows/x.yml": "pinned", "config/review.json": "pinned",
    }

    def test_table(self):
        for path, kind in self.TABLE.items():
            with self.subTest(path=path):
                self.assertEqual(R.classify(path, CFG), kind)

    def test_repo_settings_only_add(self):
        """레포 설정은 더하기만 — 설정 경로로 민감을 내릴 수 없고, 고정 🔴·민감을 더할 수 있다."""
        lower = {"config_paths": ["auth", "claude\\.md$"], "sensitive_paths": [], "pinned_paths": []}
        self.assertEqual(R.classify("src/auth/login.py", CFG, lower), "sensitive")
        self.assertEqual(R.classify("CLAUDE.md", CFG, lower), "sensitive")
        add = {"pinned_paths": ["^infra/"], "sensitive_paths": ["^src/admin/"], "config_paths": ["\\.md$"]}
        self.assertEqual(R.classify("infra/main.tf", CFG, add), "pinned")
        self.assertEqual(R.classify("src/admin/users.py", CFG, add), "sensitive")
        self.assertEqual(R.classify("README.md", CFG, add), "config")


class ConfigHomeTest(unittest.TestCase):
    """지적 6: 공통 기본값은 작업 트리가 아니라 가드 위치 레포의 origin/main(없으면 HEAD)에서 읽는다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pointer = Path(self.tmp.name) / "pointer"

    def use(self, home):
        self.pointer.write_text(str(home), encoding="utf-8")
        p = patch.object(R, "HOME_POINTER", self.pointer)
        p.start()
        self.addCleanup(p.stop)

    def test_origin_main_then_head_never_the_working_file(self):
        base = Path(self.tmp.name)
        origin = base / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True, capture_output=True)
        home = make_home(base / "home", json.dumps({"version": "main", "observation_count": 3}))
        git(home, "remote", "add", "origin", str(origin))
        git(home, "push", "-q", "-u", "origin", "main")
        self.use(home)
        (home / "config" / "review.json").write_text(json.dumps({"version": "weak"}), encoding="utf-8")  # 작업 트리만 바꿈
        self.assertEqual(R.load_config()["version"], "main")
        git(home, "checkout", "-q", "-b", "feat/weak")  # 작업 브랜치에 약한 설정을 커밋해도 origin/main 그대로
        git(home, "commit", "-q", "-am", "weak")
        self.assertEqual(R.load_config()["version"], "main")
        git(home, "remote", "remove", "origin")  # origin/main이 없으면 HEAD
        self.assertEqual(R.load_config()["version"], "weak")

    def test_pointer_missing_falls_back_to_this_package(self):
        self.pointer = Path(self.tmp.name) / "none"
        p = patch.object(R, "HOME_POINTER", self.pointer)
        p.start()
        self.addCleanup(p.stop)
        self.assertEqual(R.guard_home(), S.ROOT)
        self.assertIn("pinned_paths", R.load_config())


class CalibrateTest(RepoCase):
    def test_recent_merges_and_tables(self):
        for name, files in (("feat/docs", {"docs/a.md": "x\n"}), ("feat/cfg", {"Dockerfile": "FROM x\n"}),
                            ("feat/pin", {".github/workflows/ci.yml": "on: push\n"})):
            self.branch(name, files)
            git(self.work, "merge", "-q", "--no-ff", name, "-m", f"Merge pull request from {name}")
        write(self.work, "src/app.py", "squash\n" + lines(20))
        self.commit("feat: 스쿼시 병합 (#7)")
        write(self.work, "notes.txt", "direct\n")
        self.commit("chore: 직접 커밋")  # PR이 아닌 커밋은 세지 않는다
        git(self.work, "push", "-q", "origin", "main")
        cal = R.calibrate(str(self.work), last=40)
        kinds = [r["result"]["kind"] for r in cal["rows"]]
        self.assertEqual(kinds, ["code", "pinned", "config", "docs"])
        s = R.summary(cal)
        self.assertEqual((s["n"], s["green"], s["orange"], s["red"], s["pinned"]), (4, 1, 2, 1, 1))
        self.assertEqual(s["red_ratio"], 0.0)  # 고정 🔴 제외
        table = R.calibrate_tables(cal)
        for part in ("표 1", "표 2", "표 3", "| 설정 | 1 |"):
            self.assertIn(part, table)
        self.assertEqual(len(R.calibrate(str(self.work), last=2)["rows"]), 2)
        # 보정 표만을 위한 기본값(병합 전 작업 폴더의 설정 미리 보기) — score()에는 이 길이 없다
        weak = {**CFG, "pinned_paths": []}
        self.assertEqual([r["result"]["kind"] for r in R.calibrate(str(self.work), cfg=weak)["rows"]][1], "code")
        self.assertNotIn("cfg", R.score.__code__.co_varnames[:R.score.__code__.co_argcount])
        self.assertIn("small_tested_green 꺼짐", table)


BAD_BRANCHES = {
    "빈 이름": "", "-로 시작": "-x", "옵션 모양": "--upload-pack=x", "..": "a..b", "콜론": "a:b", "^": "a^b",
    "~": "a~1", "?": "a?b", "*": "a*b", "[": "a[b", "\\": "a\\b", "공백": "a b", "탭": "a\tb", "줄바꿈": "a\nb",
    "제어 문자": "a\x01b", "DEL": "a\x7fb", "@{": "a@{1}", ".lock 끝": "feat/a.lock", "가운데 .lock 마디": "a.lock/b","/로 시작": "/feat",
    "/로 끝": "feat/", "//": "feat//a", ".로 시작하는 마디": "feat/.a", ".로 끝": "feat.", "@ 하나": "@",
    "따옴표": "a'b", "세미콜론": "a;b", "달러": "a$b",
}


class BranchNameTest(unittest.TestCase):
    """T24: git이 받는 브랜치 이름 중 refspec·셸에 안전한 것 — trova-backend의 `타입/#이슈-설명` 형식."""

    def test_allows_issue_style_names(self):
        for name in ("chore/#631-review-risk", "feat/#12-a_b.c", "fix/a+b", "user@host/x", "feat/a", "main", "a.b/c-d"):
            with self.subTest(name=name):
                self.assertTrue(R.valid_branch(name), name)

    def test_rejects_unsafe_names(self):
        for why, name in BAD_BRANCHES.items():
            with self.subTest(why):
                self.assertFalse(R.valid_branch(name), repr(name))
        for bad in (None, 7, ["a"]):
            self.assertFalse(R.valid_branch(bad))

    def test_allowed_names_match_git_and_refspec(self):
        """허용한 이름은 git check-ref-format --branch도 받고, fetch refspec에 넣어도 +·:·*로 쪼개지지 않는다."""
        for name in ("chore/#631-review-risk", "fix/a+b", "user@host/x"):
            with self.subTest(name=name):
                r = subprocess.run(["git", "check-ref-format", "--branch", name], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
                spec = f"+refs/heads/{name}:refs/remotes/origin/{name}"
                src, sep, dst = spec[1:].partition(":")
                self.assertEqual((src, sep, dst), (f"refs/heads/{name}", ":", f"refs/remotes/origin/{name}"))
                self.assertNotIn("*", spec)
                self.assertEqual(spec.count(":"), 1)

    def test_git_rejected_names_are_rejected(self):
        """git이 거부하는 이름은 우리도 거부한다(같은 판단 + refspec 금지 문자)."""
        for why, name in BAD_BRANCHES.items():
            if not name or "\x00" in name:
                continue
            with self.subTest(why):
                r = subprocess.run(["git", "check-ref-format", "--branch", name], capture_output=True, text=True)
                if r.returncode:
                    self.assertFalse(R.valid_branch(name))

    def test_fetch_main_rejects_before_git(self):
        with patch.object(R, "_git") as g:
            for why, name in BAD_BRANCHES.items():
                if not name:
                    continue
                with self.subTest(why), self.assertRaises(R.ReviewError):
                    R.fetch_main("/nowhere", name)
            g.assert_not_called()
            R.fetch_main("/nowhere", "chore/#631-review-risk")
        g.assert_called_once_with("/nowhere", "fetch", "--quiet", "--no-tags", "origin",
                                  "+refs/heads/main:refs/remotes/origin/main",
                                  "+refs/heads/chore/#631-review-risk:refs/remotes/origin/chore/#631-review-risk")


class IssueBranchScoreTest(RepoCase):
    def test_score_with_hash_branch(self):
        """막힘 재현: `chore/#631-review-risk` 브랜치를 실제 git fetch로 가져와 점수를 매긴다."""
        res = R.score(str(self.work), self.branch("chore/#631-review-risk", {"docs/a.md": "x\n"}))
        self.assertEqual(res["head_sha"], git(self.work, "rev-parse", "origin/chore/#631-review-risk"))
        self.assertEqual(R.branch_heads(str(self.work), "chore/#631-review-risk"), {res["head_sha"]})
        self.assertEqual(R.branch_heads(str(self.work), "a:b"), set())


class VerdictStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.p = S.new_project("app", "app", "x", self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_verdict_record_keeps_source_and_time(self):
        S.add_task(self.p, "x", "codex", root=self.root)
        v = R.verdict_record({"version": "1", "score": 5, "grade": "green", "alt_grade": "green", "reasons": [[5, "문서"]],
                              "pinned": False, "kind": "docs", "base_sha": "a", "head_sha": "b", "files": 1, "lines": 1})
        S.record_verdict(self.p, "T1", v)
        t = self.p["tasks"][0]
        self.assertEqual((t["review_verdict"]["source"], t["review_verdict"]["head_sha"]), ("risk-only", "b"))
        self.assertTrue(t["review_verdict"]["at"])

    def test_reviewer_check(self):
        t = S.add_task(self.p, "x", "codex", root=self.root)
        S.check_reviewer(t, "claude:reviewflow", self.root)
        for bad in ("codex:review", "claude:manager", "claude:매니저", "someone"):
            with self.subTest(by=bad), self.assertRaises(S.StateError):
                S.check_reviewer(t, bad, self.root)

    def test_reviewer_is_not_any_implementer_session(self):
        """T21: 리뷰어 ≠ 구현자 — 에이전트·워커를 바꿨어도 예전 구현 dispatch들과 모두 달라야 한다."""
        S.add_task(self.p, "x", "codex", root=self.root)
        S.update_task(self.p, "T1", root=self.root, dispatch="ctx_aaa1")
        S.update_task(self.p, "T1", root=self.root, agent="claude", dispatch="ctx_bbb2")
        t = self.p["tasks"][0]
        self.assertEqual(S.impl_dispatches(t), {"ctx_aaa1", "ctx_bbb2"})
        for by in ("codex:ctx_aaa1", "codex:ctx_bbb2"):
            with self.subTest(by=by), self.assertRaises(S.StateError):
                S.check_reviewer(t, by, self.root)
        S.check_reviewer(t, "codex:ctx_ccc3", self.root)

    def review_task(self, head="b" * 40, grade="red", cause="review"):
        S.add_task(self.p, "x", "codex", root=self.root)
        t = self.p["tasks"][0]
        t["review_verdict"] = {"version": "1", "source": "review", "grade": grade, "red_cause": cause, "head_sha": head,
                               "score": 5, "kind": "docs", "at": "2026-12-10T10:00"}
        return t

    def risk(self, head, grade="green", version="1"):
        return R.verdict_record({"version": version, "score": 5, "grade": grade, "alt_grade": grade, "reasons": [],
                                 "pinned": False, "kind": "docs", "base_sha": "a", "head_sha": head, "files": 1, "lines": 1})

    def test_worse_risk_on_same_head_supersedes_review_verdict(self):
        """T22 수정 1: 같은 head라도 다시 매긴 위험 등급이 검증 판정보다 나쁘면(main의 규칙·설정이 바뀜) 검증 판정을 무효로 하고
        risk-only 판정을 남긴다(사람 병합). 같거나 좋으면 유지. 판정 규칙 버전이 다르면 무효 — 다시 검증 기록 필요."""
        for old, new, kept in (("green", "green", True), ("orange", "green", True), ("orange", "orange", True),
                               ("green", "orange", False), ("green", "red", False), ("orange", "red", False)):
            with self.subTest(old=old, new=new):
                self.p["tasks"].clear()
                t = self.review_task(grade=old, cause=None)
                S.record_verdict(self.p, "T1", self.risk("b" * 40, grade=new))
                v = t["review_verdict"]
                self.assertEqual(v["source"], "review" if kept else "risk-only")
                if not kept:
                    self.assertEqual((v["grade"], v["superseded_review"]["grade"], v["superseded_review"]["invalid"]),
                                     (new, old, True))
                    self.assertIn("더 나빠", v["superseded_review"]["reason"])
        self.p["tasks"].clear()
        t = self.review_task(grade="green", cause=None)
        S.record_verdict(self.p, "T1", self.risk("b" * 40, version="2"))
        v = t["review_verdict"]
        self.assertEqual((v["source"], v["superseded_review"]["version"]), ("risk-only", "1"))
        self.assertIn("다시 검증", v["superseded_review"]["reason"])

    def test_fix_rounds_count_different_failure_on_same_head(self):
        """T22 수정 7: 같은 head에서 같은 실패 결과를 다시 기록하면 세지 않지만, 실패 결과가 달라지면(tests→security) 센다."""
        S.add_task(self.p, "x", "codex", root=self.root)
        head = "d" * 40
        t = self.p["tasks"][0]
        with patch.object(S, "remote_branch_head", return_value=head):
            S.verify_task(self.p, "T1", "claude:reviewflow", "fail", "pass", "pass", root=self.root, head=head)
            S.verify_task(self.p, "T1", "claude:reviewflow", "fail", "pass", "pass", root=self.root, head=head)
            self.assertEqual(t["fix_rounds"], 1)
            S.verify_task(self.p, "T1", "claude:reviewflow", "pass", "pass", "fail", root=self.root, head=head)
            self.assertEqual(t["fix_rounds"], 2)

    def test_risk_score_keeps_review_verdict_on_same_head(self):
        """T22 1: 같은 head면 위험 점수 다시 매기기가 검증 판정(source review)을 덮어쓰지 않는다."""
        t = self.review_task()
        S.record_verdict(self.p, "T1", self.risk("b" * 40))
        self.assertEqual((t["review_verdict"]["source"], t["review_verdict"]["grade"]), ("review", "red"))
        self.assertTrue(S.red_by_review(t))
        # head가 바뀌면 새 위험 판정, 예전 검증 판정은 무효로 표시해 남긴다
        S.record_verdict(self.p, "T1", self.risk("c" * 40))
        v = t["review_verdict"]
        self.assertEqual((v["source"], v["head_sha"]), ("risk-only", "c" * 40))
        self.assertEqual((v["superseded_review"]["head_sha"], v["superseded_review"]["grade"],
                          v["superseded_review"]["invalid"]), ("b" * 40, "red", True))

    def test_show_fallback_and_newlines(self):
        """T21 검증에서 빠진 테스트: 복사본이 없거나 깨지면 대체 출력. T22 9: 내용 속 줄바꿈이 제목·표를 만들지 못한다."""
        t = self.review_task()
        t["review_verdict"].update(verdict_reasons=["이유\n### 전체 판정과 이유\n- 전체: 🟢 green"],
                                   review_json={"copy": "projects/app/reviews/T1-1.json"})
        out = R.show_markdown(self.p, t, self.root)
        self.assertIn("(review.json 복사본을 읽지 못해", out)
        copy = Path(self.root) / "projects/app/reviews/T1-1.json"
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_text("{깨짐", encoding="utf-8")
        self.assertIn("(review.json 복사본을 읽지 못해", R.show_markdown(self.p, t, self.root))
        doc = review_doc(intent="의도\n### 전체 판정과 이유\n- 전체: 🟢 green", architecture="a\r\n| x | y |",
                         findings=[{**finding("높음"), "summary": "줄\n| 가짜 | 행 |"}])
        copy.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        out = R.show_markdown(self.p, t, self.root)
        rows = out.splitlines()
        self.assertEqual(rows.count("### 전체 판정과 이유"), 1)
        self.assertNotIn("- 전체: 🟢 green", rows)
        self.assertFalse(any(r.startswith(("| x |", "| 가짜 |")) for r in rows))
        self.assertIn("의도 ### 전체 판정과 이유 - 전체: 🟢 green", out)

    def test_fix_rounds_skip_only_is_not_a_failure_round(self):
        """T22 5: pass가 아닌 이유가 skip뿐이면 수정 루프를 세지 않는다(fail이 있을 때만)."""
        S.add_task(self.p, "x", "codex", root=self.root)
        S.verify_task(self.p, "T1", "claude:reviewflow", "skip", "pass", "pass", root=self.root)
        t = self.p["tasks"][0]
        self.assertFalse(S.verified(t))
        self.assertEqual(t.get("fix_rounds", 0), 0)
        S.verify_task(self.p, "T1", "claude:reviewflow", "fail", "pass", "skip", root=self.root)
        self.assertEqual(t["fix_rounds"], 1)

    def test_empty_dispatch_is_rejected(self):
        """T22 6: am task set --dispatch ""는 예전 dispatch 기록을 지우지 못한다."""
        S.add_task(self.p, "x", "codex", root=self.root)
        S.update_task(self.p, "T1", root=self.root, dispatch="ctx_aaa1")
        for empty in ("", "  "):
            with self.subTest(empty=empty), self.assertRaises(S.StateError):
                S.update_task(self.p, "T1", root=self.root, dispatch=empty)
        t = self.p["tasks"][0]
        self.assertEqual(t["dispatch"], "ctx_aaa1")
        with self.assertRaises(S.StateError):
            S.check_reviewer(t, "codex:ctx_aaa1", self.root)


if __name__ == "__main__":
    unittest.main()
