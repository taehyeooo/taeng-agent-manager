"""am — agent-manager CLI. Tool-neutral: Claude Code and Codex managers both drive projects
through these commands. Run: python -m am <command> (from the repo root)."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import state as S
from .doctor import cmd_doctor


def _p(args):
    return S.load(args.slug, args.root)


def cmd_new(a):
    p = S.new_project(a.slug, a.name or a.slug, a.idea, a.root)
    print(f"생성: projects/{p['slug']}/project.json (phase=planning)")
    print("다음:", S.next_action(p).replace("<slug>", p["slug"]))


def cmd_list(a):
    ps = S.all_projects(a.root)
    if not ps:
        print("프로젝트 없음 — am new <slug> --idea \"...\"")
        return
    for p in ps:
        open_n = sum(t["status"] != "done" for t in p["tasks"])
        print(f"{p['slug']:<24} {p['phase']:<11} 작업 {open_n}/{len(p['tasks'])} 남음  {p.get('repo') or '-'}")
        w = S.routing_warning(p, a.root)
        if w:
            print(f"  ⚠ {w}")


def cmd_status(a):
    if not a.slug:
        return cmd_list(a)
    p = _p(a)
    if a.json:
        print(json.dumps(p, ensure_ascii=False, indent=2))
        return
    local = S.load_local(a.root)["paths"].get(p["slug"])
    print(f"# {p['name']} ({p['slug']})")
    print(f"단계: {p['phase']}   레포: {p.get('repo') or '-'}   로컬: {local or '(이 기기에 없음 — am restore)'}")
    print(f"아이디어: {p['idea']}")
    if p["approvals"]:
        print("승인:", ", ".join(a_["gate"] + (f"({a_['ref']})" if a_.get("ref") else "") for a_ in p["approvals"]))
    for t in p["tasks"]:
        extra = " ".join(f"{k}={t[k]}" for k in ("branch", "pr", "dispatch") if t.get(k))
        print(f"  [{t['status']:<10}] {t['id']} ({t['agent']}) {t['title']} {extra}")
    r = S.routing(a.root)
    if r["prefer"]:
        print(f"배정 선호: {r['prefer']}" + (f" ({r['until']}까지, D-{r['days_left']})" if r["active"] and r["until"] else
                                          f" 기간 끝 → {r['pick']['general']}") + f" · 디자인 → {r['pick']['design']}")
    w = S.routing_warning(p, a.root)
    if w:
        print(f"⚠ {w}")
    auto, warnings = S.auto_gates(a.root)
    if auto:
        print("묻지 않고 진행(auto_gates): " + ", ".join(g for g in S.GATES if g in auto))
    for w in warnings:
        print(f"⚠ {w}")
    if "merge_main" in auto:
        levels, mw = S.merge_auto_levels()
        print("묻지 않고 병합(merge_auto): " + ", ".join(g for g in ("green", "orange") if g in levels))
        for w in mw:
            print(f"⚠ {w}")
    print(observation_line(a.root))
    proposed, need_pr = S.learn_counts(p)
    if proposed:
        print(f"배울 것 제안 대기 {proposed}건 — 사용자 답을 받아 am review learn-set")
    if need_pr:
        print(f"반영 PR 필요 {need_pr}건 — 승인된 배울 것을 그 레포 REVIEW.md PR로(병합 뒤 learn-set --status applied)")
    print("다음:", S.next_action(p).replace("<slug>", p["slug"]))


def observation_line(root=None):
    n, target = S.observation(root)
    if n >= target:
        return f"관찰 기간 끝({n}/{target}) — am review log로 보고, 🟠 자동 병합 여부 제안"
    return f"관찰 기간 {n}/{target} (판정 뒤 병합된 코드 PR, 모든 프로젝트 합산)"


# ---- am review: 위험 점수 계산·기록, 판정 기록 보기, 문제 제기, 보정 ----

def cmd_review_score(a):
    from . import review as R
    p = _p(a)
    t = next((t for t in p["tasks"] if t["id"] == a.id), None)
    if not t:
        raise S.StateError(f"작업이 없습니다: {a.id}")
    if not t.get("branch"):
        raise S.StateError(f"{a.id}: 작업 브랜치가 기록되지 않았습니다 — am task set {p['slug']} {a.id} --branch <브랜치>")
    repo = S.local_path(p, a.root)
    if not repo:
        raise S.StateError(f"{p['slug']}: 이 기기에 로컬 레포가 없습니다 — am set --local-path 또는 am restore")
    # PR 번호가 있으면 그 PR의 head 브랜치·head 커밋·base(main)가 맞는지 확인하고, 아니면 판정을 남기지 않는다
    res = R.score(repo, t["branch"], a.root, repo_name=p.get("repo") or p["slug"], pr=t.get("pr"))
    # 같은 head·같은 판정 버전의 검증 판정(source review)이 있고 새 위험 등급이 같거나 좋으면 record_verdict가 그대로 둔다(T22 1)
    kept = S.record_verdict(p, a.id, R.verdict_record(res))["review_verdict"].get("source") == "review"
    S.save(p, a.root)
    print(f"위험 판정 {a.id}: {R.MARK[res['grade']]} {res['grade']} {res['score']}점 ({res['kind']}) — head {res['head_sha'][:8]}"
          + (f" · {res['pr']}" if res.get("pr") else " · PR 번호 없음(am task set --pr 후 다시 매기기)"))
    # T22 8: 위험 점수만으로는 자동 병합하지 않으므로 병합 명령을 안내하지 않는다(검증 판정 am review record 뒤에만)
    for pts, why in res["reasons"]:
        print(f"  {'+' + str(pts) if pts else '  '} {why}")
    _print_label(res)
    v = t["review_verdict"]
    if kept:
        print(f"같은 head의 검증 판정({R.MARK.get(v['grade'], '?')} {v['grade']}, am review record)이 있고 위험 점수가 "
              "더 나쁘지 않아 그대로 둡니다")
    elif v.get("superseded_review"):
        print(f"예전 검증 판정은 무효입니다: {v['superseded_review'].get('reason')} — 지금 판정은 위험 점수만이라 병합은 사람")


def _print_label(res):
    """T23: Actions 라벨(risk:*)과 매니저 위험 등급 비교 결과 한 줄(라벨이 없으면 경고 한 줄)."""
    from . import review as R
    for w in res.get("warnings", []):
        print(f"경고: {w}")
    if res.get("actions_grade"):
        print(f"Actions 라벨 {R.LABELS[res['actions_grade']]} · 매니저 {R.MARK[res['manager_grade']]} {res['manager_grade']}"
              f" → 위험 등급 {R.MARK[res['grade']]} {res['grade']}(높은 쪽)")


def _task(p, tid):
    t = next((t for t in p["tasks"] if t["id"] == tid), None)
    if not t:
        raise S.StateError(f"작업이 없습니다: {tid}")
    return t


def cmd_review_record(a):
    """T21 2단계: 검증 워커의 review.json + 위험 점수(새로 가져와 다시 계산) → 판정·검증을 한 번에 기록."""
    import re
    from . import review as R
    p = _p(a)
    t = _task(p, a.id)
    if t["status"] == "done":
        raise S.StateError(f"{a.id}는 이미 main에 병합된 작업입니다")
    if not t.get("branch") or not t.get("pr"):
        raise S.StateError(f"{a.id}: 작업 브랜치와 PR 번호가 기록돼야 합니다 (am task set --branch --pr)")
    repo = S.local_path(p, a.root)
    if not repo or not Path(repo).is_dir():
        raise S.StateError(f"{p['slug']}: 이 기기에 로컬 레포가 없습니다 — am set --local-path 또는 am restore")
    head = str(a.head).strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        raise S.StateError("--head는 검증한 커밋의 40자리 해시여야 합니다")
    source = R.check_review_path(a.review_json, repo)  # 프로젝트 레포·그 작업 폴더의 .am-review/ 아래만 (T22 7)
    doc, data = R.load_review(source)  # 형식·길이 검사 (네트워크 전에)
    R.check_binding(doc, head, t["pr"], a.by)  # head_sha == --head, pr == 작업 PR, reviewer == --by
    S.check_reviewer(t, a.by, a.root)  # 리뷰어 ≠ 구현자
    risk = R.score(repo, t["branch"], a.root, repo_name=p.get("repo") or p["slug"], pr=t["pr"])
    if risk["head_sha"] != head:
        raise S.StateError(f"{a.id}: 검증한 커밋({head[:8]})이 지금 GitHub 작업 브랜치({risk['head_sha'][:8]})와 다릅니다 — "
                           "새 커밋을 다시 검증하세요")
    combined = R.combine(risk, doc)
    review_val = "fail" if combined["red_cause"] == "review" else "pass"
    security = "fail" if R.security_high(doc) else a.security
    reviews = Path(a.root or S.ROOT) / "projects" / p["slug"] / "reviews"
    n = 1
    while (reviews / f"{a.id}-{n}.json").exists():
        n += 1
    copy_rel = f"projects/{p['slug']}/reviews/{a.id}-{n}.json"
    verdict = R.review_verdict_record(risk, doc, combined, source, copy_rel, data)
    # 모든 검사·계산은 메모리 안의 p에서 — 상태 파일·복사본은 끝에서 한 번에 쓴다(중간에 실패하면 아무것도 남지 않음)
    S.record_verdict(p, a.id, verdict)
    counts = combined["counts"]
    summary = a.summary or ("review.json: 지적 " + " · ".join(f"{k} {v}" for k, v in counts.items())
                            + f", 판정 {combined['grade']}")
    S.verify_task(p, a.id, a.by, a.tests, review_val, security, summary, a.files, a.root, head=head, from_review=True)
    t = _task(p, a.id)
    if a.dry_run:
        print("(미리 보기 --dry-run: 검사·판정만 하고 상태 파일·복사본에는 아무것도 쓰지 않았습니다)")
    else:
        reviews.mkdir(parents=True, exist_ok=True)
        (reviews / f"{a.id}-{n}.json").write_bytes(data)
        S.save(p, a.root)
    g = combined["grade"]
    print(f"리뷰 판정 {a.id}: {R.MARK[g]} {g} (위험 점수 {R.MARK[risk['grade']]} {risk['score']}점 · 검증 내용 "
          f"{R.MARK[combined['review_grade']]}) — head {head[:8]} · {S.pr_ref(t['pr'])}")
    for r in combined["reasons"]:
        print(f"  - {r}")
    _print_label(risk)
    copy = R.copy_status(repo)  # T23: 점수 복사본이 있는 레포는 버전이 같아야 자동 병합 (fetch는 score가 이미 함)
    print(f"검증 기록: tests={a.tests} review={review_val} security={security}"
          + (" (보안 관점 높음 지적 → security fail)" if R.security_high(doc) and a.security != "fail" else ""))
    print(f"복사본: {copy_rel}" + (" (미리 보기라 만들지 않음)" if a.dry_run else ""))
    if g == "red":
        print(f"🔴 이유: {R.red_cause_text(verdict)} — PR은 초안 유지, am review show {p['slug']} {a.id}로 사용자에게 보고")
    elif S.verified(t) and a.dry_run:
        # T22 수정 6: 미리 보기의 판정은 저장되지 않았다 — 그 head를 고정한 병합 명령은 기록한 뒤에만 안내한다
        print("🟢/🟠 — 병합 명령은 기록 후 안내(--dry-run 없이 다시 실행)")
    elif S.verified(t) and copy["status"] == "different":
        print(f"🟢/🟠지만 {R.COPY_DIFFERENT}({copy['reason']}) — 자동 병합 안 함, 사람 병합. "
              f"am review copy-check {p['slug']}")
    elif S.verified(t) and copy["status"] == "unknown":
        print(f"🟢/🟠지만 {R.COPY_UNKNOWN}({copy['reason']}) — 자동 병합 안 함, 사람 병합. "
              f"am review copy-check {p['slug']}")
    elif S.verified(t):
        print("🟢/🟠 — PR을 ready로 바꾸고 병합 규칙대로(🟢 자동 병합 조건·🟠 사용자 merge_auto 설정)")
        # 가드가 자동 병합으로 인정하는 형태 그대로(위치 인수 PR 하나, -R 대상 레포, 판정 head 고정) — 다른 옵션을 붙이면 사람 확인
        repo_arg = f" -R {p['repo']}" if "/" in (p.get("repo") or "") else ""
        print(f"병합 명령(판정 head 고정): gh pr merge {S._pr_number(t['pr'])}{repo_arg} --match-head-commit {head}")
    if not S.verified(t):
        print(f"미통과 — 수정 루프 {t.get('fix_rounds', 0)}/{S.MAX_FIX_ROUNDS}. 수정 요청 전에 am task round {p['slug']} {a.id}")


def cmd_review_show(a):
    from . import review as R
    p = _p(a)
    print(R.show_markdown(p, _task(p, a.id), a.root))


def cmd_review_learn(a):
    """T25 LEARN: 판정에서 배울 것 제안('있었던 일' 한 줄 + 규칙 초안)을 만들고 기록한다. 같은 head·같은 계기면 기존 것을 출력만."""
    from . import review as R
    p = _p(a)
    t = _task(p, a.id)
    v = t.get("review_verdict")
    if not v:
        print(f"거절: {a.id}에 판정 기록이 없습니다 — 먼저 am review record {p['slug']} {a.id}")
        sys.exit(1)
    if a.note and not a.rejected:
        raise S.StateError("--note는 --rejected(사용자 병합 반려 기록)와 함께 씁니다")
    rejected_new = False
    if a.rejected:
        rejected_new = S.add_rejection(p, a.id, a.note, v.get("head_sha"), t.get("pr"))
    trigger, existing = R.pick_trigger(t, "rejected" if a.rejected else None)
    if trigger is None:
        print(R.NO_LEARN)
        return
    if existing:
        if (a.rule or a.why) and not a.dry_run:
            print("경고: 이미 기록된 제안이라 --rule·--why를 쓰지 않았습니다 — 문장은 반영 PR 지시문에서 고치세요")
        if rejected_new and not a.dry_run:
            S.save(p, a.root)
        print(R.learn_markdown(p, t, existing, state_note="이미 기록된 제안(같은 head·같은 계기) — 새로 쌓지 않음"))
        return
    entry, warnings = R.learn_proposal(p, t, trigger, a.root, rule=a.rule, why=a.why)
    if a.dry_run:
        preview = {**entry, "n": len(t.get("learn", [])) + 1, "status": "proposed"}
        print(R.learn_markdown(p, t, preview, warnings, state_note="미리 보기 --dry-run, 기록 안 함"))
        return
    rec, _ = S.add_learn(p, a.id, entry)
    S.save(p, a.root)
    print(R.learn_markdown(p, t, rec, warnings))


def cmd_review_learn_set(a):
    p = _p(a)
    e = S.set_learn(p, a.id, a.n, a.status, a.ref, a.note)
    S.save(p, a.root)
    rule = (e.get("rule") or {}).get("id")
    print(f"배울 것 {a.id} {a.n}번" + (f"({rule})" if rule else "") + f": {e['status']}"
          + (f" — {e['ref']}" if e["status"] == "applied" else ""))
    if e["status"] == "approved":
        print("다음: 그 레포 작업 워커에게 REVIEW.md PR(규칙 표·'있었던 일' 표에 한 줄씩 추가, 초안 PR)을 맡기고, "
              f"병합 뒤 am review learn-set {p['slug']} {a.id} {a.n} --status applied --ref PR#<번호>")


def cmd_task_round(a):
    """수정 요청을 보내기 전에 — 이미 한도만큼 실패했으면 종료 코드 1(사용자에게 보고)."""
    p = _p(a)
    try:
        n, limit = S.fix_round(p, a.id)
    except S.StateError as e:
        print(f"거절: {e}")
        sys.exit(1)
    print(f"수정 요청 가능: 지금까지 검증 실패 {n}/{limit} (에이전트를 바꿔도 이어서 셉니다)")


def cmd_review_log(a):
    from . import review as R
    ps = [S.load(a.slug, a.root)] if a.slug else S.all_projects(a.root)
    print("| 프로젝트 | 작업 | PR | 신호 | 점수 | 종류 | 병합 | 문제 제기 | 배울 것 |")
    print("|---|---|---|---|---|---|---|---|---|")
    rows = reds = 0
    for p in ps:
        for t in p.get("tasks", []):
            v = t.get("review_verdict")
            if not v:
                continue
            rows += 1
            reds += v.get("grade") == "red"
            flags = "; ".join(f["note"] for f in t.get("review_flags", [])) or "-"
            merged = (t.get("merged_at") or "")[:16] if t.get("status") == "done" else "아니오"
            pr = S.pr_ref(t["pr"]) if t.get("pr") else "-"
            print(f"| {p['slug']} | {t['id']} | {pr} | {R.MARK.get(v['grade'], '?')} | {v['score']} | {v['kind']} | {merged or '예'} | "
                  f"{flags} | {S.learn_label(t)} |")
    if not rows:
        print("| (판정 기록 없음) | | | | | | | | |")
    else:
        print(red_ratio_line(reds, rows))
    print(observation_line(a.root))


RED_RATIO_TARGET = (0.10, 0.25)  # 판정 기록 중 🔴 비율 목표(T25) — 밖이면 기준 조정 검토


def red_ratio_line(reds, rows):
    ratio = reds / rows
    lo, hi = RED_RATIO_TARGET
    line = f"🔴 비율 {reds}/{rows} ({ratio * 100:.0f}%, 목표 {lo * 100:.0f}~{hi * 100:.0f}%)"
    return line + (" — 기준 조정 검토(am review calibrate)" if not lo <= ratio <= hi else "")


def cmd_review_flag(a):
    p = _p(a)
    t = S.flag_review(p, a.ref, a.note)
    S.save(p, a.root)
    print(f"문제 제기 기록: {t['id']} ({S.pr_ref(t['pr'])})")


def cmd_review_calibrate(a):
    from . import review as R
    if bool(a.slug) == bool(a.path):
        raise S.StateError("프로젝트 이름 또는 --path <레포 경로> 중 하나만 주세요")
    name = a.name
    if a.slug:
        p = _p(a)
        repo = S.local_path(p, a.root)
        if not repo:
            raise S.StateError(f"{p['slug']}: 이 기기에 로컬 레포가 없습니다")
        name = name or p.get("repo") or p["slug"]
    else:
        repo = a.path
    settings = {"sensitive_paths": a.sensitive or [], "config_paths": a.config or []}
    print(R.calibrate_tables(R.calibrate(repo, a.last, a.root, repo_name=name, settings=settings)))


def cmd_review_export(a):
    """T23: 서비스 레포용 단독 실행 복사본(.github/review/review_risk.py) 만들기 — 같은 코드·설정이면 같은 바이트."""
    from . import review as R
    text = R.export_text()
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(text.encode("utf-8"))
    print(f"복사본: {out} — {text.splitlines()[0][2:]}")


def cmd_review_copy_check(a):
    """T23: 그 프로젝트 레포 origin/main의 복사본 첫 줄이 지금 export 결과와 같은지(같음 / 다름 / 없음). 다르면 종료 코드 1."""
    from . import review as R
    p = _p(a)
    repo = S.local_path(p, a.root)
    if not repo or not Path(repo).is_dir():
        raise S.StateError(f"{p['slug']}: 이 기기에 로컬 레포가 없습니다 — am set --local-path 또는 am restore")
    R.fetch_main(repo)
    st = R.copy_status(repo)
    want = R.copy_info(R.export_text())
    if st["status"] == "same":
        print(f"같음 — {R.COPY_PATH} version={want['version']} sha256={want['sha256'][:12]}")
    elif st["status"] == "missing":
        print(f"없음 — {st['reason']} (설치 전이면 지금처럼; 설치는 kit/service-review/README.md)")
    elif st["status"] == "unknown":
        print(f"모름 — {st['reason']}\n{R.COPY_UNKNOWN}: 읽기 문제를 고칠 때까지 그 레포 PR은 자동 병합하지 않습니다")
        sys.exit(1)
    else:
        print(f"다름 — {st['reason']}\n{R.COPY_DIFFERENT}: python -m am review export {R.COPY_PATH}로 만든 파일을 "
              "그 레포에 올리는 PR(자동 병합 안 함)")
        sys.exit(1)


def cmd_phase(a):
    p = _p(a)
    S.set_phase(p, a.phase, a.root)
    S.save(p, a.root)
    print(f"{p['slug']}: phase={p['phase']}")


def cmd_approve(a):
    p = _p(a)
    auto, warnings = S.auto_gates(a.root)
    for w in warnings:
        print("경고: " + w, file=sys.stderr)
    # auto_gates에 있는 항목은 가드가 확인 창 없이 이 명령을 통과시킨다 — 사용자 확인 없는 기록이므로 auto로 남겨
    # 사용자가 설정에서 빼면 더 이상 승인으로 치지 않는다
    # merge_main은 그 PR이 자동 병합 조건(merge_auto_ok: 판정 🟢 등)일 때만 — 아니면 가드가 사람 확인을 거쳤으므로 진짜 승인
    is_auto = a.gate in auto and (a.gate != "merge_main" or S.merge_auto_ok(p, a.ref, a.root))
    note = f"{a.note} ({S.AUTO_NOTE})".strip() if is_auto else a.note
    # merge_main 승인은 그때의 판정 head를 함께 남긴다 — 승인 뒤 커밋이 더해지면 그 승인은 쓰지 않는다(has_approval)
    head = S.verdict_head(p, a.ref) if a.gate == "merge_main" and a.ref else None
    S.approve(p, a.gate, a.ref, note, auto=is_auto, head=head)
    S.save(p, a.root)
    print(f"승인 기록: {a.gate}" + (f" ({a.ref})" if a.ref else "") + (" — auto_gates" if is_auto else ""))


def cmd_require(a):
    """Exit 0 if the approval exists, 1 otherwise — call this before any gated action."""
    p = _p(a)
    if S.has_approval(p, a.gate, a.ref, a.root):
        print(f"승인 있음: {a.gate}")
        return
    if a.gate in S.GATES and S.gate_auto_ok(p, a.gate, a.ref, a.root):  # 확인만 한다 — 자동 승인 기록은 실제 작업이 가드를 지날 때 남는다
        print(f"승인 있음: {a.gate} — auto_gates(사용자 설정)")
        return
    print(f"승인 없음: {a.gate}" + (f" ({a.ref})" if a.ref else "") + f" — {S.GATES.get(a.gate, '?')}. 사용자에게 물어보세요.")
    sys.exit(1)


def cmd_set(a):
    p = _p(a)
    for k in ("repo", "test_cmd"):
        v = getattr(a, k)
        if v is not None:
            p[k] = v
            S.event(p, f"{k}={v}")
    S.save(p, a.root)
    if a.local_path:
        cfg = S.load_local(a.root)
        cfg["paths"][p["slug"]] = str(Path(a.local_path).resolve())
        S.save_local(cfg, a.root)
    print("저장됨")


def cmd_task_add(a):
    p = _p(a)
    t = S.add_task(p, a.title, a.agent, a.id, a.kind, a.root)
    S.save(p, a.root)
    print(f"작업 {t['id']} ({t['agent']}{' — 자동 배정' if not a.agent else ''}): {t['title']}")


def cmd_task_set(a):
    p = _p(a)
    if a.branch:
        from . import review as R
        if not R.valid_branch(a.branch):  # am review score·검증 head 확인(fetch)과 같은 규칙(T24)
            raise S.StateError(f"브랜치 이름을 쓸 수 없습니다: {a.branch!r} — git 브랜치 규칙과 `:`·`*`·공백 없는 이름만")
    S.update_task(p, a.id, root=a.root, status=a.status, agent=a.agent, branch=a.branch, worktree=a.worktree,
                  pr=a.pr, dispatch=a.dispatch, note=a.note)
    S.save(p, a.root)
    print(f"작업 {a.id} 갱신")


def cmd_restore(a):
    """On a new laptop: clone every project repo missing locally. Dry-run unless --apply."""
    cfg = S.load_local(a.root)
    ws = a.workspace or cfg.get("workspace_root")
    if not ws:
        print("작업 폴더를 정하세요: am restore --workspace <폴더> (한 번 정하면 .am/local.json에 저장)")
        sys.exit(1)
    cfg["workspace_root"] = str(Path(ws).resolve())
    todo = []
    for p in S.all_projects(a.root):
        if not p.get("repo"):
            continue
        path = cfg["paths"].get(p["slug"])
        if path and Path(path).exists():
            continue
        todo.append((p, Path(cfg["workspace_root"]) / p["slug"]))
    if not todo:
        print("복원할 것 없음 — 모든 프로젝트 레포가 이 기기에 있습니다")
    for p, dest in todo:
        clone = ["gh", "repo", "clone", p["repo"], str(dest)]
        add = ["orca", "repo", "add", "--path", str(dest)]
        if not a.apply:
            print("계획:", " ".join(clone), "&&", " ".join(add))
            continue
        if not dest.exists():
            subprocess.run(clone, check=True)
        subprocess.run(add, check=False)  # Orca not running is not fatal
        cfg["paths"][p["slug"]] = str(dest)
        print(f"복원: {p['slug']} → {dest}")
    S.save_local(cfg, a.root)
    if todo and not a.apply:
        print("실행하려면 --apply")


def cmd_task_verify(a):
    p = _p(a)
    S.verify_task(p, a.id, a.by, a.tests, a.review, a.security, a.summary, a.files, a.root, head=a.head)
    S.save(p, a.root)
    t = next(t for t in p["tasks"] if t["id"] == a.id)
    print(f"검증 기록 {a.id}: " + ("통과 — review로 넘길 수 있음" if S.verified(t) else "미통과 — 같은 워커에 수정 요청"))
    if S.verified(t) and not t["verification"].get("head_sha"):
        print("  검증한 커밋(--head)이 없어 자동 병합에는 쓰지 못합니다 — 병합은 사람이 확인합니다")
    if S.verified(t) and (t.get("review_verdict") or {}).get("source") != "review":
        print("  검증 판정(am review record) 없이 기록한 검증이라 자동 병합 대상이 아닙니다 — 병합은 사람이 확인합니다")
    if not S.verified(t):
        print(f"  수정 루프 {t.get('fix_rounds', 0)}/{S.MAX_FIX_ROUNDS} — 수정 요청 전에 am task round {p['slug']} {a.id}")


def cmd_request(a):
    p = _p(a)
    S.add_request(p, a.gate, a.ref, a.cmd, a.impact, a.risk)
    S.save(p, a.root)
    print(f"승인 요청 기록: {a.gate} — 사용자에게 명령·영향 범위·위험을 보여 주고 답을 받으세요")


def cmd_redact(a):
    """찾은 글자(개인정보)는 출력·이벤트 어디에도 다시 남기지 않는다 — 위치(JSON 경로)와 개수만."""
    p = _p(a)
    hits, kept = S.redact(p, a.text, a.mask, dry_run=a.dry_run)
    if kept:
        print(f"구조 값 {len(kept)}곳은 가리지 않음(승인·작업 검사에 쓰임): " + ", ".join(kept))
    if not hits:
        print("가릴 곳 0곳 — 아무것도 바꾸지 않았습니다")
        return
    if a.dry_run:
        print(f"가릴 곳 {len(hits)}곳 (--dry-run, 저장 안 함):")
        for h in hits:
            print(f"  {h}")
        return
    S.save(p, a.root)
    print(f"개인정보 가림: {len(hits)}곳 — projects/{p['slug']}/project.json 저장됨 (커밋하세요)")


def cmd_report(a):
    from .report import render
    print(render(_p(a)))


def cmd_guard(a):
    from .guard import main as guard_main
    sys.exit(guard_main([a.agent]))


POINTER = Path.home() / ".config" / "agent-manager" / "home"
# Probe execution, not presence: Windows Store aliases may exist but fail to run.
PYTHON_SELECT = ('if python3 -c "import sys; sys.exit(sys.version_info < (3, 10))" </dev/null >/dev/null 2>&1; then p=python3; '
                 'elif python -c "import sys; sys.exit(sys.version_info < (3, 10))" </dev/null >/dev/null 2>&1; then p=python; '
                 'else echo "agent-manager: 실행 가능한 Python이 없어 가드를 실행할 수 없습니다" >&2; exit 2; fi')
# home(가드 위치 기록)이 없으면 조용히 통과하지 않는다(지우는 것만으로 가드가 꺼지지 않게). 지금 폴더의
# am/guard.py도 믿지 않는다(위조 가드). 항상 막고(exit 2) setup을 안내하되, 새 기기 첫 설치를 위해
# Bash의 `python -m am setup`(python3도) 정확히 그 한 명령만, 매니저 레포(am/cli.py가 있음) 루트에서일 때 통과시킨다.
# 명령 일치는 JSON 문자열 그대로: 뒤에 다른 글자(\" && …, \n …, --install …)가 붙으면 일치하지 않는다.
HOOK_SETUP_ONLY = ('t="$(git rev-parse --show-toplevel 2>/dev/null)"; '
                   'if [ -n "$t" ] && [ -z "$(git rev-parse --show-prefix 2>/dev/null)" ] && [ -f "$t/am/cli.py" ]; then '
                   'in="$(cat)"; '
                   'if printf "%s" "$in" | grep -Eq \'"tool_name"[[:space:]]*:[[:space:]]*"Bash"\' && '
                   'printf "%s" "$in" | grep -Eq \'"command"[[:space:]]*:[[:space:]]*"python3? -m am setup"[[:space:]]*[,}}]\'; '  # }}: .format 이스케이프
                   'then exit 0; fi; fi; ')
HOOK_CMD = ('f="$HOME/.config/agent-manager/home"; if [ -f "$f" ]; then g="$(cat "$f")/am/guard.py"; else '
            + HOOK_SETUP_ONLY +
            'echo "agent-manager: 가드 위치 기록(~/.config/agent-manager/home)이 없어 도구 실행을 막았습니다 — '
            '매니저 레포 루트에서 python -m am setup 을 실행하세요" >&2; exit 2; fi; '
            + PYTHON_SELECT + '; "$p" "$g" {agent}')
HOOK_MATCHER = "Bash|PowerShell|Read|Write|Edit|MultiEdit|NotebookEdit"


def guard_settings(agent="claude"):
    return {"hooks": {"PreToolUse": [{"matcher": HOOK_MATCHER, "hooks": [
        {"type": "command", "command": HOOK_CMD.format(agent=agent), "timeout": 15}]}]}}


def install_guard(repo_path):
    """Install or refresh the hook in place; return (path, added|updated|current)."""
    f = Path(repo_path) / ".claude" / "settings.json"
    cfg = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    pre = cfg.setdefault("hooks", {}).setdefault("PreToolUse", [])
    before = json.dumps(pre)
    found, rebuilt = False, []
    for entry in pre:
        kept, canonical = [], None
        for hook in entry.get("hooks", []):
            if "am/guard.py" not in hook.get("command", ""):
                kept.append(hook)
            elif not found:
                found = True
                hook["command"] = HOOK_CMD.format(agent="claude")
                canonical = hook
                kept.append(hook)
        if canonical and entry.get("matcher") != HOOK_MATCHER:
            if len(kept) > 1:
                # Other hooks retain their original matcher and settings.
                rebuilt.append(dict(entry, matcher=HOOK_MATCHER, hooks=[canonical]))
                kept.remove(canonical)
            else:
                entry["matcher"] = HOOK_MATCHER
        if kept or not entry.get("hooks"):
            entry["hooks"] = kept
            rebuilt.append(entry)
    if not found:
        rebuilt.append(guard_settings()["hooks"]["PreToolUse"][0])
    pre[:] = rebuilt
    status = "added" if not found else "updated" if json.dumps(pre) != before else "current"
    if status != "current":
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return f, status


def cmd_setup(a):
    """Per machine: tell hooks where this manager repo lives (~/.config/agent-manager/home)."""
    POINTER.parent.mkdir(parents=True, exist_ok=True)
    POINTER.write_text(str(S.ROOT).replace("\\", "/"), encoding="utf-8")
    print(f"가드 위치 기록: {POINTER} → {S.ROOT}")
    if a.install:
        f, status = install_guard(a.install)
        print(f"{dict(added='추가', updated='갱신', current='이미 최신')[status]}: {f} — 프로젝트 레포에 커밋해야 워크트리에도 적용됩니다")


def build_parser():
    ap = argparse.ArgumentParser(prog="am", description="agent-manager: 여러 프로젝트의 단계·승인·작업 상태")
    ap.add_argument("--root", default=None, help=argparse.SUPPRESS)  # tests point this at a temp dir
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("doctor", help="Check local tools and runtime")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_doctor)

    s = sub.add_parser("new", help="새 프로젝트(아이디어) 등록")
    s.add_argument("slug"); s.add_argument("--idea", required=True); s.add_argument("--name")
    s.set_defaults(fn=cmd_new)

    s = sub.add_parser("list", help="전체 프로젝트"); s.set_defaults(fn=cmd_list)

    s = sub.add_parser("status", help="프로젝트 상태와 다음 할 일")
    s.add_argument("slug", nargs="?"); s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("phase", help="단계 변경 (승인 필요한 단계는 확인)")
    s.add_argument("slug"); s.add_argument("phase", choices=S.PHASES); s.set_defaults(fn=cmd_phase)

    s = sub.add_parser("approve", help="사용자 승인 기록 (사용자가 실제로 승인했을 때만)")
    s.add_argument("slug"); s.add_argument("gate", choices=list(S.GATES))
    s.add_argument("--ref"); s.add_argument("--note", default="")
    s.set_defaults(fn=cmd_approve)

    s = sub.add_parser("require", help="승인 있는지 확인 (없으면 종료 코드 1)")
    s.add_argument("slug"); s.add_argument("gate"); s.add_argument("--ref")
    s.set_defaults(fn=cmd_require)

    s = sub.add_parser("set", help="레포·테스트 명령·로컬 경로 기록")
    s.add_argument("slug"); s.add_argument("--repo"); s.add_argument("--test-cmd", dest="test_cmd")
    s.add_argument("--local-path"); s.set_defaults(fn=cmd_set)

    t = sub.add_parser("task", help="작업").add_subparsers(dest="tcmd", required=True)
    s = t.add_parser("add"); s.add_argument("slug"); s.add_argument("title")
    s.add_argument("--agent", choices=S.AGENTS, help="생략하면 config/agents.json 선호대로 자동 배정")
    s.add_argument("--kind", default="general", choices=S.TASK_KINDS); s.add_argument("--id")
    s.set_defaults(fn=cmd_task_add)
    s = t.add_parser("set"); s.add_argument("slug"); s.add_argument("id")
    s.add_argument("--status", choices=S.TASK_STATUSES); s.add_argument("--agent", choices=S.AGENTS)
    for f in ("branch", "worktree", "pr", "dispatch", "note"):
        s.add_argument(f"--{f}")
    s.set_defaults(fn=cmd_task_set)
    s = t.add_parser("verify", help="검증 에이전트 결과 기록 (구현한 에이전트와 다른 에이전트)")
    s.add_argument("slug"); s.add_argument("id"); s.add_argument("--by", required=True)
    for k in S.VERIFY_KEYS:
        s.add_argument(f"--{k}", required=True, choices=["pass", "fail", "skip"])
    s.add_argument("--summary", default=""); s.add_argument("--files", nargs="*")
    s.add_argument("--head", help="검증자가 실제로 본 커밋(40자리) — 지금 GitHub 작업 브랜치 head와 같아야 기록. 없으면 자동 병합에 못 씀")
    s.set_defaults(fn=cmd_task_verify)
    s = t.add_parser("round", help=f"수정 요청 전에 호출 — 검증 실패가 이미 {S.MAX_FIX_ROUNDS}번이면 거절(종료 코드 1, 사용자에게 보고)")
    s.add_argument("slug"); s.add_argument("id"); s.set_defaults(fn=cmd_task_round)

    r = sub.add_parser("review", help="리뷰 위험 판정").add_subparsers(dest="rcmd", required=True)
    s = r.add_parser("score", help="작업 브랜치를 최신 origin/main과 비교해 위험 점수를 계산·기록 (점수를 넣는 인수 없음)")
    s.add_argument("slug"); s.add_argument("id"); s.set_defaults(fn=cmd_review_score)
    s = r.add_parser("record", help="검증 워커의 review.json + 위험 점수로 판정·검증을 한 번에 기록 (review 값은 판정에서)")
    s.add_argument("slug"); s.add_argument("id")
    s.add_argument("--review-json", required=True, help="검증 워커 작업 폴더의 .am-review/review.json")
    s.add_argument("--by", required=True, help="검증자 <모델>:<검증 워커 dispatch id 전체, 예: ctx_1a2b3c> — review.json의 reviewer와 같아야")
    s.add_argument("--head", required=True, help="검증한 커밋 40자리 — review.json head_sha·GitHub 작업 브랜치 head와 같아야")
    s.add_argument("--tests", required=True, choices=["pass", "fail", "skip"])
    s.add_argument("--security", required=True, choices=["pass", "fail", "skip"])
    s.add_argument("--summary", default=""); s.add_argument("--files", nargs="*")
    s.add_argument("--dry-run", action="store_true", help="검사·판정 계산만 하고 결과를 출력 — 상태 파일·복사본에 아무것도 쓰지 않음")
    s.set_defaults(fn=cmd_review_record)
    s = r.add_parser("show", help="검증 판정 보고용 마크다운 (의도·아키텍처·판정 이유·지적 표)")
    s.add_argument("slug"); s.add_argument("id"); s.set_defaults(fn=cmd_review_show)
    s = r.add_parser("log", help="판정·병합 여부·문제 제기 표")
    s.add_argument("--slug"); s.set_defaults(fn=cmd_review_log)
    s = r.add_parser("flag", help="사용자가 문제 삼은 PR 기록")
    s.add_argument("slug"); s.add_argument("--ref", required=True); s.add_argument("--note", required=True)
    s.set_defaults(fn=cmd_review_flag)
    s = r.add_parser("learn", help="판정에서 배울 것 제안('있었던 일' 한 줄 + 규칙 초안) 만들기·기록 (같은 head·계기면 출력만)")
    s.add_argument("slug"); s.add_argument("id")
    s.add_argument("--rejected", action="store_true", help="사용자가 병합을 반려함 — --note와 함께, 반려 기록 후 제안")
    s.add_argument("--note", help="--rejected일 때 사용자 답 요약")
    s.add_argument("--rule", help="규칙 문장 덮어쓰기 (계기 red·flag·rejected)"); s.add_argument("--why", help="규칙 이유 덮어쓰기")
    s.add_argument("--dry-run", action="store_true", help="제안만 출력하고 기록하지 않음")
    s.set_defaults(fn=cmd_review_learn)
    s = r.add_parser("learn-set", help="배울 것 제안 상태: approved|dropped(--note 필수) · applied(approved에서만, --ref 필수)")
    s.add_argument("slug"); s.add_argument("id"); s.add_argument("n")
    s.add_argument("--status", required=True, choices=["approved", "dropped", "applied"])
    s.add_argument("--ref", help="applied: 반영한 서비스 레포 PR 번호"); s.add_argument("--note", default="")
    s.set_defaults(fn=cmd_review_learn_set)
    s = r.add_parser("calibrate", help="main의 최근 병합에 점수를 다시 매겨 보정 표 (읽기만)")
    s.add_argument("slug", nargs="?"); s.add_argument("--path"); s.add_argument("--last", type=int, default=40)
    s.add_argument("--name", help="레포 이름 (레포별 기본값을 찾을 때)")
    s.add_argument("--sensitive", action="append", help="보정용 추가 민감 경로 정규식 (여러 번)")
    s.add_argument("--config", action="append", help="보정용 추가 설정 경로 정규식 (여러 번)")
    s.set_defaults(fn=cmd_review_calibrate)
    s = r.add_parser("export", help="서비스 레포용 점수 복사본(단독 실행, 첫 줄에 버전·해시) 만들기")
    s.add_argument("out", help="출력 경로 (서비스 레포의 .github/review/review_risk.py)"); s.set_defaults(fn=cmd_review_export)
    s = r.add_parser("copy-check", help="프로젝트 레포 main의 점수 복사본이 지금 export와 같은지 (같음 / 다름 / 없음)")
    s.add_argument("slug"); s.set_defaults(fn=cmd_review_copy_check)

    s = sub.add_parser("request", help="승인 요청 기록 (명령·영향 범위·위험)")
    s.add_argument("slug"); s.add_argument("gate", choices=list(S.GATES)); s.add_argument("--ref")
    s.add_argument("--cmd", required=True); s.add_argument("--impact", required=True); s.add_argument("--risk", required=True)
    s.set_defaults(fn=cmd_request)

    s = sub.add_parser("redact", help="상태 파일의 문자열 값에서 개인정보 글자 가리기 (찾은 글자는 출력·기록 안 함)")
    s.add_argument("slug"); s.add_argument("text", help=f"정확히 일치하는 글자, 대소문자 구분, {S.REDACT_MIN_LEN}자 이상")
    s.add_argument("--mask", default=S.REDACT_MASK); s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=cmd_redact)

    s = sub.add_parser("report", help="결과 보고 (에이전트·변경·검증·미해결·자동 진행·승인 필요)")
    s.add_argument("slug"); s.set_defaults(fn=cmd_report)

    s = sub.add_parser("guard", help="PreToolUse 훅에서 호출 — 실행 전 권한 검사 (stdin JSON)")
    s.add_argument("agent", nargs="?", default="claude", choices=S.AGENTS); s.set_defaults(fn=cmd_guard)

    s = sub.add_parser("setup", help="이 기기에서 가드 위치 기록, --install <레포>로 가드 훅 설치")
    s.add_argument("--install", metavar="REPO_PATH"); s.set_defaults(fn=cmd_setup)

    s = sub.add_parser("restore", help="다른 기기에서: 없는 프로젝트 레포 clone + Orca 등록")
    s.add_argument("--workspace"); s.add_argument("--apply", action="store_true")
    s.set_defaults(fn=cmd_restore)
    return ap


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    a = build_parser().parse_args(argv)
    try:
        a.fn(a)
    except S.StateError as e:
        print(f"오류: {e}", file=sys.stderr)
        sys.exit(2)
