"""보정 표(T20 C): 이 기기의 실제 레포에 지금 작업 폴더의 config/review.json으로 점수를 다시 매겨 표를 stdout에 출력한다.

- 병합 전에 표를 보려고 둔 테스트다 — 작업 폴더의 수정된 am은 가드 때문에 `python -m am`으로 못 돌린다.
- 레포 경로가 없으면(CI·다른 기기) skip. 원격은 바꾸지 않고 읽기만 한다(fetch 없이 로컬 origin/main).
- 단언은 확실한 것만(AGENTS.md를 고친 PR은 🔴). 🔴 비율로는 실패시키지 않는다.
"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from am import review as R  # noqa: E402

CFG = json.loads((Path(__file__).resolve().parent.parent / "config" / "review.json").read_text(encoding="utf-8"))

# (이름, 경로, 보정용 추가 민감 경로) — trova-backend의 admin/은 빼고(사용자 결정 2026-12-10) 관리자 인증·권한은 공통 단어로
REPOS = (
    ("trova-backend", "/Users/gimtaehyeong/orca/trova-backend", [r"(^|/)push/"]),
    ("trova-app", "/Users/gimtaehyeong/Desktop/trova-app", [r"^src/lib/api/"]),
    ("trova-frontend", "/Users/gimtaehyeong/orca/trova-frontend", [r"^src/lib/api/", r"^admin-web/src/app/"]),
    ("taeng-agent-manager", "/Users/gimtaehyeong/orca/taeng-agent-manager", []),
)


def _available(path):
    return Path(path).is_dir() and R.rev(path, "origin/main") is not None


class CalibrationLocalTest(unittest.TestCase):
    def run_repo(self, name, path, sensitive, cfg=CFG):
        if not _available(path):
            self.skipTest(f"{name}: 이 기기에 레포가 없습니다 ({path})")
        cal = R.calibrate(path, 40, repo_name=name, settings={"sensitive_paths": sensitive}, cfg=cfg)
        return cal

    def check(self, name, path, sensitive):
        cal = self.run_repo(name, path, sensitive)
        alt = self.run_repo(name, path, sensitive, cfg={**CFG, "small_tested_green": True})
        s, a = R.summary(cal), R.summary(alt)
        print(f"\n\n{R.calibrate_tables(cal)}\n")
        print(f"대안 기준을 켜면(small_tested_green=true): 🟢{a['green']}/🟠{a['orange']}/🔴{a['red']} "
              f"(🔴 비율 {a['red_ratio'] * 100:.0f}%) — 지금 🟢{s['green']}/🟠{s['orange']}/🔴{s['red']} "
              f"({s['red_ratio'] * 100:.0f}%)")
        print("\n🔴 이유(고정 🔴 제외)")
        for row in cal["rows"]:
            res = row["result"]
            if res["grade"] == "red" and not res["pinned"]:
                why = "; ".join(f"{p:+d} {w}" for p, w in res["reasons"] if p)
                print(f"- {row['sha'][:8]} {res['score']}점 {row['subject'][:50]} — {why[:300]}")
        for row in cal["rows"]:
            files = R.diff_files(path, *self._range(path, row["sha"]))
            if any(Path(f["path"]).name.lower() in ("agents.md", "claude.md") for f in files):
                with self.subTest(sha=row["sha"][:8]):
                    self.assertEqual(row["result"]["grade"], "red", row["subject"])  # AGENTS.md·CLAUDE.md 🔴 유지
        return s

    @staticmethod
    def _range(path, sha):
        for m_sha, _subject, base, head in R.recent_merges(path, 40):
            if m_sha == sha:
                return base, head
        raise AssertionError(sha)

    def test_trova_backend(self):
        self.check(*REPOS[0])

    def test_trova_app(self):
        self.check(*REPOS[1])

    def test_trova_frontend(self):
        self.check(*REPOS[2])

    def test_taeng_agent_manager(self):
        self.check(*REPOS[3])


if __name__ == "__main__":
    unittest.main()
