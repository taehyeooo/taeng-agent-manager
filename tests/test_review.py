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

CFG = R.load_config()  # 이 레포의 config/review.json (공통 기본값)


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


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
        self.assertEqual((mod_sens["score"], mod_sens["grade"], mod_sens["kind"]), (70, "red", "sensitive"))
        # 민감 단어가 있어도 테스트·문서는 동작 코드가 아니다
        self.assertEqual(self.score({"tests/test_auth_token.py": "x\n"})["kind"], "docs")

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
        self.assertEqual(R.repo_settings(str(self.work)), {"sensitive_paths": ["^lib/"]})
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
        with patch.object(R, "fetch_main", side_effect=lambda repo: (calls.append(repo), (_ for _ in ()).throw(R.ReviewError("x")))):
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
        self.assertEqual((sens["kind"], sens["alt_grade"]), ("sensitive", "red"))

    def test_manager_repo_extra_sensitive_paths(self):
        for rel in ("am/state.py", "am/cli.py", "config/agents.json", ".claude/settings.json", "AGENTS.md", "CLAUDE.md"):
            with self.subTest(rel=rel):
                res = self.score({rel: "x\n"}, repo_name="taehyeooo/taeng-agent-manager")
                self.assertEqual(res["kind"], "sensitive")
        self.assertEqual(self.score({"AGENTS.md": "x\n"}, repo_name="me/trova-app")["kind"], "docs")

    def test_missing_branch_or_repo_is_an_error(self):
        with self.assertRaises(R.ReviewError):
            R.score(str(self.work), "feat/nope")
        with self.assertRaises(R.ReviewError):
            R.score(str(self.work), None)
        with self.assertRaises(R.ReviewError):
            R.score(str(Path(self.tmp.name) / "none"), "main")

    def test_version_first_line(self):
        first = Path(R.__file__).read_text(encoding="utf-8").splitlines()[0]
        self.assertEqual(first.split("#")[0].strip(), 'REVIEW_VERSION = "1"')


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


if __name__ == "__main__":
    unittest.main()
