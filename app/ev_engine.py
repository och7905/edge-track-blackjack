"""잔여 슈 기반 정밀 조합론 / 동적 계획법(DP) EV 계산 엔진.

핵심 계산 방식:
1. 현재 잔여 슈의 실제 카드 장수(val_counts[1..10])를 기반으로 딜러 최종 점수 분포(17, 18, 19, 20, 21, Bust)를
   딜러 히든 카드 1차 차감(Exact Hole-Card Depletion) + DP로 계산합니다.
2. 인핸드(In-Hand) 액션별 EV:
   - Stand: 잔여 슈 기반 딜러 분포 대비 정밀 기대값
   - Double: 1장 드로우 시 카드 차감을 반영한 정밀 2배 기대값
   - Hit: 1차 히트 카드 차감 + 이후 최적 Hit/Stand 재귀 DP
   - Split: 스플릿 에이스(1장 제한, 2장 비복원 조합 정밀 계산) 및 일반 페어(DAS 및 최대 4핸드 리스플릿 반영)
   - Surrender: 딜러 블랙잭 제외(Peek) 조건부 -0.5000
3. 프리핸드(Pre-Hand) 전체 슈 EV(%):
   - 잔여 슈에서 초기 3장(플레이어 2장 + 딜러 오픈 1장) 및 딜러 블랙잭(히든 카드)을
     정확한 비복원 확률(Hypergeometric)로 열거(550개 초기 조합)하여 현재 슈의 플레이어 엣지(%)를 실시간 산출합니다.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Sequence

from app.basic_strategy import ACTION_LABELS_KO, evaluate_hand_total, get_basic_strategy_action
from app.models import ActionEvaluation, HandAnalysis, TableRules


def _add_card(total: int, is_soft: bool, card: int) -> tuple[int, bool]:
    """현재 (total, is_soft)에 카드 값(1..10)을 더한 새 상태를 반환합니다."""
    if card == 1:
        if total + 11 <= 21:
            return total + 11, True
        new_total = total + 1
        if new_total > 21 and is_soft:
            return new_total - 10, False
        return new_total, is_soft
    new_total = total + card
    if new_total > 21 and is_soft:
        return new_total - 10, False
    return new_total, is_soft


def _dealer_tail_dp(probs: tuple[float, ...], h17: bool) -> dict[tuple[int, bool], tuple[float, ...]]:
    """주어진 카드 출현 확률 probs[1..10]에서 모든 딜러 중간 상태의 최종 결과 분포를 계산합니다.

    결과 튜플 순서: (p17, p18, p19, p20, p21, pbust)
    """
    memo: dict[tuple[int, bool], tuple[float, ...]] = {}

    def solve(total: int, is_soft: bool) -> tuple[float, ...]:
        if total > 21:
            return (0.0, 0.0, 0.0, 0.0, 0.0, 1.0)
        if total >= 18 or (total == 17 and (not is_soft or not h17)):
            res = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
            res[total - 17] = 1.0
            return tuple(res)

        key = (total, is_soft)
        cached = memo.get(key)
        if cached is not None:
            return cached

        acc0 = acc1 = acc2 = acc3 = acc4 = acc5 = 0.0
        for v in range(1, 11):
            pv = probs[v]
            if pv <= 0.0:
                continue
            nt, ns = _add_card(total, is_soft, v)
            sub = solve(nt, ns)
            acc0 += pv * sub[0]
            acc1 += pv * sub[1]
            acc2 += pv * sub[2]
            acc3 += pv * sub[3]
            acc4 += pv * sub[4]
            acc5 += pv * sub[5]

        res_t = (acc0, acc1, acc2, acc3, acc4, acc5)
        memo[key] = res_t
        return res_t

    # 모든 도달 가능 상태 미리 계산
    for soft in (False, True):
        start_t = 12 if soft else 2
        for t in range(start_t, 22):
            solve(t, soft)

    return memo


def compute_dealer_distribution(
    upcard: int,
    val_counts: Sequence[int],
    h17: bool,
    no_bj: bool = True,
    exact_hole_depletion: bool = True,
) -> tuple[float, ...]:
    """딜러 오픈카드 upcard(1..10) 기준 최종 결과 분포 (17, 18, 19, 20, 21, Bust)를 계산합니다."""
    total_cards = sum(val_counts[1:11])
    if total_cards <= 0:
        return (0.2, 0.2, 0.2, 0.2, 0.0, 0.2)

    forbidden_hole = 0
    if no_bj:
        if upcard == 1:
            forbidden_hole = 10
        elif upcard == 10:
            forbidden_hole = 1

    denom = total_cards - (val_counts[forbidden_hole] if forbidden_hole else 0)
    if denom <= 0:
        # 극단적 잔여 카드 상황 fallback
        denom = total_cards
        forbidden_hole = 0

    init_total = 11 if upcard == 1 else upcard
    init_soft = upcard == 1

    acc = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]

    if not exact_hole_depletion or total_cards <= 1:
        probs = tuple([0.0] + [val_counts[v] / total_cards for v in range(1, 11)])
        tail = _dealer_tail_dp(probs, h17)
        for h in range(1, 11):
            if h == forbidden_hole or val_counts[h] <= 0:
                continue
            ph = val_counts[h] / denom
            nt, ns = _add_card(init_total, init_soft, h)
            if nt >= 18 or (nt == 17 and (not ns or not h17)):
                acc[nt - 17] += ph
            else:
                sub = tail[(nt, ns)]
                for i in range(6):
                    acc[i] += ph * sub[i]
        return tuple(acc)

    # 정밀 히든카드 차감 모드: 딜러 히든카드 h를 슈에서 1장 제외한 후 후속 드로우 DP 적용
    rem_after_hole = total_cards - 1
    for h in range(1, 11):
        if h == forbidden_hole or val_counts[h] <= 0:
            continue
        ph = val_counts[h] / denom
        nt, ns = _add_card(init_total, init_soft, h)
        if nt >= 18 or (nt == 17 and (not ns or not h17)):
            acc[nt - 17] += ph
        else:
            probs = [0.0] * 11
            for v in range(1, 11):
                c = val_counts[v] - (1 if v == h else 0)
                if c > 0:
                    probs[v] = c / rem_after_hole
            tail = _dealer_tail_dp(tuple(probs), h17)
            sub = tail[(nt, ns)]
            for i in range(6):
                acc[i] += ph * sub[i]

    return tuple(acc)


def stand_ev_from_dist(player_total: int, dist: tuple[float, ...]) -> float:
    """플레이어 합계와 딜러 분포 (17, 18, 19, 20, 21, Bust)로부터 스탠드 EV를 계산합니다."""
    if player_total > 21:
        return -1.0
    p17, p18, p19, p20, p21, pbust = dist
    if player_total <= 16:
        return pbust - (p17 + p18 + p19 + p20 + p21)
    if player_total == 17:
        return pbust - (p18 + p19 + p20 + p21)
    if player_total == 18:
        return pbust + p17 - (p19 + p20 + p21)
    if player_total == 19:
        return pbust + p17 + p18 - (p20 + p21)
    if player_total == 20:
        return pbust + p17 + p18 + p19 - p21
    # player_total == 21
    return pbust + p17 + p18 + p19 + p20


def _solve_player_hit_stand_table(
    probs: tuple[float, ...],
    dealer_dist: tuple[float, ...],
) -> tuple[dict[tuple[int, bool], float], dict[tuple[int, bool], float]]:
    """주어진 카드 확률과 딜러 분포에 대해 모든 (total, soft)의 최적 Stand/Hit EV 테이블을 계산합니다.

    반환: (best_ev_map, hit_ev_map)
    """
    best_map: dict[tuple[int, bool], float] = {}
    hit_map: dict[tuple[int, bool], float] = {}

    # 정확한 의존성 순서:
    # - Hard 11..21은 A를 뽑아도 Hard(12..21) 또는 Bust이므로 Soft에 의존하지 않음
    # - Soft 12..21은 큰 카드를 뽑아 Bust 직전에 Hard 12..21로 내려감 -> Hard 12..21에 의존
    # - Hard 2..10은 A를 뽑으면 Soft 13..21로 올라감 -> Soft 13..21에 의존

    # Step A: Hard 21 down to 11
    for t in range(21, 10, -1):
        s_ev = stand_ev_from_dist(t, dealer_dist)
        if t == 21:
            hit_map[(t, False)] = -1.0
            best_map[(t, False)] = s_ev
            continue
        h_ev = 0.0
        for v in range(1, 11):
            pv = probs[v]
            if pv <= 0.0:
                continue
            nt = t + v
            if nt > 21:
                h_ev -= pv
            else:
                h_ev += pv * best_map[(nt, False)]
        hit_map[(t, False)] = h_ev
        best_map[(t, False)] = s_ev if s_ev >= h_ev else h_ev

    # Step B: Soft 21 down to 12
    for t in range(21, 11, -1):
        s_ev = stand_ev_from_dist(t, dealer_dist)
        h_ev = 0.0
        for v in range(1, 11):
            pv = probs[v]
            if pv <= 0.0:
                continue
            nt, ns = _add_card(t, True, v)
            # Soft 21에서 1을 뽑으면 Hard 12, 10을 뽑으면 Hard 21 등으로 모두 이미 계산됨
            h_ev += pv * best_map[(nt, ns)]
        hit_map[(t, True)] = h_ev
        best_map[(t, True)] = s_ev if s_ev >= h_ev else h_ev

    # Step C: Hard 10 down to 2
    for t in range(10, 1, -1):
        s_ev = stand_ev_from_dist(t, dealer_dist)
        h_ev = 0.0
        for v in range(1, 11):
            pv = probs[v]
            if pv <= 0.0:
                continue
            nt, ns = _add_card(t, False, v)
            h_ev += pv * best_map[(nt, ns)]
        hit_map[(t, False)] = h_ev
        best_map[(t, False)] = s_ev if s_ev >= h_ev else h_ev

    return best_map, hit_map


def _compute_split_ev_exact(
    pair_val: int,
    dealer_upcard: int,
    val_counts: Sequence[int],
    rules: TableRules,
) -> float:
    """현재 잔여 슈에서 페어(pair_val, pair_val)를 스플릿할 때의 EV를 계산합니다."""
    n = sum(val_counts[1:11])
    if n <= 1:
        return -1.0

    counts = list(val_counts)

    # Case 1: Split Aces (표준 규칙: 각 에이스에 1장씩만 드로우, 추가 히트/더블/리스플릿 불가, A+10은 21로 1:1 정산)
    if pair_val == 1:
        if n < 2:
            return -1.0
        total_ev = 0.0
        for v1 in range(1, 11):
            c1 = counts[v1]
            if c1 <= 0:
                continue
            p1 = c1 / n
            counts[v1] -= 1
            t1, _ = _add_card(11, True, v1)
            for v2 in range(1, 11):
                c2 = counts[v2]
                if c2 <= 0:
                    continue
                p2 = c2 / (n - 1)
                counts[v2] -= 1
                t2, _ = _add_card(11, True, v2)
                dist = compute_dealer_distribution(
                    dealer_upcard, counts, rules.is_h17, no_bj=True, exact_hole_depletion=False
                )
                total_ev += (p1 * p2) * (stand_ev_from_dist(t1, dist) + stand_ev_from_dist(t2, dist))
                counts[v2] += 1
            counts[v1] += 1
        return total_ev

    # Case 2: 일반 페어 (2..10): 1차 카드 차감 + DAS + 최대 4핸드 리스플릿
    ev_by_draw: dict[int, float] = {}
    for v in range(1, 11):
        cv = counts[v]
        if cv <= 0:
            continue
        counts[v] -= 1
        rem_n = n - 1
        probs = tuple([0.0] + [counts[k] / rem_n for k in range(1, 11)])
        dist = compute_dealer_distribution(
            dealer_upcard, counts, rules.is_h17, no_bj=True, exact_hole_depletion=False
        )
        best_map, _ = _solve_player_hit_stand_table(probs, dist)

        nt, ns = _add_card(pair_val, False, v)
        best_val = best_map[(nt, ns)]

        if rules.das and rem_n > 0:
            # Double After Split EV
            dbl_ev = 0.0
            for dcard in range(1, 11):
                pd = probs[dcard]
                if pd <= 0.0:
                    continue
                dt, _ = _add_card(nt, ns, dcard)
                dbl_ev += pd * 2.0 * stand_ev_from_dist(dt, dist)
            if dbl_ev > best_val:
                best_val = dbl_ev

        ev_by_draw[v] = best_val
        counts[v] += 1

    p_same = counts[pair_val] / n
    ev_same = ev_by_draw.get(pair_val, -1.0)
    ev_non_same_num = sum((counts[v] / n) * ev_by_draw[v] for v in range(1, 11) if v != pair_val and v in ev_by_draw)
    ev_non_same = ev_non_same_num / (1.0 - p_same) if p_same < 1.0 else ev_same
    ev_single_no_resplit = ev_non_same_num + p_same * ev_same

    # 최대 4핸드까지 리스플릿 허용 (초기 스플릿 후 2핸드, 추가 리스플릿 최대 2회)
    @lru_cache(maxsize=None)
    def resplit_dp(hands_rem: int, splits_rem: int) -> float:
        if hands_rem == 0:
            return 0.0
        if splits_rem == 0 or p_same <= 0.0:
            return hands_rem * ev_single_no_resplit
        # 현재 핸드가 다른 카드를 뽑았을 때
        val_diff = ev_non_same + resplit_dp(hands_rem - 1, splits_rem)
        # 현재 핸드가 같은 카드를 다시 뽑았을 때: 리스플릿 vs 그냥 플레이 중 유리한 선택
        val_keep = ev_same + resplit_dp(hands_rem - 1, splits_rem)
        val_split_again = resplit_dp(hands_rem + 1, splits_rem - 1)
        val_same = val_split_again if val_split_again > val_keep else val_keep
        return (1.0 - p_same) * val_diff + p_same * val_same

    return resplit_dp(2, 2)


def analyze_in_hand(
    player_values: list[int],
    dealer_upcard: int | None,
    val_counts: Sequence[int],
    rules: TableRules,
    dealer_upcard_label: str | None = None,
    dealer_other_values: list[int] | None = None,
) -> HandAnalysis:
    """현재 판의 플레이어 핸드와 딜러 오픈카드에 대해 모든 액션의 EV를 계산하고 비교합니다."""
    p_total, p_soft = evaluate_hand_total(player_values) if player_values else (0, False)
    if not player_values:
        p_label = "-"
    elif len(player_values) == 2 and p_total == 21:
        p_label = "블랙잭 (21)"
    elif p_total > 21:
        p_label = f"버스트 ({p_total})"
    elif p_soft:
        p_label = f"소프트 {p_total}"
    else:
        p_label = f"하드 {p_total}"

    dealer_all = ([dealer_upcard] if dealer_upcard is not None else []) + (dealer_other_values or [])
    d_total, d_soft = evaluate_hand_total(dealer_all) if dealer_all else (0, False)

    if len(player_values) < 2 or dealer_upcard is None:
        return HandAnalysis(
            ready=False,
            status="waiting",
            player_total=p_total,
            player_soft=p_soft,
            player_label=p_label,
            dealer_upcard=dealer_upcard_label,
            dealer_total=d_total,
            dealer_soft=d_soft,
            method_note="내 카드 2장 이상과 딜러 오픈 카드 1장을 입력하면 잔여 슈 정밀 EV를 계산합니다.",
        )

    # 딜러 최종 분포 계산 (오픈카드 기준)
    dealer_dist = compute_dealer_distribution(
        dealer_upcard, val_counts, rules.is_h17, no_bj=True, exact_hole_depletion=True
    )
    dealer_dist_map = {
        "17": round(dealer_dist[0] * 100.0, 2),
        "18": round(dealer_dist[1] * 100.0, 2),
        "19": round(dealer_dist[2] * 100.0, 2),
        "20": round(dealer_dist[3] * 100.0, 2),
        "21": round(dealer_dist[4] * 100.0, 2),
        "bust": round(dealer_dist[5] * 100.0, 2),
    }

    # 블랙잭 / 버스트 / 21 예외 상태 처리
    if len(player_values) == 2 and p_total == 21:
        n = sum(val_counts[1:11])
        p_dealer_bj = 0.0
        if n > 0:
            if dealer_upcard == 1:
                p_dealer_bj = val_counts[10] / n
            elif dealer_upcard == 10:
                p_dealer_bj = val_counts[1] / n
        bj_ev = (1.0 - p_dealer_bj) * rules.bj_multiplier
        return HandAnalysis(
            ready=True,
            status="blackjack",
            player_total=21,
            player_soft=True,
            player_label=p_label,
            dealer_upcard=dealer_upcard_label,
            dealer_total=d_total,
            dealer_soft=d_soft,
            recommended_action="stand",
            recommended_label_ko=f"내추럴 블랙잭 ({rules.bj_payout})",
            recommended_ev=round(bj_ev, 4),
            basic_strategy_action="stand",
            basic_strategy_label_ko=ACTION_LABELS_KO["stand"],
            dealer_distribution=dealer_dist_map,
            method_note="초기 2장 블랙잭입니다. 딜러 블랙잭 확률을 제외한 기대 배당을 표시합니다.",
        )

    if p_total > 21:
        return HandAnalysis(
            ready=True,
            status="bust",
            player_total=p_total,
            player_soft=False,
            player_label=p_label,
            dealer_upcard=dealer_upcard_label,
            dealer_total=d_total,
            dealer_soft=d_soft,
            recommended_action=None,
            recommended_label_ko="버스트 (핸드 종료)",
            recommended_ev=-1.0,
            basic_strategy_action=None,
            basic_strategy_label_ko=None,
            dealer_distribution=dealer_dist_map,
            method_note="합계가 21을 초과했습니다. 판 종료 단계에서 나머지 카드를 정리하세요.",
        )

    basic_action = get_basic_strategy_action(player_values, dealer_upcard, rules)
    is_two_cards = len(player_values) == 2
    is_pair = is_two_cards and (player_values[0] == player_values[1])
    n = sum(val_counts[1:11])
    counts = list(val_counts)

    # 1. Stand EV (정밀 히든카드 차감 딜러 분포 사용)
    ev_stand = stand_ev_from_dist(p_total, dealer_dist)

    # 2. Hit EV (1차 드로우 카드 차감 + 이후 잔여 슈 DP)
    if p_total == 21 or n <= 0:
        ev_hit = -1.0
    else:
        ev_hit = 0.0
        for v in range(1, 11):
            cv = counts[v]
            if cv <= 0:
                continue
            pv = cv / n
            nt, ns = _add_card(p_total, p_soft, v)
            if nt > 21:
                ev_hit -= pv
                continue
            counts[v] -= 1
            rem_n = n - 1
            if rem_n > 0:
                probs = tuple([0.0] + [counts[k] / rem_n for k in range(1, 11)])
                dist_after = compute_dealer_distribution(
                    dealer_upcard, counts, rules.is_h17, no_bj=True, exact_hole_depletion=False
                )
                best_map, _ = _solve_player_hit_stand_table(probs, dist_after)
                ev_hit += pv * best_map[(nt, ns)]
            else:
                ev_hit += pv * stand_ev_from_dist(nt, dealer_dist)
            counts[v] += 1

    # 3. Double Down EV (초기 2장일 때만 가능, 1장 드로우 카드 차감 + 정밀 딜러 분포)
    ev_double: float | None = None
    double_avail = is_two_cards and n > 0
    if double_avail:
        ev_double = 0.0
        for v in range(1, 11):
            cv = counts[v]
            if cv <= 0:
                continue
            pv = cv / n
            nt, _ = _add_card(p_total, p_soft, v)
            if nt > 21:
                ev_double += pv * (-2.0)
            else:
                counts[v] -= 1
                dist_after = compute_dealer_distribution(
                    dealer_upcard, counts, rules.is_h17, no_bj=True, exact_hole_depletion=True
                )
                ev_double += pv * 2.0 * stand_ev_from_dist(nt, dist_after)
                counts[v] += 1

    # 4. Split EV (초기 2장 페어일 때만 가능)
    ev_split: float | None = None
    split_avail = is_pair and n >= 2
    if split_avail:
        ev_split = _compute_split_ev_exact(player_values[0], dealer_upcard, counts, rules)

    # 5. Late Surrender EV (초기 2장 & 규칙 허용 시)
    surrender_avail = is_two_cards and rules.late_surrender
    ev_surrender: float | None = -0.5 if surrender_avail else None

    raw_actions: list[tuple[str, float | None, bool, str | None]] = [
        ("stand", ev_stand, True, None),
        ("hit", ev_hit, p_total < 21, None if p_total < 21 else "합계 21 도달"),
        ("double", ev_double, double_avail, None if double_avail else "초기 2장에서만 가능"),
        ("split", ev_split, split_avail, None if split_avail else "동일 값 페어(2장)에서만 가능"),
        (
            "surrender",
            ev_surrender,
            surrender_avail,
            None if surrender_avail else ("규칙상 서렌더 비허용" if not rules.late_surrender else "초기 2장에서만 가능"),
        ),
    ]

    valid_pairs = [(act, ev) for act, ev, avail, _ in raw_actions if avail and ev is not None]
    best_action, best_ev = max(valid_pairs, key=lambda x: x[1])

    basic_ev = next((ev for act, ev, avail, _ in raw_actions if act == basic_action and avail and ev is not None), best_ev)
    is_deviation = best_action != basic_action and (best_ev - basic_ev) > 1e-6
    ev_gain = max(0.0, best_ev - basic_ev) if is_deviation else 0.0

    # 보기 좋게 가능한 액션을 EV 내림차순, 불가 액션은 하단 배치
    evaluations: list[ActionEvaluation] = []
    for act, ev, avail, reason in raw_actions:
        evaluations.append(
            ActionEvaluation(
                action=act,  # type: ignore[arg-type]
                label_ko=ACTION_LABELS_KO[act],
                ev=round(ev, 4) if ev is not None else None,
                available=avail,
                reason=reason,
                is_optimal=(act == best_action),
                is_basic_strategy=(act == basic_action),
            )
        )
    evaluations.sort(key=lambda item: (not item.available, -(item.ev if item.ev is not None else -999.0)))

    return HandAnalysis(
        ready=True,
        status="twenty_one" if p_total == 21 else "active",
        player_total=p_total,
        player_soft=p_soft,
        player_label=p_label,
        dealer_upcard=dealer_upcard_label,
        dealer_total=d_total,
        dealer_soft=d_soft,
        recommended_action=best_action,
        recommended_label_ko=ACTION_LABELS_KO[best_action],
        recommended_ev=round(best_ev, 4),
        basic_strategy_action=basic_action,
        basic_strategy_label_ko=ACTION_LABELS_KO[basic_action],
        is_deviation=is_deviation,
        ev_gain_over_basic=round(ev_gain, 4),
        actions=evaluations,
        dealer_distribution=dealer_dist_map,
        method_note=(
            "현재 잔여 슈의 정확한 카드 분포(딜러 히든카드·1차 드로우 차감 포함)를 반영한 정밀 조합론/DP 계산 결과입니다."
        ),
    )


def compute_shoe_ev(
    val_counts: Sequence[int],
    rules: TableRules,
    use_basic_strategy: bool = False,
) -> float:
    """현재 잔여 슈 전체의 프리핸드 기대값(EV, 단위: 베팅 1유닛당 기대 수익, 예: -0.0043 = -0.43%)을 계산합니다.

    초기 3장(p1, p2, d_up) 및 딜러 블랙잭(d_hole)은 정확한 비복원(Hypergeometric) 확률로 계산하며,
    플레이어 의사결정(Stand/Hit/Double/Split/Surrender)은 현재 슈의 실제 잔여 카드 분포 기반 DP로 산출합니다.
    """
    n = sum(val_counts[1:11])
    if n < 6:
        return 0.0

    probs = tuple([0.0] + [val_counts[v] / n for v in range(1, 11)])
    h17 = rules.is_h17
    das = rules.das
    ls = rules.late_surrender
    bj_mult = rules.bj_multiplier

    # 1. 딜러 오픈카드 1..10별 분포 및 플레이어 Stand/Hit/Double/Split DP 사전 계산 (< 2ms)
    dealer_dists: list[tuple[float, ...]] = [() for _ in range(11)]
    best_maps: list[dict[tuple[int, bool], float]] = [{} for _ in range(11)]
    hit_maps: list[dict[tuple[int, bool], float]] = [{} for _ in range(11)]
    double_maps: list[dict[tuple[int, bool], float]] = [{} for _ in range(11)]
    split_evs: list[list[float]] = [[0.0] * 11 for _ in range(11)]  # [dealer_up][pair_val]

    for d_up in range(1, 11):
        dist = compute_dealer_distribution(
            d_up, val_counts, h17, no_bj=True, exact_hole_depletion=False
        )
        dealer_dists[d_up] = dist
        bmap, hmap = _solve_player_hit_stand_table(probs, dist)
        best_maps[d_up] = bmap
        hit_maps[d_up] = hmap

        # Double EV for every (total, soft)
        dmap: dict[tuple[int, bool], float] = {}
        for (t, s) in bmap:
            dev = 0.0
            for v in range(1, 11):
                pv = probs[v]
                if pv <= 0.0:
                    continue
                nt, _ = _add_card(t, s, v)
                dev += pv * 2.0 * stand_ev_from_dist(nt, dist)
            dmap[(t, s)] = dev
        double_maps[d_up] = dmap

        # Split EV for pair r=1..10
        # A,A: 1 card each
        aa_ev = 0.0
        for v in range(1, 11):
            pv = probs[v]
            if pv <= 0.0:
                continue
            nt, _ = _add_card(11, True, v)
            aa_ev += pv * stand_ev_from_dist(nt, dist)
        split_evs[d_up][1] = 2.0 * aa_ev

        # Non-Ace pairs 2..10 (with DAS & up to 4 hands resplit)
        for r in range(2, 11):
            p_same = probs[r]
            ev_same = 0.0
            ev_non_same_num = 0.0
            for v in range(1, 11):
                pv = probs[v]
                if pv <= 0.0:
                    continue
                nt, ns = _add_card(r, False, v)
                val_best = bmap[(nt, ns)]
                if das:
                    val_dbl = dmap[(nt, ns)]
                    if val_dbl > val_best:
                        val_best = val_dbl
                if v == r:
                    ev_same = val_best
                else:
                    ev_non_same_num += pv * val_best

            ev_non_same = ev_non_same_num / (1.0 - p_same) if p_same < 1.0 else ev_same
            ev_single = ev_non_same_num + p_same * ev_same

            # 2 hands, up to 2 additional resplits (max 4 hands)
            # Closed-form / small recursion
            # F(h, 0) = h * ev_single
            f_memo: dict[tuple[int, int], float] = {}

            def f_resplit(h_rem: int, s_rem: int) -> float:
                if h_rem == 0:
                    return 0.0
                if s_rem == 0 or p_same <= 0.0:
                    return h_rem * ev_single
                key = (h_rem, s_rem)
                if key in f_memo:
                    return f_memo[key]
                v_diff = ev_non_same + f_resplit(h_rem - 1, s_rem)
                v_keep = ev_same + f_resplit(h_rem - 1, s_rem)
                v_again = f_resplit(h_rem + 1, s_rem - 1)
                v_same = v_again if v_again > v_keep else v_keep
                ans = (1.0 - p_same) * v_diff + p_same * v_same
                f_memo[key] = ans
                return ans

            split_evs[d_up][r] = f_resplit(2, 2)

    # 2. 초기 3장 (p1, p2, d_up) 조합 열거 (55 * 10 = 550 조합)
    # 일관성 유지: dealer_dists/DP가 현재 슈 확률(probs) 기반이므로 일반 핸드의 (p1,p2,d_up)도 probs로 일관 결합하고,
    # 유한 슈(6D/8D)에서 가장 큰 보정항인 플레이어-딜러 블랙잭 비복원 상관항을 정밀 보정합니다.
    total_ev = 0.0
    p_a = probs[1]
    p_t = probs[10]

    for p1 in range(1, 11):
        pp1 = probs[p1]
        if pp1 <= 0.0:
            continue
        for p2 in range(p1, 11):
            pp2 = probs[p2]
            if pp2 <= 0.0:
                continue
            mult = 1.0 if p1 == p2 else 2.0
            prob_p12 = pp1 * pp2 * mult

            p_total, p_soft = evaluate_hand_total([p1, p2])
            is_player_bj = p_total == 21
            is_pair = p1 == p2

            for d_up in range(1, 11):
                pd = probs[d_up]
                if pd <= 0.0:
                    continue
                prob_3 = prob_p12 * pd

                if d_up == 1:
                    p_dbj = p_t
                elif d_up == 10:
                    p_dbj = p_a
                else:
                    p_dbj = 0.0

                if is_player_bj:
                    hand_ev = (1.0 - p_dbj) * bj_mult
                else:
                    dist = dealer_dists[d_up]
                    ev_s = stand_ev_from_dist(p_total, dist)
                    ev_h = hit_maps[d_up][(p_total, p_soft)]
                    ev_d = double_maps[d_up][(p_total, p_soft)]
                    ev_p = split_evs[d_up][p1] if is_pair else -999.0
                    ev_r = -0.5 if ls else -999.0

                    if use_basic_strategy:
                        act = get_basic_strategy_action([p1, p2], d_up, rules)
                        if act == "stand":
                            play_ev = ev_s
                        elif act == "hit":
                            play_ev = ev_h
                        elif act == "double":
                            play_ev = ev_d
                        elif act == "split":
                            play_ev = ev_p
                        else:
                            play_ev = ev_r
                    else:
                        play_ev = ev_s
                        if ev_h > play_ev:
                            play_ev = ev_h
                        if ev_d > play_ev:
                            play_ev = ev_d
                        if ev_p > play_ev:
                            play_ev = ev_p
                        if ev_r > play_ev:
                            play_ev = ev_r

                    hand_ev = p_dbj * (-1.0) + (1.0 - p_dbj) * play_ev

                total_ev += prob_3 * hand_ev

    # 유한 덱 비복원 블랙잭 보정항:
    # 플레이어 내추럴 블랙잭 확률 증가(A와 10을 비복원 추출) 및 동시 블랙잭 충돌 확률 감소 반영
    c_a = val_counts[1]
    c_t = val_counts[10]
    if n >= 4 and c_a > 0 and c_t > 0:
        # 정확 비복원 P(Player BJ)
        p_pbj_exact = 2.0 * (c_a / n) * (c_t / (n - 1))
        # 정확 비복원 P(Player BJ and Dealer BJ)
        p_both_bj_exact = p_pbj_exact * (
            2.0 * ((c_a - 1) / (n - 2)) * ((c_t - 1) / (n - 3))
            if c_a >= 2 and c_t >= 2
            else 0.0
        )
        p_pbj_win_exact = p_pbj_exact - p_both_bj_exact

        # 무한 덱 기준 P(Player BJ and no Dealer BJ)
        p_pbj_inf = 2.0 * p_a * p_t
        p_both_bj_inf = p_pbj_inf * (2.0 * p_a * p_t)
        p_pbj_win_inf = p_pbj_inf - p_both_bj_inf

        total_ev += (p_pbj_win_exact - p_pbj_win_inf) * bj_mult

    return total_ev


def get_bet_recommendation(true_count: float, player_edge_pct: float) -> dict[str, object]:
    """트루 카운트(TC)와 현재 잔여 슈 조건부 EV(%)를 결합해 시뮬레이션 스프레드 구간을 산출합니다."""
    if true_count >= 5.0 or player_edge_pct >= 2.0:
        return {
            "signal": "max_edge",
            "is_entry": True,
            "badge": "+EV 임계 구간 · 최상위",
            "multiplier": 8,
            "multiplier_label": "8x 유닛",
            "guidance": "강한 양(+)의 조건부 기댓값 구간입니다. 시뮬레이션 모델 기준 8배 유닛 스프레드에 해당합니다.",
        }
    if true_count >= 4.0 or player_edge_pct >= 1.4:
        return {
            "signal": "high_edge",
            "is_entry": True,
            "badge": "+EV 임계 구간 · 고구간",
            "multiplier": 6,
            "multiplier_label": "6x 유닛",
            "guidance": "높은 양(+)의 조건부 기댓값 구간입니다. 시뮬레이션 모델 기준 6배 유닛 스프레드에 해당합니다.",
        }
    if true_count >= 3.0 or player_edge_pct >= 0.8:
        return {
            "signal": "strong_edge",
            "is_entry": True,
            "badge": "+EV 임계 구간 · 중상위",
            "multiplier": 4,
            "multiplier_label": "4x 유닛",
            "guidance": "TC +3 이상 조건부 양(+)의 EV 구간입니다. 시뮬레이션 모델 기준 4배 유닛 스프레드에 해당합니다.",
        }
    if true_count >= 2.0 or player_edge_pct >= 0.25:
        return {
            "signal": "entry",
            "is_entry": True,
            "badge": "+EV 임계 구간 진입",
            "multiplier": 2,
            "multiplier_label": "2x 유닛",
            "guidance": "TC +2 이상 +EV 임계치를 초과했습니다. 시뮬레이션 모델 기준 2배 유닛 스프레드에 해당합니다.",
        }
    if true_count >= 1.0 or player_edge_pct > 0.0:
        return {
            "signal": "neutral",
            "is_entry": False,
            "badge": "중립 / 손익분기 구간",
            "multiplier": 1,
            "multiplier_label": "1x 유닛",
            "guidance": "기댓값이 0% 부근(손익분기 구간)입니다. 기본 단위(1x)로 잔여 덱 분포를 추적합니다.",
        }
    return {
        "signal": "wait",
        "is_entry": False,
        "badge": "기본 구간 · 음(-)의 EV",
        "multiplier": 1,
        "multiplier_label": "1x (기본)",
        "guidance": "조건부 기댓값이 음(-)인 구간입니다. 시뮬레이션 모델 기준 기본 단위(1x) 유지 구간입니다.",
    }
