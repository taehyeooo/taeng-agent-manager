REVIEW_VERSION = "1"  # 서비스 레포 복사본과 맞추는 기준 — 점수 규칙을 바꾸면 올린다
"""리뷰 위험 점수(T19 1단계). 점수는 이 모듈의 score()만 계산한다 — 바깥에서 점수를 넣는 길은 없다.

- 비교 기준은 항상 최신 origin/main: score()는 먼저 `git fetch origin main`을 부른 뒤 origin/main...<브랜치>(merge-base 기준)를 읽는다.
- 레포별 설정(.github/review-risk.json)은 작업 브랜치가 아니라 origin/main에서 읽는다 — 작업자가 자기 PR에서 약하게 고쳐도 효과가 없다.
  레포 설정은 민감·설정 경로를 더할 수만 있고, 고정 🔴·배점은 공통 기본값(config/review.json)만 쓴다.
"""
import json
import re
import subprocess
from pathlib import Path

from . import state as S

REPO_SETTINGS = ".github/review-risk.json"
GRADES = ("green", "orange", "red")
MARK = {"green": "🟢", "orange": "🟠", "red": "🔴"}
KINDS = ("pinned", "sensitive", "config", "code", "code-small-tested", "docs")
EXTRA_KEYS = ("sensitive_paths", "config_paths")  # 레포 설정이 더할 수 있는 것


class ReviewError(S.StateError):
    pass


def config_file(root=None):
    return Path(root or S.ROOT) / "config" / "review.json"


def load_config(root=None):
    f = config_file(root)
    if not f.exists():
        f = config_file()  # --root(테스트 임시 폴더)에 없으면 이 레포의 기본값
    if not f.exists():
        raise ReviewError(f"점수 기본값 파일이 없습니다: {f}")
    return json.loads(f.read_text(encoding="utf-8"))


def _git(repo, *args, check=True):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode:
        raise ReviewError(f"git {' '.join(args[:2])} 실패: {r.stderr.strip()[:200]}")
    return r.stdout if not r.returncode else None


def fetch_main(repo):
    """비교 전에 origin/main을 최신으로."""
    _git(repo, "fetch", "--quiet", "origin", "main")


def rev(repo, name):
    out = _git(repo, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}", check=False)
    return out.strip() if out else None


def branch_heads(repo, branch):
    """작업 브랜치가 지금 가리키는 커밋들(로컬·원격 추적 중 있는 것). 없으면 빈 집합."""
    if not repo or not branch or not Path(repo).is_dir():
        return set()
    return {h for h in (rev(repo, f"refs/heads/{branch}"), rev(repo, f"refs/remotes/origin/{branch}")) if h}


def repo_settings(repo, ref="origin/main"):
    """대상 레포의 .github/review-risk.json — 기준 ref(origin/main)에서만. 없거나 읽지 못하면 {}(공통 기본값만)."""
    out = _git(repo, "show", f"{ref}:{REPO_SETTINGS}", check=False)
    if not out:
        return {}
    try:
        cfg = json.loads(out)
    except ValueError:
        return {}
    if not isinstance(cfg, dict):
        return {}
    return {k: [x for x in cfg.get(k, []) if isinstance(x, str)] for k in EXTRA_KEYS if isinstance(cfg.get(k), list)}


def diff_files(repo, base, head):
    """base...head(merge-base 기준) 변경 → [{path, added, deleted, new}]. 바이너리는 0줄."""
    common = ["--no-renames", "--no-ext-diff", "--no-textconv", "-z", f"{base}...{head}"]
    numstat = _git(repo, "diff", "--numstat", *common) or ""
    added_files = set(filter(None, (_git(repo, "diff", "--name-only", "--diff-filter=A", *common) or "").split("\0")))
    files = []
    for entry in numstat.split("\0"):
        parts = entry.split("\t", 2)
        if len(parts) != 3:
            continue
        a, d, path = parts
        files.append({"path": path, "added": int(a) if a.isdigit() else 0, "deleted": int(d) if d.isdigit() else 0,
                      "new": path in added_files})
    return files


def _merge_extra(*extras):
    out = {k: [] for k in EXTRA_KEYS}
    for e in extras:
        for k in EXTRA_KEYS:
            out[k] += list((e or {}).get(k, []))
    return out


def _match(path, patterns):
    low = path.replace("\\", "/").lower()
    return any(re.search(p, low) for p in patterns)


def is_test(path, cfg):
    return _match(path, cfg["test_paths"])


def classify(path, cfg, extra=None):
    """pinned → 레포 지정 민감 → 문서·테스트·이미지 → 설정 → 민감(동작 코드) → 일반 코드."""
    extra = extra or {}
    if _match(path, cfg["pinned_paths"]):
        return "pinned"
    if _match(path, extra.get("sensitive_paths", [])):
        return "sensitive"
    if _match(path, cfg["docs_paths"]) or is_test(path, cfg):
        return "docs"
    if _match(path, cfg["config_paths"] + extra.get("config_paths", [])):
        return "config"
    if _match(path, cfg["sensitive_paths"]):
        return "sensitive"
    return "code"


def grade_of(score, cfg):
    g = cfg["grades"]
    return "red" if score >= g["red"] else "orange" if score >= g["orange"] else "green"


def score_changes(files, cfg, extra=None):
    """순수 계산: 같은 입력 → 같은 결과. → {score, grade, alt_grade, reasons, pinned, kind, files, lines}"""
    pts = cfg["points"]
    cats = {}
    for f in files:
        cats.setdefault(classify(f["path"], cfg, extra), []).append(f)
    lines = sum(f["added"] + f["deleted"] for f in files)
    tests = [f for f in files if is_test(f["path"], cfg)]
    reasons = []
    if cats.get("pinned"):
        names = ", ".join(sorted(f["path"] for f in cats["pinned"]))
        reasons.append([pts["pinned"], f"고정 🔴 경로: {names}"])
        score = pts["pinned"]
        kind = "pinned"
    else:
        candidates = []
        if cats.get("sensitive"):
            modified = any(not f["new"] for f in cats["sensitive"])
            candidates.append(("sensitive", pts["sensitive"] + (pts["sensitive_modified"] if modified else 0),
                               "민감 경로" + (" (기존 파일 수정)" if modified else "") + ": " +
                               ", ".join(sorted(f["path"] for f in cats["sensitive"]))))
        if cats.get("config"):
            candidates.append(("config", pts["config"], "설정 파일: " + ", ".join(sorted(f["path"] for f in cats["config"]))))
        if cats.get("code"):
            modified = any(not f["new"] for f in cats["code"])
            candidates.append(("code", pts["code"] + (pts["code_modified"] if modified else 0),
                               "일반 코드" + (" (기존 파일 수정)" if modified else "")))
        if cats.get("docs") or not files:
            candidates.append(("docs", pts["docs"], "문서·테스트·이미지만" if files else "변경 없음"))
        kind, score, why = max(candidates, key=lambda c: c[1])
        reasons.append([score, why])
        reasons += [[0, f"(참고) {w}"] for k, _s, w in candidates if k != kind and k != "docs"]
        if lines > pts["big_lines_over"]:
            score += pts["big_lines"]
            reasons.append([pts["big_lines"], f"큰 변경: {lines}줄 > {pts['big_lines_over']}줄"])
        if len(files) > pts["many_files_over"]:
            score += pts["many_files"]
            reasons.append([pts["many_files"], f"파일 많음: {len(files)}개 > {pts['many_files_over']}개"])
        t_add, t_del = sum(f["added"] for f in tests), sum(f["deleted"] for f in tests)
        if t_del > t_add and t_del > pts["test_deleted_over"]:
            score += pts["test_deleted"]
            reasons.append([pts["test_deleted"], f"테스트 줄 감소: -{t_del} +{t_add}"])
    grade = grade_of(score, cfg)
    alt_grade = grade
    # 비교용 대안 기준: 민감·설정이 아니고, 변경이 작고, 테스트가 함께 바뀐 일반 코드는 🟢
    if kind == "code" and tests and lines <= cfg["alternative"]["max_lines"]:
        kind, alt_grade = "code-small-tested", "green"
    return {"version": REVIEW_VERSION, "score": score, "grade": grade, "alt_grade": alt_grade,
            "reasons": reasons, "pinned": kind == "pinned", "kind": kind, "files": len(files), "lines": lines}


def extra_for(cfg, repo_name=None, repo_cfg=None, settings=None):
    """공통 기본값의 레포 이름별 추가(매니저 레포 자신) + 대상 레포 origin/main의 설정 + 보정용 인수."""
    named = cfg.get("repos", {}).get((repo_name or "").split("/")[-1].lower(), {})
    return _merge_extra(named, repo_cfg, settings)


def score(repo, branch, root=None, repo_name=None):
    """origin/main을 최신으로 맞춘 뒤 origin/main...<branch>를 점수로. 바깥에서 점수를 넣는 인수는 없다."""
    if not repo or not Path(repo).is_dir():
        raise ReviewError(f"로컬 레포가 없습니다: {repo}")
    if not branch:
        raise ReviewError("작업 브랜치가 기록되지 않았습니다 — am task set --branch")
    cfg = load_config(root)
    fetch_main(repo)
    head = rev(repo, f"refs/heads/{branch}") or rev(repo, f"refs/remotes/origin/{branch}")
    if not head:
        raise ReviewError(f"브랜치를 찾지 못했습니다: {branch}")
    base = (_git(repo, "merge-base", "origin/main", head) or "").strip()
    res = score_changes(diff_files(repo, "origin/main", head), cfg, extra_for(cfg, repo_name, repo_settings(repo)))
    res.update(base_sha=base, head_sha=head)
    return res


def verdict_record(res):
    """작업에 남길 판정(review_verdict). source: risk-only — 2단계(review.json) 전까지는 위험 점수만."""
    keep = ("version", "score", "grade", "alt_grade", "reasons", "pinned", "kind", "base_sha", "head_sha", "files", "lines")
    return {**{k: res[k] for k in keep if k in res}, "at": S.now(), "source": "risk-only"}


# ---- 보정: main의 최근 병합에 점수를 다시 매긴다 (읽기만, fetch하지 않음) ----

def _main_ref(repo):
    return "origin/main" if rev(repo, "origin/main") else "main"


def recent_merges(repo, last=40, ref=None):
    """first-parent 기준 최근 병합 N건: 병합 커밋(M^1...M^2)과 스쿼시 병합 커밋(제목에 (#n), C^...C). → [(sha, 제목, base, head)]"""
    ref = ref or _main_ref(repo)
    out = _git(repo, "log", "--first-parent", "--format=%H%x00%P%x00%s", ref) or ""
    rows = []
    for line in out.splitlines():
        sha, parents, subject = (line.split("\0") + ["", ""])[:3]
        ps = parents.split()
        if len(ps) == 2:
            rows.append((sha, subject, ps[0], ps[1]))
        elif len(ps) == 1 and re.search(r"\(#\d+\)\s*$", subject):
            rows.append((sha, subject, ps[0], sha))
        if len(rows) >= last:
            break
    return rows


def _sensitive_dirs(repo, ref, cfg, extra):
    """기준 ref에서 민감 경로 파일이 있는 폴더들 — '민감 경로 근처'(같은 폴더) 판정용."""
    names = (_git(repo, "ls-tree", "-r", "--name-only", "-z", ref, check=False) or "").split("\0")
    return {str(Path(n).parent) for n in names if n and classify(n, cfg, extra) == "sensitive"}


def orange_type(res, files, near_dirs):
    if res["kind"] == "config":
        return "설정"
    if res["kind"] == "sensitive":
        return "민감 경로(새 파일)"
    if res["kind"] == "docs":
        return "큰 변경 가산(문서·테스트)"
    if any(str(Path(f["path"]).parent) in near_dirs for f in files):
        return "민감 경로 근처(일반 코드)"
    if any(r[1].startswith(("큰 변경", "파일 많음", "테스트 줄")) for r in res["reasons"]):
        return "일반 코드(큰 변경 가산)"
    return "일반 코드"


def calibrate(repo, last=40, root=None, repo_name=None, settings=None):
    """→ {name, ref, rows:[{sha, subject, result, orange_type}]}"""
    if not repo or not Path(repo).is_dir():
        raise ReviewError(f"로컬 레포가 없습니다: {repo}")
    cfg = load_config(root)
    ref = _main_ref(repo)
    extra = extra_for(cfg, repo_name, repo_settings(repo, ref), settings)
    near = _sensitive_dirs(repo, ref, cfg, extra)
    rows = []
    for sha, subject, base, head in recent_merges(repo, last, ref):
        files = diff_files(repo, base, head)
        res = score_changes(files, cfg, extra)
        rows.append({"sha": sha, "subject": subject, "result": res,
                     "orange_type": orange_type(res, files, near) if res["grade"] == "orange" else None})
    return {"name": repo_name or Path(repo).name, "ref": ref, "rows": rows}


def summary(cal):
    rows = cal["rows"]
    count = lambda key, g: sum(r["result"][key] == g for r in rows)  # noqa: E731
    pinned = sum(r["result"]["pinned"] for r in rows)
    red_np = sum(r["result"]["grade"] == "red" and not r["result"]["pinned"] for r in rows)
    base_n = len(rows) - pinned
    return {"n": len(rows), "green": count("grade", "green"), "orange": count("grade", "orange"), "red": count("grade", "red"),
            "pinned": pinned, "red_ratio": (red_np / base_n) if base_n else 0.0,
            "alt_green": count("alt_grade", "green"), "alt_orange": count("alt_grade", "orange"), "alt_red": count("alt_grade", "red"),
            "orange_types": _tally(r["orange_type"] for r in rows if r["orange_type"])}


def _tally(items):
    out = {}
    for i in items:
        out[i] = out.get(i, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def calibrate_tables(cal):
    s = summary(cal)
    pct = f"{s['red_ratio'] * 100:.0f}%"
    L = [f"### {cal['name']} — 최근 병합 {s['n']}건 ({cal['ref']})", "",
         "표 1 — 지금 기준", "| 레포 | 표본 | 🟢 | 🟠 | 🔴 | 🔴 비율(고정 🔴 제외) | 고정 🔴 |", "|---|---|---|---|---|---|---|",
         f"| {cal['name']} | {s['n']} | {s['green']} | {s['orange']} | {s['red']} | {pct} | {s['pinned']} |", "",
         "표 2 — 🟠 종류별", "| 종류 | 건수 |", "|---|---|"]
    L += [f"| {k} | {v} |" for k, v in s["orange_types"].items()] or ["| (🟠 없음) | 0 |"]
    L += ["", "표 3 — 대안 기준(민감·설정 아님, 50줄 이하, 테스트 함께 → 🟢)", "| 기준 | 🟢 | 🟠 | 🔴 |", "|---|---|---|---|",
          f"| 지금 | {s['green']} | {s['orange']} | {s['red']} |", f"| 대안 | {s['alt_green']} | {s['alt_orange']} | {s['alt_red']} |", "",
          "| 병합 | 제목 | 신호 | 점수 | 종류 | 대안 |", "|---|---|---|---|---|---|"]
    for r in cal["rows"]:
        res = r["result"]
        L.append(f"| {r['sha'][:8]} | {r['subject'][:60].replace('|', '/')} | {MARK[res['grade']]} | {res['score']} | "
                 f"{res['kind']} | {MARK[res['alt_grade']]} |")
    return "\n".join(L)
