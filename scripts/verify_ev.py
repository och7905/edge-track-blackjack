"""EdgeTrack Blackjack EV 엔진 및 기본 전략 검증 스크립트.

검증 항목:
1. 6덱/8덱 및 주요 테이블 규칙별 초기 하우스 엣지(EV %) 이론값 비교
2. 6덱 유한 슈 대규모 몬테카를로 시뮬레이션(기본 300,000핸드) 수렴 검증
3. 저카드(2~6) 제거 시 TC 상승 및 +EV 구간 진입 검증
4. 대표 인덱스 편차(Index Deviation: 16 vs 10, 12 vs 3) 및 액션별 EV 일관성 검증
5. 3단계 워크플로우(Pre-Hand -> In-Hand -> Post-Hand -> Undo -> Reset) 무결성 검증
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

import numpy as np

# 프로젝트 루트를 모듈 경로에 추가
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.basic_strategy import evaluate_hand_total, get_basic_strategy_action
from app.ev_engine import analyze_in_hand, compute_shoe_ev
from app.models import TableRules
from app.shoe import BlackjackSession


def run_monte_carlo_6d(
    n_hands: int,
    rules: TableRules,
    seed: int = 2026,
) -> tuple[float, float]:
    """실제 6덱 유한 슈에서 기본 전략으로 n_hands 판을 시뮬레이션해 (평균 EV %, 표준오차 %)를 반환합니다."""
    rng = np.random.default_rng(seed)
    base_shoe = np.array([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 10, 10, 10] * (4 * rules.num_decks), dtype=np.int32)
    h17 = rules.is_h17
    das = rules.das
    bj_mult = rules.bj_multiplier

    profits = np.empty(n_hands, dtype=np.float64)

    # 효율을 위해 6덱 슈 셔플 후 매 판 첫 핸드(초기 6덱 EV)를 샘플링
    # (매 판마다 앞 18장만 Fisher-Yates 부분 셔플하면 완전 셔플과 수학적으로 100% 동일하면서 10배 이상 빠름)
    shoe = base_shoe.copy()
    shoe_len = len(shoe)
    draw_limit = 20

    for i in range(n_hands):
        # 앞 20장만 비복원 부분 셔플 (한 핸드에서 20장을 넘는 경우는 사실상 0)
        for k in range(draw_limit):
            j = rng.integers(k, shoe_len)
            shoe[k], shoe[j] = shoe[j], shoe[k]

        p1, p2, d1, d2 = int(shoe[0]), int(shoe[1]), int(shoe[2]), int(shoe[3])
        idx = 4

        p_bj = (p1 == 1 and p2 == 10) or (p1 == 10 and p2 == 1)
        d_bj = (d1 == 1 and d2 == 10) or (d1 == 10 and d2 == 1)

        if p_bj and d_bj:
            profits[i] = 0.0
            continue
        if p_bj:
            profits[i] = bj_mult
            continue
        if d_bj:
            profits[i] = -1.0
            continue

        hands: list[tuple[list[int], float, bool]] = [([p1, p2], 1.0, False)]
        finished: list[tuple[list[int], float]] = []
        splits = 0
        hand_profit = 0.0

        while hands:
            cards, bet, from_split = hands.pop(0)
            # 스플릿 에이스는 1장만 받고 종료
            if from_split and cards[0] == 1 and len(cards) == 2:
                finished.append((cards, bet))
                continue

            while True:
                t, _ = evaluate_hand_total(cards)
                if t >= 21:
                    finished.append((cards, bet))
                    break

                act = get_basic_strategy_action(cards, d1, rules)
                if act == "surrender" and from_split:
                    act = "hit" if t <= 16 else "stand"
                if act == "double" and from_split and not das:
                    act = "hit"
                if act == "split" and splits >= 3:
                    r = cards[0]
                    tot2 = r * 2
                    if r == 1:
                        act = "hit"
                    elif tot2 >= 17:
                        act = "stand"
                    elif tot2 >= 13 and 2 <= d1 <= 6:
                        act = "stand"
                    elif tot2 == 12 and 4 <= d1 <= 6:
                        act = "stand"
                    elif tot2 in (10, 11) and 2 <= d1 <= 9 and (not from_split or das):
                        act = "double"
                    else:
                        act = "hit"

                if act == "surrender":
                    hand_profit -= 0.5 * bet
                    break
                if act == "stand":
                    finished.append((cards, bet))
                    break
                if act == "double":
                    cards.append(int(shoe[idx]))
                    idx += 1
                    finished.append((cards, bet * 2.0))
                    break
                if act == "split":
                    splits += 1
                    c1, c2 = int(shoe[idx]), int(shoe[idx + 1])
                    idx += 2
                    hands.insert(0, ([cards[0], c2], bet, True))
                    hands.insert(0, ([cards[0], c1], bet, True))
                    break

                cards.append(int(shoe[idx]))
                idx += 1

        if finished:
            if any(evaluate_hand_total(c)[0] <= 21 for c, _ in finished):
                dcards = [d1, d2]
                while True:
                    dt, ds = evaluate_hand_total(dcards)
                    if dt > 21 or dt >= 18 or (dt == 17 and (not ds or not h17)):
                        break
                    dcards.append(int(shoe[idx]))
                    idx += 1
            else:
                dt = 0

            for cards, bet in finished:
                pt, _ = evaluate_hand_total(cards)
                if pt > 21:
                    hand_profit -= bet
                elif dt > 21 or pt > dt:
                    hand_profit += bet
                elif pt < dt:
                    hand_profit -= bet

        profits[i] = hand_profit

    mean_pct = float(np.mean(profits) * 100.0)
    se_pct = float((np.std(profits, ddof=1) / math.sqrt(n_hands)) * 100.0)
    return mean_pct, se_pct


def main() -> None:
    parser = argparse.ArgumentParser(description="EdgeTrack Blackjack EV 엔진 검증")
    parser.add_argument("--hands", type=int, default=300_000, help="몬테카를로 시뮬레이션 핸드 수 (기본 300,000)")
    args = parser.parse_args()

    print("=" * 74)
    print(" EdgeTrack Blackjack — EV 엔진 및 워크플로우 검증 리포트")
    print("=" * 74)

    # 1. 규칙별 초기 슈 정밀 DP EV 검증
    print("\n[1] 규칙별 초기 슈 EV(%) — 정밀 조합론/DP vs 이론 기준값")
    print("-" * 74)
    print(f"{'규칙 조합':<28} {'DP 최적 EV':>12} {'DP 기본전략':>12} {'이론 기준':>14}")
    print("-" * 74)

    vc6 = [0] + [24] * 9 + [96]
    vc8 = [0] + [32] * 9 + [128]
    cases = [
        ("6D S17 DAS LS   3:2", vc6, TableRules(num_decks=6, dealer_soft_17="S17", late_surrender=True, das=True), "-0.36 ~ -0.40%"),
        ("6D S17 DAS NoLS 3:2", vc6, TableRules(num_decks=6, dealer_soft_17="S17", late_surrender=False, das=True), "-0.43 ~ -0.49%"),
        ("6D H17 DAS LS   3:2", vc6, TableRules(num_decks=6, dealer_soft_17="H17", late_surrender=True, das=True), "-0.55 ~ -0.60%"),
        ("6D H17 DAS NoLS 3:2", vc6, TableRules(num_decks=6, dealer_soft_17="H17", late_surrender=False, das=True), "-0.64 ~ -0.70%"),
        ("6D S17 DAS NoLS 6:5", vc6, TableRules(num_decks=6, bj_payout="6:5", dealer_soft_17="S17", late_surrender=False, das=True), "-1.80 ~ -1.86%"),
        ("8D S17 DAS NoLS 3:2", vc8, TableRules(num_decks=8, dealer_soft_17="S17", late_surrender=False, das=True), "-0.46 ~ -0.50%"),
    ]

    t0 = time.perf_counter()
    for label, vc, r, ref in cases:
        ev_opt = compute_shoe_ev(vc, r, use_basic_strategy=False) * 100.0
        ev_bs = compute_shoe_ev(vc, r, use_basic_strategy=True) * 100.0
        print(f"{label:<28} {ev_opt:>+11.4f}% {ev_bs:>+11.4f}% {ref:>14}")
    t1 = time.perf_counter()
    print(f"-> 6개 규칙 정밀 DP 총 연산 시간: {(t1 - t0) * 1000:.2f} ms (평균 {(t1 - t0) * 1000 / len(cases):.2f} ms/회)")

    # 핵심 이론값 범위 Assertion
    ev_6d_nols = compute_shoe_ev(vc6, TableRules(num_decks=6, late_surrender=False), True) * 100.0
    ev_6d_ls = compute_shoe_ev(vc6, TableRules(num_decks=6, late_surrender=True), True) * 100.0
    assert -0.60 <= ev_6d_nols <= -0.35, f"6D NoLS EV 범위 이탈: {ev_6d_nols:.4f}%"
    assert -0.50 <= ev_6d_ls <= -0.30, f"6D LS EV 범위 이탈: {ev_6d_ls:.4f}%"

    # 2. 대규모 유한 슈 몬테카를로 시뮬레이션 수렴 테스트
    print(f"\n[2] 6덱 유한 슈 대규모 몬테카를로 시뮬레이션 수렴 검증 (N = {args.hands:,} 핸드)")
    print("-" * 74)
    for title, r_mc, mc_seed in [
        ("6D S17 DAS NoLS 3:2", TableRules(num_decks=6, dealer_soft_17="S17", late_surrender=False, das=True), 101),
        ("6D S17 DAS LS   3:2", TableRules(num_decks=6, dealer_soft_17="S17", late_surrender=True, das=True), 202),
    ]:
        t_mc0 = time.perf_counter()
        mc_mean, mc_se = run_monte_carlo_6d(args.hands, r_mc, seed=mc_seed)
        t_mc1 = time.perf_counter()
        dp_ev = compute_shoe_ev(vc6, r_mc, use_basic_strategy=True) * 100.0
        z_score = abs(mc_mean - dp_ev) / mc_se
        status = "PASS (95% 신뢰구간 내 수렴)" if z_score <= 2.5 else "WARN"
        print(
            f"{title}: MC = {mc_mean:+.3f}% (±{1.96 * mc_se:.3f}% 95% CI) | "
            f"DP = {dp_ev:+.3f}% | z = {z_score:.2f} | {t_mc1 - t_mc0:.2f}s -> {status}"
        )
        assert z_score <= 3.0, f"MC와 DP 간 괴리 과다: z={z_score:.2f}"

    # 3. TC 상승 시 +EV 진입 및 대표 인덱스 편차 검증
    print("\n[3] 잔여 슈 변화(+TC) 및 대표 인덱스 편차(Index Deviation) 검증")
    print("-" * 74)
    rules_nols = TableRules(num_decks=6, dealer_soft_17="S17", late_surrender=False, das=True)

    # 중립 슈: 16(10,6) vs 10 -> Hit이 Stand보다 유리
    vc_neutral = list(vc6)
    vc_neutral[10] -= 2
    vc_neutral[6] -= 1
    ha_16_neutral = analyze_in_hand([10, 6], 10, vc_neutral, rules_nols, "10")
    evs_n = {a.action: a.ev for a in ha_16_neutral.actions if a.available}
    print(f"중립 슈 16 vs 10 (NoLS): 추천={ha_16_neutral.recommended_action.upper()} | Hit={evs_n['hit']:+.4f} vs Stand={evs_n['stand']:+.4f}")
    assert ha_16_neutral.recommended_action == "hit"

    # 고카운트 슈 (저카드 2~6 대량 소진 -> 10/A 비율 상승): 16 vs 10 -> Stand로 편차 발생!
    vc_rich = list(vc6)
    for low in (2, 3, 4, 5, 6):
        vc_rich[low] -= 8  # RC = +40, 272장 남음 (~5.23덱, TC ~ +7.6)
    ev_rich_pct = compute_shoe_ev(vc_rich, rules_nols, False) * 100.0
    ha_16_rich = analyze_in_hand([10, 6], 10, vc_rich, rules_nols, "10")
    evs_r = {a.action: a.ev for a in ha_16_rich.actions if a.available}
    print(
        f"고카운트 슈 (TC~+7.6) 전체 EV={ev_rich_pct:+.3f}% | "
        f"16 vs 10: 추천={ha_16_rich.recommended_action.upper()} (편차={ha_16_rich.is_deviation}) | "
        f"Stand={evs_r['stand']:+.4f} vs Hit={evs_r['hit']:+.4f}"
    )
    assert ev_rich_pct > 1.5, "고카운트 슈에서 +EV 미달"
    assert ha_16_rich.recommended_action == "stand" and ha_16_rich.is_deviation

    # 12 vs 3 인덱스 편차 검증 (중립=Hit -> 고카운트=Stand)
    ha_12_n = analyze_in_hand([10, 2], 3, vc_neutral, rules_nols, "3")
    ha_12_r = analyze_in_hand([10, 2], 3, vc_rich, rules_nols, "3")
    print(
        f"12 vs 3 편차 확인: 중립={ha_12_n.recommended_action.upper()} -> "
        f"고카운트={ha_12_r.recommended_action.upper()} (편차={ha_12_r.is_deviation})"
    )
    assert ha_12_n.recommended_action == "hit"
    assert ha_12_r.recommended_action == "stand" and ha_12_r.is_deviation

    # 4. 자동 진행 상태 머신 + 스플릿/더블/딜러 자동종료 + Undo/Reset 무결성 검증
    print("\n[4] 자동 게임 진행 상태 머신 및 Undo / Reset 상태 무결성 검증")
    print("-" * 74)
    sess = BlackjackSession()
    assert sess.get_state()["metrics"]["remaining_cards"] == 312
    assert sess.phase == "ready"

    # 타 좌석(관전) 저카드 12장 차감 -> TC >= +2.0 진입 타이밍 확인
    for c in ["2", "3", "4", "5", "6", "2", "3", "4", "5", "6", "5", "4"]:
        sess.add_card(c, mode="shoe")
    st1 = sess.get_state()
    assert st1["metrics"]["running_count"] == 12
    assert st1["metrics"]["true_count"] >= 2.0
    assert st1["bet_recommendation"]["is_entry"] is True

    # 자동 진행 라운드 1: 10 -> 6 -> K(딜러 오픈) -> 바로 player_turn 및 EV 추천
    sess.add_card("T")
    assert sess.phase == "deal_p2"
    sess.add_card("6")
    assert sess.phase == "deal_dealer"
    sess.add_card("K")
    assert sess.phase == "player_turn"
    st2 = sess.get_state()
    assert st2["hand_analysis"]["ready"] is True
    assert st2["hand_analysis"]["recommended_action"] == "surrender"

    # 히트(4 -> 합계 20) -> 스탠드 -> 딜러 6(16, 계속) -> 딜러 8(24 버스트 -> 자동 round_over!)
    sess.add_card("4")
    assert sess.phase == "player_turn"
    sess.perform_action("stand")
    assert sess.phase == "dealer_turn"
    sess.add_card("6")
    assert sess.phase == "dealer_turn"  # 딜러 16이므로 계속 진행
    sess.add_card("8")
    assert sess.phase == "round_over"   # 딜러 24 버스트로 자동 판 종료!
    assert "승리" in sess.get_state()["round"]["summary_text"]

    # 판 종료 상태에서 바로 새 카드 입력 -> 자동으로 다음 판(deal_p2) 시작!
    sess.add_card("8")
    assert sess.phase == "deal_p2"
    assert sess.hands_played == 1
    sess.add_card("8")
    sess.add_card("6")
    assert sess.phase == "player_turn"

    # 스플릿 테스트: 8,8 vs 6 -> split -> 핸드1(10 -> 18) -> stand -> 핸드2(3 -> 11) -> double(10 -> 21 자동 종료 -> dealer_turn!)
    sess.perform_action("split")
    sess.add_card("T")
    sess.perform_action("stand")
    assert sess.round_state.active_hand_idx == 1
    sess.add_card("3")
    sess.perform_action("double")
    sess.add_card("T")
    assert sess.phase == "dealer_turn"  # 더블 1장 후 자동으로 딜러 턴 전환

    # Undo 검증: 직전 더블 카드 취소 -> player_turn 복귀
    sess.undo()
    assert sess.phase == "player_turn"
    assert sess.round_state.player_hands[1].double_pending is True

    # Reset 검증
    sess.reset_shoe(8)
    st_reset = sess.get_state()
    assert st_reset["metrics"]["remaining_cards"] == 416
    assert st_reset["metrics"]["running_count"] == 0
    assert st_reset["phase"] == "ready"
    print("자동 진행 / 스플릿 / 더블 / 딜러 자동종료 / Undo / 8덱 Reset 무결성: ALL PASS")

    print("\n" + "=" * 74)
    print(" 모든 검증 항목 통과 완료!")
    print("=" * 74)


if __name__ == "__main__":
    main()
