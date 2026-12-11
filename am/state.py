"""Project state: one JSON file per project under projects/<slug>/project.json (git-tracked,
so any laptop that clones this repo sees the same state). Machine-specific paths live in
.am/local.json (git-ignored)."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PHASES = ["planning", "spec_ready", "repo_ready", "developing", "done", "paused"]
# Moving INTO a phase requires this approval gate to be recorded first.
PHASE_GATES = {"spec_ready": "spec", "repo_ready": "repo_create"}
# Gates the agent must get the user's OK for (AGENTS.md "승인 규칙"). `ref` narrows a gate
# to one instance, e.g. merge_main ref=PR#3.
# 값은 사용자에게 그대로 보여 줄 쉬운 말 (개발 용어 없이)
GATES = {
    "spec": "기획 내용(무엇을 만들고 어떤 규칙으로 할지) 확정하기",
    "repo_create": "GitHub에 새 저장소 만들기 (또는 공개/비공개 바꾸기)",
    "merge_main": "작업한 코드를 완성본(main)에 합치기",
    "push": "내 PC의 코드를 GitHub에 올리기",
    "deploy": "서비스를 실제로 배포하기 (사용자에게 공개)",
    "destructive_delete": "파일·작업 기록을 지우기 (되살리기 어려움)",
    "db_change": "데이터베이스의 구조나 데이터 바꾸기",
    "credentials": "비밀번호·API 키 같은 비밀값 읽기",
    "system_permission": "이 PC 전체 설정 바꾸기 / 프로그램을 PC 전체에 설치하기",
    "paid_service": "돈이 드는 서비스 쓰기",
    "architecture_policy": "프로젝트의 큰 규칙·구조 결정 바꾸기",
}
VERIFY_KEYS = ["tests", "review", "security"]  # 검증 에이전트가 채우는 칸 — 모두 pass여야 review/done
MAX_FIX_ROUNDS = 3  # 수정 루프 한도(에이전트 교체 포함) — 넘으면 사용자에게 보고(T21)
AGENTS = ["claude", "codex"]
TASK_STATUSES = ["todo", "dispatched", "review", "done", "failed", "blocked"]
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,38}$")


class StateError(Exception):
    pass


def now():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def projects_dir(root=None):
    return Path(root or ROOT) / "projects"


def project_file(slug, root=None):
    return projects_dir(root) / slug / "project.json"


def load(slug, root=None):
    f = project_file(slug, root)
    if not f.exists():
        raise StateError(f"프로젝트가 없습니다: {slug}")
    return json.loads(f.read_text(encoding="utf-8"))


def save(p, root=None):
    f = project_file(p["slug"], root)
    f.parent.mkdir(parents=True, exist_ok=True)
    p["updated_at"] = now()
    f.write_text(json.dumps(p, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def all_projects(root=None):
    d = projects_dir(root)
    if not d.exists():
        return []
    return [json.loads(f.read_text(encoding="utf-8")) for f in sorted(d.glob("*/project.json"))]


def event(p, text):
    p.setdefault("history", []).append({"at": now(), "event": text})


def new_project(slug, name, idea, root=None):
    if not SLUG_RE.match(slug):
        raise StateError("slug는 소문자·숫자·하이픈 2~39자 (GitHub 레포 이름으로 씀)")
    if project_file(slug, root).exists():
        raise StateError(f"이미 있는 프로젝트: {slug}")
    p = {
        "slug": slug, "name": name, "idea": idea, "phase": "planning",
        "repo": None, "test_cmd": None,
        "approvals": [], "tasks": [], "history": [], "created_at": now(),
    }
    event(p, "프로젝트 생성 (planning)")
    save(p, root)
    return p


WORK_BRANCHES = "work-branches"  # push 승인 ref: main/master가 아닌 작업 브랜치 전부 (main은 절대 포함 안 됨)


def _ref_covers(approved, ref, gate):
    if approved is None or approved == ref:
        return True
    # 사용자 승인 2026-11-10: "작업 브랜치 올리기는 묻지 않고" — 브랜치 이름이 분명하고 main이 아닐 때만
    return (approved == WORK_BRANCHES and gate == "push" and ref is not None
            and re.fullmatch(r"[\w./-]+", ref) is not None and ref not in ("main", "master"))


def has_approval(p, gate, ref=None, root=None, head=None):
    """An approval without ref covers every instance of the gate; one with ref covers only that ref.
    An action whose target is unknown (ref=None) needs a ref-less (blanket) approval.
    ref "work-branches" (push only) covers every branch except main/master — never API changes or unknown targets.
    Approvals recorded under auto_gates ("auto": true) are only a log: while the gate is listed it passes anyway
    (allow_gate), and once the user takes it out of config/guard.json they must not keep approving it.
    merge_main 승인에 그때의 판정 head가 적혀 있으면 지금도 그 head일 때만 쓴다(승인 뒤 커밋이 더해지면 무효).
    head: 병합 명령이 고정한 커밋(--match-head-commit) — 주면 승인 head와도 같아야 한다."""
    return any(a["gate"] == gate and not a.get("auto") and _ref_covers(a.get("ref"), ref, gate)
               and (gate != "merge_main" or _merge_approval_current(p, a, ref, root, head)) for a in p["approvals"])


def _merge_approval_current(p, a, ref, root=None, head=None):
    approved = a.get("head")
    if not approved:
        return True  # 판정이 없던 때(T19 이전 등)의 승인 — 지금처럼
    if head and head != approved:
        return False
    t = task_for_pr(p, ref or a.get("ref"))
    if not t or (t.get("review_verdict") or {}).get("head_sha") != approved:
        return False  # 승인 뒤 다시 판정했다(커밋이 바뀜)
    from . import review
    heads = review.branch_heads(local_path(p, root), t.get("branch"))
    return not heads or heads == {approved}  # 브랜치가 지워졌으면(병합 뒤 정리) 판정 head로만 본다


def approve(p, gate, ref=None, note="", auto=False, head=None):
    """head: merge_main 승인일 때 그때의 판정 head 커밋 — 승인 뒤 head가 바뀌면 그 승인은 쓰지 않는다."""
    if gate not in GATES:
        raise StateError(f"알 수 없는 승인 항목: {gate} (가능: {', '.join(GATES)})")
    rec = {"gate": gate, "ref": ref, "note": note, "at": now()}
    if auto:
        rec["auto"] = True
    if head:
        rec["head"] = head
    p["approvals"].append(rec)
    event(p, f"승인 기록: {gate}" + (f" ({ref})" if ref else "") + (" — auto_gates" if auto else ""))


# ---- 사용자 전용 가드 설정: ~/.config/agent-manager/guard.json (레포 밖, 기기마다 사용자가 직접 만든다) ----
# {"auto_gates": ["push", "merge_main", ...], "opaque": "allow"|"ask"}
# auto_gates → 그 승인 항목은 묻지 않고 진행하고 기록만 남긴다. 파일·키가 없으면 지금처럼 전부 묻는다.
# 레포 밖에 두는 이유: 레포 안 파일은 git reset·checkout·stash·merge 등 끝없는 간접 경로로 되돌릴 수 있다.
# 레포 밖 파일은 git이 건드리지 못하고, 직접 쓰기·삭제·이동은 가드가 확인(Claude)·차단(Codex)한다.
# 레포 안 config/guard.json은 하위 호환으로 opaque만 읽는다(auto_gates는 무시하고 경고).
AUTO_NOTE = "auto_gates 사용자 설정"
USER_GUARD_FILE = Path.home() / ".config" / "agent-manager" / "guard.json"  # 테스트는 이 값을 임시 경로로 바꾼다
USER_GUARD_LABEL = "~/.config/agent-manager/guard.json"


def guard_config_file(root=None):
    """레포 안 config/guard.json (하위 호환: opaque만)."""
    return Path(root or ROOT) / "config" / "guard.json"


def user_guard_file():
    return Path(USER_GUARD_FILE)


def _read_config(f, label):
    """→ (dict or None, warnings). None when the file is missing or unusable."""
    if not f.exists():
        return None, []
    try:
        cfg = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, [f"{label}을 읽지 못해 무시합니다(전부 묻기): {type(e).__name__}"]
    if not isinstance(cfg, dict):
        return None, [f"{label}은 JSON 객체여야 합니다 — 무시합니다(전부 묻기)"]
    return cfg, []


def guard_setting(key, root=None):
    """사용자 설정(레포 밖)을 먼저, 없으면 레포 안 config/guard.json(하위 호환). auto_gates는 쓰지 않는다.
    → (value or None, broken) — broken: 값을 찾을 파일이 있었지만 읽지 못함."""
    for f, label in ((user_guard_file(), USER_GUARD_LABEL), (guard_config_file(root), "config/guard.json")):
        cfg, warnings = _read_config(f, label)
        if warnings:
            return None, True
        if cfg is not None and key in cfg:
            return cfg[key], False
    return None, False


def auto_gates(root=None):
    """→ (set of gate names that run without asking, warnings). Only the user's file outside the repo counts;
    anything unreadable falls back to 'ask for all'."""
    warnings = []
    repo_cfg, _ = _read_config(guard_config_file(root), "config/guard.json")
    if repo_cfg is not None and "auto_gates" in repo_cfg:
        warnings.append(f"config/guard.json(레포 안)의 auto_gates는 무시합니다 — {USER_GUARD_LABEL}에 두세요")
    cfg, bad = _read_config(user_guard_file(), USER_GUARD_LABEL)
    warnings += bad
    if cfg is None:
        return set(), warnings
    names = cfg.get("auto_gates", [])
    if not isinstance(names, list):
        return set(), warnings + [f"{USER_GUARD_LABEL}의 auto_gates는 목록이어야 합니다 — 무시합니다(전부 묻기)"]
    gates = set()
    for n in names:
        if isinstance(n, str) and n in GATES:
            gates.add(n)
        else:
            warnings.append(f"{USER_GUARD_LABEL} auto_gates의 알 수 없는 이름 무시: {n!r} (가능: {', '.join(GATES)})")
    return gates, warnings


def auto_approve(p, gate, ref=None):
    """Record that a gated action ran without asking because the user listed the gate in auto_gates.
    merge_main은 그때의 판정 head 커밋도 남긴다(병합 뒤 브랜치가 지워져도 done 검사가 같은 판정임을 알 수 있게)."""
    head = None
    if gate == "merge_main":
        head = ((task_for_pr(p, ref) or {}).get("review_verdict") or {}).get("head_sha")
    if not any(a["gate"] == gate and a.get("auto") and a.get("ref") == ref and a.get("head") == head for a in p["approvals"]):
        rec = {"gate": gate, "ref": ref, "note": AUTO_NOTE, "at": now(), "auto": True}
        if head:
            rec["head"] = head
        p["approvals"].append(rec)
    event(p, f"자동 승인 실행: {gate}" + (f"({ref})" if ref else ""))


def gate_auto_ok(p, gate, ref=None, root=None):
    """묻지 않고 진행해도 되는가 — auto_gates에 있고, merge_main이면 merge_auto_ok까지."""
    if gate == "merge_main":
        return merge_auto_ok(p, ref, root)
    return gate in auto_gates(root)[0]


def allow_gate(p, gate, ref=None, root=None):
    """has_approval, or the gate may run without asking (then the automatic approval is recorded)."""
    if has_approval(p, gate, ref):
        return True
    if gate_auto_ok(p, gate, ref, root):
        auto_approve(p, gate, ref)
        return True
    return False


# ---- 리뷰 위험 판정(review_verdict)과 자동 병합 (T19) ----
# 사용자 설정 "merge_auto": 묻지 않고 병합할 신호 목록. 기본 ["green"]. "orange"는 사용자가 넣을 때만, "red"는 넣어도 무시.
# 레포 안 config/guard.json에서는 읽지 않는다(auto_gates와 같은 이유 — git 명령으로 되돌릴 수 있다).
MERGE_AUTO_DEFAULT = ("green",)
MERGE_AUTO_ALLOWED = ("green", "orange")


def merge_auto_levels():
    """→ (set of grades that merge without asking, warnings)."""
    cfg, warnings = _read_config(user_guard_file(), USER_GUARD_LABEL)
    if cfg is None or "merge_auto" not in cfg:
        return set(MERGE_AUTO_DEFAULT), warnings
    names = cfg["merge_auto"]
    if not isinstance(names, list):
        return set(MERGE_AUTO_DEFAULT), warnings + [f"{USER_GUARD_LABEL}의 merge_auto는 목록이어야 합니다 — 기본값(green)만"]
    levels = set()
    for n in names:
        if n in MERGE_AUTO_ALLOWED:
            levels.add(n)
        else:
            warnings.append(f"{USER_GUARD_LABEL} merge_auto의 {n!r}는 쓸 수 없어 무시합니다 (가능: {', '.join(MERGE_AUTO_ALLOWED)})")
    return levels, warnings


def _pr_number(ref):
    m = re.fullmatch(r"(?i)(?:pr)?#?(\d+)", str(ref or "").strip())
    return m.group(1) if m else None


def task_for_pr(p, ref):
    num = _pr_number(ref)
    if not num:
        return None
    return next((t for t in p.get("tasks", []) if t.get("pr") and _pr_number(t["pr"]) == num), None)


def local_path(p, root=None):
    return load_local(root)["paths"].get(p["slug"])


def verdict_head(p, ref):
    """그 PR 작업의 판정 head 커밋(없으면 None)."""
    return ((task_for_pr(p, ref) or {}).get("review_verdict") or {}).get("head_sha")


def merge_auto_ok(p, ref, root=None, head=None, merge=False):
    """그 PR을 사람에게 묻지 않고 main에 합쳐도 되는가 — 자동 병합 판단은 모두 이것 하나로 한다.
    merge_main이 auto_gates에 없으면 항상 묻기. 있으면 그 PR 작업이 검증 통과(verified)이고, 판정(review_verdict)이
    이 PR 번호·이 버전으로 매겨졌고 🟢(또는 사용자 merge_auto에 있는 🟠)이고, 판정한 뒤 작업 브랜치 head가 바뀌지 않았을 때만 자동.
    T21: 판정은 검증 판정(source: review)이어야 한다 — 위험 점수만(risk-only)은 사람.
    T23: 점수 복사본이 있는 레포에서 main의 복사본 버전이 지금 export와 다르면 사람.
    merge=True(실제 병합 명령): 명령이 판정 head를 고정해야 한다(gh pr merge --match-head-commit <판정 head>,
    API는 본문 sha) — head가 없거나 다르면 묻기. 🔴·판정 없음·head 바뀜·브랜치를 확인할 수 없음 → 묻기."""
    from . import review  # review가 state를 쓰므로 여기서 불러온다
    if "merge_main" not in auto_gates(root)[0]:
        return False
    t = task_for_pr(p, ref)
    v = (t or {}).get("review_verdict")
    if not v or v.get("version") != review.REVIEW_VERSION or not v.get("head_sha"):
        return False
    if v.get("source") != "review":
        return False  # T21: 위험 점수만 있는 판정(risk-only)은 🟢여도 사람 — 검증 판정(am review record)만 자동 병합 대상
    if _pr_number(v.get("pr")) != _pr_number(ref) or not verified(t):
        return False
    if (t.get("verification") or {}).get("head_sha") != v["head_sha"]:
        return False  # 검증한 커밋과 판정한 커밋이 다르다(검증 뒤 커밋이 올라옴) — 다시 검증하거나 사람
    if merge and head != v["head_sha"]:
        return False
    grade = v.get("grade")
    if grade == "red" or grade not in merge_auto_levels()[0]:
        return False
    # T23: 점수 복사본(.github/review/review_risk.py)이 있는 레포는 main의 복사본이 지금 export와 같아야 — 다르면 사람
    # ("점수 복사본 버전 다름 — 맞추는 PR 먼저"). 복사본이 아직 없는 레포는 지금처럼. 읽기 실패(unknown)도 사람(T23 수정 2).
    if review.copy_status(local_path(p, root))["status"] not in ("same", "missing"):
        return False
    heads = review.branch_heads(local_path(p, root), t.get("branch"))
    if heads:
        return heads == {v["head_sha"]}
    # 브랜치가 지워짐(병합 뒤 정리): 병합할 때 이 판정 그대로 자동 진행한 기록이 있어야 한다
    return any(a["gate"] == "merge_main" and a.get("auto") and _pr_number(a.get("ref")) == _pr_number(ref)
               and a.get("head") == v["head_sha"] for a in p.get("approvals", []))


def _local_time(text):
    """ISO 시각(GitHub의 ...Z 포함) → now()와 같은 형식(로컬 시간대). 읽지 못하면 None."""
    try:
        t = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.astimezone()
    return t.astimezone().isoformat(timespec="seconds")


def _pr_merged_at(p, pr, root=None):
    """GitHub에 적힌 그 PR의 실제 병합 시각(로컬 시간대). 읽지 못하면 None."""
    if not pr:
        return None
    from . import review
    got = review.pr_merged_at(local_path(p, root), p.get("repo"), pr)
    return _local_time(got) if got else None


def _grade_rank(grade):
    from . import review
    return review.GRADES.index(grade) if grade in review.GRADES else len(review.GRADES)  # 모르는 등급은 가장 나쁘게


def supersede_reason(old, verdict):
    """위험 점수만 다시 매긴 판정(verdict)이 예전 검증 판정(old, source review)을 무효로 만드는 이유. 유지면 None.
    T22 수정 1: 같은 head라도 판정 규칙 버전이 다르거나, 새 위험 등급이 예전 판정보다 나쁘면(main의 규칙·설정이 바뀜) 무효 —
    검증자는 위험 점수보다 낮출 수 없다."""
    if not old.get("head_sha") or old.get("head_sha") != verdict.get("head_sha"):
        return "head가 바뀜 — 다시 검증(am review record) 필요"
    if old.get("version") != verdict.get("version"):
        return (f"판정 규칙 버전이 바뀜({old.get('version')} → {verdict.get('version')}) — "
                "다시 검증 기록(am review record) 필요")
    if _grade_rank(verdict.get("grade")) > _grade_rank(old.get("grade")):
        return (f"같은 head에서 위험 점수가 검증 판정보다 더 나빠짐({old.get('grade')} → {verdict.get('grade')}, "
                "main의 규칙·설정이 바뀜) — 사람 병합, 또는 다시 검증(am review record)")
    return None


def record_verdict(p, task_id, verdict):
    """판정을 작업에 남긴다. T22 1: 위험 점수만인 판정(risk-only)은 같은 head·같은 판정 버전이고 새 위험 등급이 같거나 좋으면
    검증 판정(source review)을 덮어쓰지 않는다(그대로 두고 t를 돌려준다 — 부른 쪽은 t['review_verdict']의 source로 안다).
    그 밖(head 바뀜·버전 다름·위험 등급이 더 나빠짐)에는 새 판정을 남기고 예전 검증 판정은 superseded_review(invalid)로
    표시한다 — 자동 병합·--review pass 거절은 지금 판정만 본다(risk-only라 사람 병합)."""
    t = next((t for t in p["tasks"] if t["id"] == task_id), None)
    if not t:
        raise StateError(f"작업이 없습니다: {task_id}")
    old = t.get("review_verdict") or {}
    if verdict.get("source") != "review" and old.get("source") == "review":
        reason = supersede_reason(old, verdict)
        if reason is None:
            event(p, f"작업 {task_id} 위험 점수 다시 매김: 같은 head·같거나 좋은 등급이라 검증 판정({old.get('grade')}) 유지")
            return t
        verdict = {**verdict, "superseded_review": {
            "invalid": True, "reason": reason,
            **{k: old.get(k) for k in ("version", "grade", "red_cause", "head_sha", "reviewer", "at")}}}
    t["review_verdict"] = verdict
    event(p, f"작업 {task_id} 위험 판정: {verdict['grade']} {verdict['score']}점 ({verdict['kind']})")
    return t


def flag_review(p, ref, note):
    t = task_for_pr(p, ref)
    if not t:
        raise StateError(f"{ref}에 해당하는 작업이 없습니다 (am task set --pr)")
    t.setdefault("review_flags", []).append({"note": note, "at": now()})
    event(p, f"작업 {t['id']} 리뷰 문제 제기: {note}")
    return t


# ---- 5단계 LEARN (T25): 판정에서 배울 것 제안 → 사용자 승인 → 서비스 레포 REVIEW.md PR 반영 추적 ----
# tasks[].learn: [{n, trigger, at, head_sha, pr, incident{date, pr, what, learned}, rule{id, text, why, evidence}|None,
#                  status, changes[{status, at, note, ref}], ref?}]
# 상태 흐름: proposed → approved → applied, proposed|approved → dropped. applied·dropped는 끝(다른 상태로 못 감).
LEARN_STATUSES = ("proposed", "approved", "dropped", "applied")
LEARN_NEXT = {"proposed": ("approved", "dropped"), "approved": ("applied", "dropped"), "dropped": (), "applied": ()}
LEARN_WORDS = {"proposed": "제안", "approved": "승인", "dropped": "버림", "applied": "반영"}


def _task_of(p, task_id):
    t = next((t for t in p["tasks"] if t["id"] == task_id), None)
    if not t:
        raise StateError(f"작업이 없습니다: {task_id}")
    return t


def find_learn(t, head, trigger):
    """같은 head·같은 계기로 이미 만든 제안(멱등). 없으면 None."""
    return next((e for e in t.get("learn", []) if e.get("head_sha") == head and e.get("trigger") == trigger), None)


def add_learn(p, task_id, entry):
    """제안 하나를 proposed로 쌓는다(같은 head·같은 계기가 있으면 새로 쌓지 않고 그것을 돌려준다). → (항목, 새로 만들었나)"""
    t = _task_of(p, task_id)
    old = find_learn(t, entry.get("head_sha"), entry.get("trigger"))
    if old:
        return old, False
    items = t.setdefault("learn", [])
    rec = {"n": len(items) + 1, **entry, "status": "proposed", "at": now(), "changes": []}
    items.append(rec)
    rule = (rec.get("rule") or {}).get("id")
    event(p, f"작업 {task_id} 배울 것 제안 {rec['n']}: {rec['trigger']}" + (f" · 규칙 {rule}" if rule else ""))
    return rec, True


def set_learn(p, task_id, n, status, ref=None, note=""):
    """제안 상태 바꾸기. approved·dropped는 note 필수(사용자 답 요약), applied는 approved에서만·ref(반영 PR) 필수."""
    t = _task_of(p, task_id)
    e = next((e for e in t.get("learn", []) if str(e.get("n")) == str(n)), None)
    if not e:
        raise StateError(f"{task_id}: 배울 것 제안 {n}번이 없습니다 — am review learn으로 먼저 만드세요")
    if status not in LEARN_STATUSES or status == "proposed":
        raise StateError("상태는 approved|dropped|applied 중 하나")
    cur = e.get("status", "proposed")
    if status not in LEARN_NEXT.get(cur, ()):
        allowed = ", ".join(LEARN_NEXT.get(cur, ())) or "없음(끝난 제안)"
        raise StateError(f"{task_id} 제안 {n}: {cur} → {status}로 바꿀 수 없습니다 (가능: {allowed})")
    note = (note or "").strip()
    if status in ("approved", "dropped") and not note:
        raise StateError(f"{status}에는 --note(사용자 답 요약·날짜)가 필요합니다")
    if status == "applied":
        if not _pr_number(ref):
            raise StateError("applied에는 --ref <반영한 서비스 레포 PR 번호>가 필요합니다 (예: PR#12)")
        e["ref"] = pr_ref(_pr_number(ref))
    e["status"] = status
    e.setdefault("changes", []).append({"status": status, "at": now(), "note": note,
                                        "ref": e.get("ref") if status == "applied" else None})
    event(p, f"작업 {task_id} 배울 것 {n}: {cur} → {status}" + (f" ({e['ref']})" if status == "applied" else ""))
    return e


def add_rejection(p, task_id, note, head=None, pr=None):
    """사용자가 🟠/🔴 PR 병합을 반려함. 같은 head·같은 답은 한 번만. → 새로 남겼나"""
    t = _task_of(p, task_id)
    note = (note or "").strip()
    if not note:
        raise StateError("반려 기록에는 --note(사용자 답 요약)가 필요합니다")
    rows = t.setdefault("review_rejections", [])
    if any(r.get("note") == note and r.get("head_sha") == head for r in rows):
        return False
    rows.append({"note": note, "at": now(), "head_sha": head, "pr": pr_ref(pr) if pr else None})
    event(p, f"작업 {task_id} 병합 반려: {note}")
    return True


def learn_label(t):
    """am review log '배울 것' 칸 — 예: 'R-12 제안', '있었던 일 반영'. 없으면 '-'."""
    parts = []
    for e in t.get("learn", []):
        word = LEARN_WORDS.get(e.get("status"), e.get("status"))
        rule = (e.get("rule") or {}).get("id")
        parts.append(f"{rule} {word}" if rule else f"있었던 일 {word}")
    return ", ".join(parts) or "-"


def learn_counts(p):
    """→ (proposed 수, approved인데 applied 아닌 수) — am status 한 줄."""
    items = [e for t in p.get("tasks", []) for e in t.get("learn", [])]
    return sum(e.get("status") == "proposed" for e in items), sum(e.get("status") == "approved" for e in items)


def observation(root=None, target=None):
    """관찰 기간: 판정이 기록된 뒤 병합된 PR 중 코드가 바뀐 것(kind != docs)의 수, 모든 프로젝트 합산. → (n, target)"""
    if target is None:
        from . import review
        target = review.load_config(root).get("observation_count", 10)
    n = 0
    for p in all_projects(root):
        for t in p.get("tasks", []):
            v = t.get("review_verdict") or {}
            if (t.get("status") == "done" and v and v.get("kind") != "docs" and t.get("merged_at")
                    and (_local_time(v.get("at", "")) or "") <= (_local_time(t["merged_at"]) or "")):
                n += 1
    return n, target


def add_request(p, gate, ref=None, cmd="", impact="", risk="", project_scope=""):
    """Record that an action is waiting for the user's approval (shown in am report). Deduplicated."""
    reqs = p.setdefault("requests", [])
    if any(r["gate"] == gate and r.get("ref") == ref and r.get("cmd") == cmd for r in reqs):
        return
    reqs.append({"gate": gate, "ref": ref, "cmd": cmd, "impact": impact, "risk": risk, "at": now()})
    event(p, f"승인 요청: {gate}" + (f" ({ref})" if ref else ""))


def pending_requests(p):
    return [r for r in p.get("requests", []) if not has_approval(p, r["gate"], r.get("ref"))]


def set_phase(p, phase, root=None):
    if phase not in PHASES:
        raise StateError(f"알 수 없는 단계: {phase} (가능: {', '.join(PHASES)})")
    gate = PHASE_GATES.get(phase)
    # repo_create는 저장소 이름 단위로 승인한다 — 이 프로젝트의 저장소 이름으로 찾는다
    ref = (p.get("repo") or "").lower() or None if gate == "repo_create" else None
    if phase == "repo_ready" and not p.get("repo"):
        raise StateError("repo_ready 전에 am set <slug> --repo owner/name 으로 레포를 기록하세요")
    if gate and not allow_gate(p, gate, ref, root):
        raise StateError(f"'{phase}'로 가려면 먼저 사용자 승인 '{gate}'({GATES[gate]})이 기록돼야 합니다: am approve {p['slug']} {gate}")
    old = p["phase"]
    p["phase"] = phase
    event(p, f"단계 {old} → {phase}")


def add_task(p, title, agent=None, task_id=None, kind="general", root=None):
    """agent=None → config/agents.json 선호대로 자동 배정 (이유를 note에 남긴다)."""
    auto = agent is None
    if auto:
        agent = pick_agent(kind, root)
    elif not routing(root)["available"].get(agent, True):
        raise StateError(f"{agent}는 사용 기간이 끝났습니다(config/agents.json) — 다른 에이전트로 배정하세요")
    if agent not in AGENTS:
        raise StateError(f"agent는 {AGENTS} 중 하나")
    tid = task_id or f"T{len(p['tasks']) + 1}"
    if any(t["id"] == tid for t in p["tasks"]):
        raise StateError(f"이미 있는 작업 id: {tid}")
    t = {"id": tid, "title": title, "agent": agent, "kind": kind, "status": "todo",
         "branch": None, "worktree": None, "pr": None, "dispatch": None,
         "note": f"자동 배정: {kind} → {agent} (config/agents.json 선호)" if auto else ""}
    p["tasks"].append(t)
    event(p, f"작업 추가 {tid} ({agent}{', 자동' if auto else ''}): {title}")
    return t


TASK_FIELDS = ["status", "agent", "branch", "worktree", "pr", "dispatch", "note"]


def check_task_invariants(p, t, root=None):
    st = t.get("status")
    if st not in ("review", "done"):
        return
    if not verified(t):
        raise StateError(f"{t['id']}: 검증(tests·review·security 모두 pass)이 기록돼야 '{st}'로 갈 수 있습니다 — am task verify")
    by = (t.get("verification") or {}).get("by", "")
    other_available = any(ok for a, ok in routing(root)["available"].items() if a != t["agent"])
    if by.split(":")[0] == t["agent"] and other_available:
        raise StateError(f"{t['id']}: 검증자({by})가 구현 에이전트({t['agent']})와 같습니다 — 다른 에이전트가 다시 검증해야 합니다")
    if st == "done":
        if not t.get("pr"):
            raise StateError(f"{t['id']}: PR 번호가 기록돼야 done으로 갈 수 있습니다 (am task set --pr <번호>)")
        ref = pr_ref(t["pr"])
        probe = {**p, "tasks": [t if x["id"] == t["id"] else x for x in p["tasks"]]}
        if has_approval(probe, "merge_main", ref, root):
            return
        # 자동 병합 판단은 merge_auto_ok 하나로 (판정 🟢 등) — 판정 대상 작업은 바뀐 뒤의 상태(t)로 본다
        if not merge_auto_ok(probe, ref, root):
            raise StateError(f"{t['id']}: {ref} main 병합 승인이 기록되지 않았습니다 (자동 병합 조건도 아님: 위험 판정 🟢·판정 뒤 커밋 그대로)")
        auto_approve(p, "merge_main", ref)


def update_task(p, task_id, root=None, **fields):
    t = next((t for t in p["tasks"] if t["id"] == task_id), None)
    if not t:
        raise StateError(f"작업이 없습니다: {task_id}")
    if fields.get("status") and fields["status"] not in TASK_STATUSES:
        raise StateError(f"status는 {TASK_STATUSES} 중 하나")
    if fields.get("agent") and fields["agent"] not in AGENTS:
        raise StateError(f"agent는 {AGENTS} 중 하나")
    if fields.get("dispatch") is not None and not str(fields["dispatch"]).strip():
        # T22 6: 빈 값으로 예전 구현 dispatch 기록을 지우면 구현 세션이 자기 작업을 검증해도 check_reviewer를 통과한다
        raise StateError("dispatch는 비울 수 없습니다 — 새 작업자면 그 dispatch id를 넣으세요")
    changed = {k: v for k, v in fields.items() if v is not None and k in TASK_FIELDS}
    if changed.get("agent") and changed["agent"] != t["agent"] and not routing(root)["available"].get(changed["agent"], True):
        raise StateError(f"{changed['agent']}는 사용 기간이 끝났습니다(config/agents.json) — 다른 에이전트로 배정하세요")
    # 바뀐 뒤의 상태로 검사 (에이전트·PR을 나중에 바꿔도 빠져나가지 못하게). 이미 done인 작업에서 --note 같은
    # 다른 필드만 고치면 검사하지 않는다 — done 검사는 done으로 바뀔 때만(T19 이전에 병합돼 판정이 없는 작업이 막히지 않게).
    # 단 done 작업의 PR 번호를 바꾸는 것은 승인 없는 PR로 바꿔치기가 되므로 그대로 검사한다
    stays_done = t.get("status") == "done" and changed.get("status", "done") == "done"
    if not stays_done or str(changed.get("pr", t.get("pr"))) != str(t.get("pr")):
        check_task_invariants(p, {**t, **changed}, root)
    if changed.get("status") == "done" and t.get("status") != "done":
        # 관찰 기간 계산용: 판정 시각보다 뒤에 병합됐는지 — GitHub의 실제 병합 시각, 못 읽으면 기록 시각(추정 표시)
        merged = _pr_merged_at(p, changed.get("pr") or t.get("pr"), root)
        t["merged_at"] = merged or now()
        if merged:
            t.pop("merged_at_estimated", None)
        else:
            t["merged_at_estimated"] = True
    if changed.get("dispatch") and t.get("dispatch") and changed["dispatch"] != t["dispatch"]:
        # 예전 구현 dispatch도 남긴다 — 검증 세션이 어느 구현 세션과도 같으면 안 된다(check_reviewer)
        t.setdefault("past_dispatches", [])
        if t["dispatch"] not in t["past_dispatches"]:
            t["past_dispatches"].append(t["dispatch"])
    t.update(changed)
    event(p, f"작업 {task_id} 변경: " + ", ".join(f"{k}={v}" for k, v in changed.items()))
    return t


def fix_round(p, task_id):
    """수정 요청을 보내기 전에 부른다 — 이미 MAX_FIX_ROUNDS번 실패했으면 StateError(사용자에게 보고). → (실패 횟수, 한도)"""
    t = next((t for t in p["tasks"] if t["id"] == task_id), None)
    if not t:
        raise StateError(f"작업이 없습니다: {task_id}")
    n = t.get("fix_rounds", 0)
    if n >= MAX_FIX_ROUNDS:
        raise StateError(f"{task_id}: 검증 실패가 이미 {n}번입니다(한도 {MAX_FIX_ROUNDS}, 에이전트 교체 포함) — 더 고치게 하지 말고 "
                         f"사용자에게 보고하세요" + (f": am review show {p['slug']} {task_id}"
                                               if (t.get("review_verdict") or {}).get("source") == "review" else ""))
    return n, MAX_FIX_ROUNDS


def pr_ref(pr):
    return "PR#" + str(pr).lstrip("#").removeprefix("PR#")


def verified(t):
    v = t.get("verification") or {}
    return all(v.get(k) == "pass" for k in VERIFY_KEYS)


MANAGER_REVIEWERS = ("manager", "매니저")


def impl_dispatches(t):
    """이 작업을 구현한 dispatch들 — 지금 것과 예전 것(에이전트·워커를 바꿔도 모두)."""
    return {d for d in [t.get("dispatch"), *t.get("past_dispatches", [])] if d}


def check_reviewer(t, by, root=None):
    """리뷰어 ≠ 구현자 (2단계 review.json에서도 쓴다). 다른 모델을 쓸 수 있으면 모델로, 못 쓰면 세션으로 가른다.
    매니저 세션은 리뷰어가 될 수 없다. 검증 세션은 구현 dispatch들 중 어느 것과도 같으면 안 된다. 맞지 않으면 StateError."""
    model, _, session = str(by or "").partition(":")
    if session and session in impl_dispatches(t):
        raise StateError(f"검증 세션({session})이 이 작업을 구현한 세션입니다 — 다른 검증 워커가 해야 합니다")
    # 교차 검증: 구현한 모델과 다른 모델이 검증한다 (예: codex 구현 → claude:reviewflow, claude 구현 → codex:review)
    if model not in AGENTS:
        raise StateError(f"검증자는 {AGENTS} 중 하나로 시작해야 합니다 (예: claude:reviewflow, codex:review)")
    if session.lower() in MANAGER_REVIEWERS:
        raise StateError("매니저 세션은 리뷰어가 될 수 없습니다 — 검증 워커에게 맡기세요")
    # 다른 모델을 쓸 수 없을 때(예: Codex 사용 기간 끝)만 같은 모델의 다른 세션이 검증해도 된다 —
    # 그때는 검증 세션을 `<모델>:<dispatch id>`로 적고, 구현 dispatch와 달라야 한다
    other_available = any(ok for a, ok in routing(root)["available"].items() if a != t["agent"])
    if model == t["agent"]:
        if other_available:
            raise StateError(f"검증은 구현한 에이전트({t['agent']})와 다른 에이전트가 해야 합니다 (예: claude:reviewflow, codex:review)")
        if not re.fullmatch(r"ctx_[0-9a-f]+", session) or session in impl_dispatches(t):
            raise StateError(f"같은 모델로 검증할 때는 다른 세션이어야 합니다: --by {t['agent']}:<검증 워커 dispatch id> (구현 dispatch {t.get('dispatch')}와 달라야 함)")


def remote_branch_head(p, t, root=None):
    """작업 브랜치의 지금 GitHub(origin) head — 브랜치를 새로 가져온 뒤 origin/<브랜치>. 확인할 수 없으면 StateError."""
    from . import review
    repo, branch = local_path(p, root), t.get("branch")
    if not branch:
        raise StateError(f"{t['id']}: 작업 브랜치가 기록되지 않아 검증 head를 확인할 수 없습니다 (am task set --branch)")
    if not repo or not Path(repo).is_dir():
        raise StateError(f"{t['id']}: 이 기기에 로컬 레포가 없어 검증 head를 확인할 수 없습니다")
    review.fetch_main(repo, branch)  # 실패하면 ReviewError(StateError) — 예전 기록과 비교하지 않는다
    got = review.rev(repo, f"refs/remotes/origin/{branch}")
    if not got:
        raise StateError(f"{t['id']}: GitHub에서 작업 브랜치를 찾지 못했습니다: {branch}")
    return got


def red_by_review(t):
    """검증 판정이 검증 내용(지적 높음·평가 red) 때문에 🔴인가 — 그러면 review는 pass일 수 없다."""
    v = t.get("review_verdict") or {}
    return v.get("source") == "review" and v.get("grade") == "red" and v.get("red_cause") == "review"


def verify_task(p, task_id, by, tests, review, security, summary="", files=None, root=None, head=None, from_review=False):
    """Record the verification agent's result. Anything other than pass keeps the task out of review/done.
    head: 검증자가 실제로 본 커밋(40자리). 기록 순간의 GitHub 작업 브랜치 head와 다르면 거절한다.
    head가 없으면 검증은 기록되지만 검증 head가 없어 자동 병합에는 쓰지 못한다(T20 8).
    from_review: am review record가 판정에서 review 값을 정해 부를 때. 직접 입력(--review pass)은 검증 내용으로 🔴인
    판정이 있으면 거절한다(T21). 실패(셋 중 하나라도 pass 아님)로 기록되면 수정 루프 횟수(fix_rounds)를 1 올린다."""
    t = next((t for t in p["tasks"] if t["id"] == task_id), None)
    if not t:
        raise StateError(f"작업이 없습니다: {task_id}")
    vals = {"tests": tests, "review": review, "security": security}
    for k, v in vals.items():
        if v not in ("pass", "fail", "skip"):
            raise StateError(f"{k}는 pass|fail|skip")
    check_reviewer(t, by, root)
    if review == "pass" and not from_review and red_by_review(t):
        raise StateError(f"{task_id}: 검증 판정이 검증 내용(지적 높음·평가 🔴)으로 🔴입니다 — --review pass를 직접 넣을 수 없습니다. "
                         f"고친 뒤 다시 검증해 am review record로 기록하세요")
    if t["status"] == "done" and any(v != "pass" for v in vals.values()):
        raise StateError(f"{task_id}는 이미 main에 병합된 작업입니다 — 문제는 새 작업(수정)으로 등록하세요: am task add")
    if head is not None:
        head = str(head).strip().lower()
        if not re.fullmatch(r"[0-9a-f]{40}", head):
            raise StateError("--head는 검증한 커밋의 40자리 해시여야 합니다")
        current = remote_branch_head(p, t, root)
        if current != head:
            raise StateError(f"{task_id}: 검증한 커밋({head[:8]})이 지금 GitHub 작업 브랜치({current[:8]})와 다릅니다 — "
                             "새 커밋을 다시 검증하세요")
    prev = t.get("verification") or {}
    t["verification"] = {**vals, "by": by, "summary": summary, "at": now()}
    if head:
        t["verification"]["head_sha"] = head  # 어떤 커밋을 검증했는지 — 자동 병합은 판정·검증·병합 명령이 같은 head일 때만
    # T22 5: 수정 루프는 실제 실패(fail)만 센다 — skip만으로 pass가 아닌 경우, 같은 head에 같은 결과를 다시 기록한 경우는 아님
    failed = any(v == "fail" for v in vals.values())
    repeat = bool(head) and prev.get("head_sha") == head and all(prev.get(k) == vals[k] for k in VERIFY_KEYS)
    if failed and not repeat:
        t["fix_rounds"] = t.get("fix_rounds", 0) + 1  # 에이전트를 바꿔도 이어서 센다(작업에 붙어 있음)
        event(p, f"작업 {task_id} 수정 루프 {t['fix_rounds']}/{MAX_FIX_ROUNDS}")
    if t["status"] == "review" and not verified(t):
        t["status"] = "dispatched"  # 검토 대기였는데 검증 실패 → 다시 수정으로
        event(p, f"작업 {task_id} 검증 실패로 review → dispatched")
    if files:
        t["files"] = files
    event(p, f"작업 {task_id} 검증({by}): " + ", ".join(f"{k}={v}" for k, v in vals.items()))
    return t


REDACT_MIN_LEN = 4
REDACT_MASK = "[가림]"
# 승인 검사·단계·작업 흐름이 그대로 읽는 구조 값 — 가리면 파일 위치나 검사가 깨지므로 건드리지 않는다
_REDACT_KEEP = {(): {"slug", "phase"}, ("approvals",): {"gate", "auto"}, ("requests",): {"gate"},
                ("tasks",): {"id", "agent", "kind", "status"}, ("tasks", "verification"): set(VERIFY_KEYS) | {"by"}}


def _json_path(path):
    return "$" + "".join(f"[{k}]" if isinstance(k, int) else f".{k}" for k in path)


def _redact_walk(node, path, needle, mask, hits, kept):
    """Replace needle inside string values (never keys) in place; collect the JSON paths changed or kept."""
    items = enumerate(node) if isinstance(node, list) else node.items() if isinstance(node, dict) else ()
    for k, v in list(items):
        sub = (*path, k)
        if isinstance(v, str):
            if needle not in v:
                continue
            shape = tuple(x for x in path if isinstance(x, str))  # 목록 번호를 뺀 자리: tasks[0].id → ("tasks",)
            if isinstance(node, dict) and k in _REDACT_KEEP.get(shape, ()):
                kept.append(_json_path(sub))
            else:
                hits.append(_json_path(sub))
                node[k] = v.replace(needle, mask)
        elif isinstance(v, (list, dict)):
            _redact_walk(v, sub, needle, mask, hits, kept)


def redact(p, needle, mask=REDACT_MASK, dry_run=False):
    """Mask every exact (case-sensitive) occurrence of needle in p's string values.
    → (changed JSON paths, kept structural paths). Never records the needle itself; adds one event when it writes."""
    if len(needle) < REDACT_MIN_LEN:
        raise StateError(f"찾을 글자는 {REDACT_MIN_LEN}자 이상이어야 합니다 (실수로 넓게 가리는 것 방지)")
    if needle in mask:
        raise StateError("가림 표시(--mask)에 찾을 글자가 들어 있습니다 — 다른 표시를 쓰세요")
    work = json.loads(json.dumps(p))
    hits, kept = [], []
    _redact_walk(work, (), needle, mask, hits, kept)
    # 가린 ref는 과거 기록일 뿐 — 가린 결과가 모든 작업 브랜치 승인(work-branches)처럼 넓어지면 안 된다
    for old, new in zip(p.get("approvals", []), work.get("approvals", [])):
        if new.get("ref") != old.get("ref") and new.get("ref") == WORK_BRANCHES:
            raise StateError("가린 결과가 다른 승인 범위(work-branches)와 같아집니다 — 다른 가림 표시를 쓰세요")
    if hits and not dry_run:
        p.clear()
        p.update(work)
        event(p, f"개인정보 가림: {len(hits)}곳")
    return hits, kept


TASK_KINDS = ["general", "design", "test", "docs"]


def routing(root=None, today=None):
    """config/agents.json → {'pick': {kind: agent}, 'available': {agent: bool}, 'days_left': int|None, ...}"""
    f = Path(root or ROOT) / "config" / "agents.json"
    cfg = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    today = today or datetime.now().date()
    until = cfg.get("prefer_until")
    days_left = (datetime.fromisoformat(until).date() - today).days if until else None
    active = days_left is None or days_left >= 0
    prefer, after = cfg.get("prefer"), cfg.get("after", "claude")
    available = {a: True for a in AGENTS}
    if prefer and not active:
        available[prefer] = False  # 사용 기간이 끝난 에이전트
    pick = {k: (cfg.get("kinds", {}).get(k, prefer) if active else after) or "claude" for k in TASK_KINDS}
    return {"pick": pick, "available": available, "prefer": prefer, "until": until, "days_left": days_left, "active": active}


def pick_agent(kind="general", root=None, today=None):
    if kind not in TASK_KINDS:
        raise StateError(f"kind는 {TASK_KINDS} 중 하나")
    return routing(root, today)["pick"][kind]


def routing_warning(p=None, root=None, today=None):
    r = routing(root, today)
    if not r["prefer"] or r["days_left"] is None:
        return ""
    if not r["active"]:
        stuck = [t["id"] for t in (p or {}).get("tasks", []) if t["agent"] == r["prefer"] and t["status"] not in ("done",)]
        return f"{r['prefer']} 사용 기간({r['until']})이 끝났습니다 — 새 작업은 {r['pick']['general']}로 배정" + (
            f". {r['prefer']}에 남은 작업 재배정 필요: {', '.join(stuck)}" if stuck else "")
    if r["days_left"] <= 3:
        return f"{r['prefer']} 사용 기간 D-{r['days_left']} ({r['until']}까지) — 큰 작업은 지금 맡기거나 {r['pick']['general'] if not r['active'] else 'claude'}로 넘길 준비"
    return ""


def next_action(p):
    """What the manager should do next — the resume hint for a fresh session."""
    ph = p["phase"]
    if ph == "planning":
        return "기획: intaeng 기획(feature-spec)으로 spec·plan을 projects/<slug>/docs/ 에 쓰고, 사용자 확정 후 am approve <slug> spec"
    if ph == "spec_ready":
        return "레포 생성 승인 요청(이름·공개 범위) → am approve <slug> repo_create → gh repo create → am set --repo"
    if ph == "repo_ready":
        return "plan 단계를 작업으로 나눠 am task add (claude/codex 배정) → am phase <slug> developing"
    if ph == "developing":
        open_t = [t for t in p["tasks"] if t["status"] not in ("done",)]
        if not open_t:
            return "모든 작업 완료 — 최종 보고 후 am phase <slug> done"
        t = open_t[0]
        n = t.get("fix_rounds", 0)
        rounds = f" · 수정 루프 {n}/{MAX_FIX_ROUNDS}" if n else ""
        v = t.get("review_verdict") or {}
        if v.get("grade") == "red" and v.get("source") == "review":
            from . import review
            return (f"{t['id']} 🔴 판정({review.red_cause_text(v)}) — 초안 유지, am review show <slug> {t['id']}로 사용자에게 보고"
                    + rounds)
        if n >= MAX_FIX_ROUNDS and not verified(t):
            return f"{t['id']} 수정 루프 한도({n}/{MAX_FIX_ROUNDS}) — 더 고치게 하지 말고 사용자에게 보고"
        return {
            "todo": f"{t['id']} 위임: orca orchestration worker-start --agent {t['agent']} (AGENTS.md '위임')",
            "dispatched": f"{t['id']} 작업자 보고 대기 (dispatch {t['dispatch']}) → 보고 오면 검증 워커(review.json) 후 "
                          f"am review record (실패면 am task round 뒤 수정 요청){rounds}",
            "review": f"{t['id']} 검증 통과 — main 병합 승인 요청 (명령·영향 범위·위험 표시) → am approve <slug> merge_main --ref PR#n",
            "failed": f"{t['id']} 실패 — 원인 확인 후 재위임 또는 사용자에게 보고",
            "blocked": f"{t['id']} 막힘 — note 확인: {t.get('note', '')}",
        }[t["status"]]
    if ph == "paused":
        return "일시 중지됨 — 사용자에게 재개 여부 확인"
    return "완료"


# ---- machine-local config (.am/local.json, git-ignored) ----

def local_file(root=None):
    return Path(root or ROOT) / ".am" / "local.json"


def load_local(root=None):
    f = local_file(root)
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"workspace_root": None, "paths": {}}


def save_local(cfg, root=None):
    f = local_file(root)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
