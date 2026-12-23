"""잔여 슈(A~K), Hi-Lo 카운팅, 자동 게임 진행 상태 머신 및 스냅샷 Undo 관리."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from app.basic_strategy import evaluate_hand_total
from app.ev_engine import analyze_in_hand, compute_shoe_ev, get_bet_recommendation
from app.models import InputModeLiteral, PhaseLiteral, PlayerActionLiteral, TableRules

RANKS: list[str] = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]
TEN_RANKS: list[str] = ["10", "J", "Q", "K"]

RANK_TO_VALUE: dict[str, int] = {
    "A": 1,
    "2": 2,
    "3": 3,
    "4": 4,
    "5": 5,
    "6": 6,
    "7": 7,
    "8": 8,
    "9": 9,
    "10": 10,
    "J": 10,
    "Q": 10,
    "K": 10,
}

HILO_VALUE: dict[str, int] = {
    "2": 1,
    "3": 1,
    "4": 1,
    "5": 1,
    "6": 1,
    "7": 0,
    "8": 0,
    "9": 0,
    "10": -1,
    "J": -1,
    "Q": -1,
    "K": -1,
    "A": -1,
}

VALUE_BUCKET_LABELS: list[tuple[int, str, list[str]]] = [
    (1, "A", ["A"]),
    (2, "2", ["2"]),
    (3, "3", ["3"]),
    (4, "4", ["4"]),
    (5, "5", ["5"]),
    (6, "6", ["6"]),
    (7, "7", ["7"]),
    (8, "8", ["8"]),
    (9, "9", ["9"]),
    (10, "10", ["10", "J", "Q", "K"]),
]


@dataclass
class PlayerHandSlot:
    cards: list[str] = field(default_factory=list)
    bet_mult: float = 1.0
    from_split: bool = False
    is_split_aces: bool = False
    doubled: bool = False
    double_pending: bool = False
    surrendered: bool = False
    stood: bool = False
    busted: bool = False
    blackjack: bool = False
    outcome: str | None = None  # "win" | "lose" | "push" | "blackjack" | "surrender" | "bust"

    def values(self) -> list[int]:
        return [RANK_TO_VALUE[r] for r in self.cards]

    def total_info(self) -> tuple[int, bool]:
        if not self.cards:
            return 0, False
        return evaluate_hand_total(self.values())

    def label(self) -> str:
        if not self.cards:
            return "-"
        t, s = self.total_info()
        if self.blackjack:
            return "블랙잭 (21)"
        if self.surrendered:
            return f"서렌더 ({t})"
        if t > 21:
            return f"버스트 ({t})"
        return f"소프트 {t}" if s else f"하드 {t}"


@dataclass
class RoundState:
    player_hands: list[PlayerHandSlot] = field(default_factory=lambda: [PlayerHandSlot()])
    active_hand_idx: int = 0
    dealer_cards: list[str] = field(default_factory=list)  # [0] = 오픈카드, [1:] = 히든/추가 드로우
    other_cards: list[str] = field(default_factory=list)
    summary_text: str = ""
    summary_tone: str = "neutral"  # "pos" | "neg" | "neutral"


class BlackjackSession:
    """나오는 카드만 순서대로 입력하면 자동으로 판이 진행되는 블랙잭 세션 상태 머신."""

    def __init__(self, rules: TableRules | None = None) -> None:
        self.rules: TableRules = rules or TableRules()
        self.phase: PhaseLiteral = "ready"
        self.counts: dict[str, int] = {}
        self.running_count: int = 0
        self.cards_dealt: int = 0
        self.hands_played: int = 0
        self.round_state: RoundState = RoundState()
        self.recent_cards: list[dict[str, str]] = []
        self.history: list[dict[str, Any]] = []
        self._ev_cache_key: tuple[Any, ...] | None = None
        self._ev_cache_val: float = 0.0
        self.reset_shoe()

    def _snapshot(self, desc: str) -> dict[str, Any]:
        return {
            "desc": desc,
            "phase": self.phase,
            "counts": dict(self.counts),
            "running_count": self.running_count,
            "cards_dealt": self.cards_dealt,
            "hands_played": self.hands_played,
            "round_state": copy.deepcopy(self.round_state),
            "recent_cards": list(self.recent_cards),
        }

    def _push_history(self, desc: str) -> None:
        self.history.append(self._snapshot(desc))
        if len(self.history) > 250:
            self.history.pop(0)

    def reset_shoe(self, num_decks: int | None = None) -> None:
        if num_decks in (6, 8):
            self.rules = self.rules.model_copy(update={"num_decks": num_decks})
        per_rank = 4 * self.rules.num_decks
        self.counts = {r: per_rank for r in RANKS}
        self.running_count = 0
        self.cards_dealt = 0
        self.hands_played = 0
        self.phase = "ready"
        self.round_state = RoundState()
        self.recent_cards.clear()
        self.history.clear()
        self._ev_cache_key = None

    def update_rules(self, updates: dict[str, Any]) -> None:
        clean = {k: v for k, v in updates.items() if v is not None}
        if not clean:
            return
        deck_changed = "num_decks" in clean and clean["num_decks"] != self.rules.num_decks
        self.rules = self.rules.model_copy(update=clean)
        self._ev_cache_key = None
        if deck_changed:
            self.reset_shoe(self.rules.num_decks)

    def _resolve_rank(self, card: str) -> str:
        if card == "T":
            best = max(TEN_RANKS, key=lambda r: self.counts[r])
            if self.counts[best] <= 0:
                raise ValueError("남아 있는 10/J/Q/K 카드가 없습니다.")
            return best
        if card not in self.counts:
            raise ValueError(f"알 수 없는 카드입니다: {card}")
        if self.counts[card] <= 0:
            raise ValueError(f"잔여 슈에 {card} 카드가 더 이상 남아있지 않습니다.")
        return card

    def _consume_card(self, rank: str, tag: str) -> None:
        self.counts[rank] -= 1
        self.cards_dealt += 1
        self.running_count += HILO_VALUE[rank]
        self.recent_cards.append({"rank": rank, "tag": tag})
        if len(self.recent_cards) > 40:
            self.recent_cards.pop(0)
        self._ev_cache_key = None

    def _start_fresh_round_internal(self) -> None:
        """이전 판을 완료 카운트에 반영하고 새 라운드 슬롯을 준비합니다."""
        if self.round_state.player_hands[0].cards or self.round_state.dealer_cards:
            self.hands_played += 1
        self.round_state = RoundState()
        self.phase = "ready"

    def _dealer_must_stop(self) -> bool:
        """딜러 카드가 2장 이상이고 S17/H17 규칙상 멈춰야 하는지 판정합니다."""
        if len(self.round_state.dealer_cards) < 2:
            return False
        vals = [RANK_TO_VALUE[r] for r in self.round_state.dealer_cards]
        dt, ds = evaluate_hand_total(vals)
        if dt > 21:
            return True
        if dt >= 18:
            return True
        if dt == 17 and (not ds or not self.rules.is_h17):
            return True
        return False

    def _finalize_round_outcomes(self) -> None:
        """딜러 최종 점수와 내 모든 핸드를 비교해 승/패/무승부 요약을 생성하고 round_over로 전환합니다."""
        d_vals = [RANK_TO_VALUE[r] for r in self.round_state.dealer_cards]
        dt, _ = evaluate_hand_total(d_vals) if d_vals else (0, False)
        dealer_bj = len(d_vals) == 2 and dt == 21
        dealer_bust = dt > 21
        has_dealer_final = len(d_vals) >= 2

        wins = 0
        losses = 0
        pushes = 0
        labels: list[str] = []

        for hand in self.round_state.player_hands:
            pt, _ = hand.total_info()
            if hand.surrendered:
                hand.outcome = "surrender"
                losses += 1
                labels.append("서렌더 (-0.5x)")
            elif hand.busted or pt > 21:
                hand.outcome = "bust"
                losses += 1
                labels.append("버스트 패배")
            elif hand.blackjack:
                if has_dealer_final and dealer_bj:
                    hand.outcome = "push"
                    pushes += 1
                    labels.append("푸시 (동시 블랙잭)")
                else:
                    hand.outcome = "blackjack"
                    wins += 1
                    labels.append(f"블랙잭 승리 ({self.rules.bj_payout})")
            elif has_dealer_final:
                if dealer_bj:
                    hand.outcome = "lose"
                    losses += 1
                    labels.append("패배 (딜러 블랙잭)")
                elif dealer_bust or pt > dt:
                    hand.outcome = "win"
                    wins += 1
                    labels.append("승리 (딜러 버스트)" if dealer_bust else f"승리 ({pt} vs {dt})")
                elif pt < dt:
                    hand.outcome = "lose"
                    losses += 1
                    labels.append(f"패배 ({pt} vs {dt})")
                else:
                    hand.outcome = "push"
                    pushes += 1
                    labels.append(f"무승부 ({pt})")
            else:
                hand.outcome = None
                labels.append("판 종료")

        if len(self.round_state.player_hands) == 1:
            self.round_state.summary_text = labels[0]
        else:
            self.round_state.summary_text = " / ".join(f"핸드{i+1}: {lb}" for i, lb in enumerate(labels))

        if wins > losses:
            self.round_state.summary_tone = "pos"
        elif losses > wins:
            self.round_state.summary_tone = "neg"
        else:
            self.round_state.summary_tone = "neutral"

        self.phase = "round_over"

    def _advance_after_hand_done(self) -> None:
        """현재 플레이어 핸드가 끝났을 때 다음 스플릿 핸드 또는 딜러 턴으로 자동 전환합니다."""
        hands = self.round_state.player_hands
        # 아직 끝나지 않은 다음 스플릿 핸드가 있는지 탐색
        for idx in range(self.round_state.active_hand_idx + 1, len(hands)):
            h = hands[idx]
            if not (h.stood or h.busted or h.surrendered or h.blackjack):
                self.round_state.active_hand_idx = idx
                self.phase = "player_turn"
                return

        # 모든 플레이어 핸드 완료 -> 딜러가 실제로 플레이해야 하는지 판단
        any_live_non_bj = any(
            (not h.busted) and (not h.surrendered) and (not h.blackjack)
            for h in hands
        )
        if any_live_non_bj:
            self.phase = "dealer_turn"
            if self._dealer_must_stop():
                self._finalize_round_outcomes()
        else:
            # 모두 버스트/블랙잭/서렌더: 딜러 히든 1장 공개(또는 Enter로 스킵) 대기
            self.phase = "dealer_reveal"

    def add_card(self, card: str, mode: InputModeLiteral = "auto") -> str:
        """카드를 입력하고 현재 게임 단계에 따라 자동으로 다음 단계로 전환합니다."""
        rank = self._resolve_rank(card)
        self._push_history(f"카드 {rank} 입력")

        # 관전 / 타 좌석 차감 모드: 현재 핸드 흐름을 건드리지 않고 슈에서만 차감
        if mode == "shoe":
            self._consume_card(rank, "타좌석")
            self.round_state.other_cards.append(rank)
            return rank

        # 판이 이미 끝난 상태에서 숫자를 바로 입력하면 자동으로 새 판을 시작하고 내 카드 1로 넣음!
        if self.phase == "round_over":
            self._start_fresh_round_internal()

        # 1. 내 카드 ①
        if self.phase == "ready":
            self._consume_card(rank, "내카드")
            self.round_state.player_hands[0].cards.append(rank)
            self.phase = "deal_p2"
            return rank

        # 2. 내 카드 ②
        if self.phase == "deal_p2":
            self._consume_card(rank, "내카드")
            self.round_state.player_hands[0].cards.append(rank)
            self.phase = "deal_dealer"
            return rank

        # 3. 딜러 오픈 카드
        if self.phase == "deal_dealer":
            self._consume_card(rank, "딜러오픈")
            self.round_state.dealer_cards.append(rank)
            hand = self.round_state.player_hands[0]
            pt, _ = hand.total_info()
            if pt == 21 and len(hand.cards) == 2:
                hand.blackjack = True
                hand.stood = True
                self.phase = "dealer_reveal"
            else:
                self.phase = "player_turn"
            return rank

        # 4. 내 차례 (숫자 입력 = 히트 / 스플릿 2번째 카드 / 더블 1장)
        if self.phase == "player_turn":
            hand = self.round_state.player_hands[self.round_state.active_hand_idx]
            tag = "더블" if hand.double_pending else "히트"
            self._consume_card(rank, tag)
            hand.cards.append(rank)
            pt, _ = hand.total_info()

            # 스플릿 에이스: 2번째 카드 1장만 받고 자동 스탠드
            if hand.is_split_aces and len(hand.cards) == 2:
                hand.stood = True
                self._advance_after_hand_done()
                return rank

            # 더블 다운 대기 상태였다면 1장 받고 즉시 종료
            if hand.double_pending:
                hand.double_pending = False
                hand.doubled = True
                hand.bet_mult = 2.0
                if pt > 21:
                    hand.busted = True
                else:
                    hand.stood = True
                self._advance_after_hand_done()
                return rank

            # 일반 히트: 21 도달 또는 버스트 시 자동 다음 핸드/딜러 턴 전환
            if pt > 21:
                hand.busted = True
                self._advance_after_hand_done()
            elif pt == 21:
                hand.stood = True
                self._advance_after_hand_done()
            return rank

        # 5. 딜러 턴 (딜러 히든 + 추가 드로우 -> 규칙상 17+/버스트 도달 즉시 자동 판 종료!)
        if self.phase == "dealer_turn":
            tag = "딜러히든" if len(self.round_state.dealer_cards) == 1 else "딜러추가"
            self._consume_card(rank, tag)
            self.round_state.dealer_cards.append(rank)
            if self._dealer_must_stop():
                self._finalize_round_outcomes()
            return rank

        # 6. 딜러 히든 1장 공개 대기 (플레이어 버스트/블랙잭/서렌더 후)
        if self.phase == "dealer_reveal":
            self._consume_card(rank, "딜러히든")
            self.round_state.dealer_cards.append(rank)
            self._finalize_round_outcomes()
            return rank

        return rank

    def perform_action(self, action: PlayerActionLiteral) -> None:
        """플레이어 의사결정 버튼(스탠드/더블/스플릿/서렌더) 또는 다음 판 전환을 처리합니다."""
        if action == "next_round":
            if self.phase == "ready" and not self.round_state.other_cards:
                return
            self._push_history("다음 판 준비")
            if self.phase in ("dealer_reveal", "dealer_turn") and self.round_state.player_hands[0].cards:
                self._finalize_round_outcomes()
            self._start_fresh_round_internal()
            return

        if self.phase != "player_turn":
            raise ValueError("현재 플레이어 선택 단계가 아닙니다.")

        hand = self.round_state.player_hands[self.round_state.active_hand_idx]

        if action == "stand":
            if len(hand.cards) < 2:
                raise ValueError("스플릿 핸드는 2번째 카드를 먼저 받아야 합니다.")
            self._push_history("스탠드 선택")
            hand.stood = True
            self._advance_after_hand_done()
            return

        if action == "double":
            if len(hand.cards) != 2:
                raise ValueError("더블 다운은 2장일 때만 가능합니다.")
            if hand.from_split and not self.rules.das:
                raise ValueError("현재 규칙(DAS 비허용)에서는 스플릿 후 더블이 불가합니다.")
            if hand.double_pending:
                return
            self._push_history("더블 다운 선언")
            hand.double_pending = True
            return

        if action == "surrender":
            if not self.rules.late_surrender:
                raise ValueError("현재 테이블 규칙상 서렌더가 비허용입니다.")
            if len(hand.cards) != 2 or hand.from_split or len(self.round_state.player_hands) > 1:
                raise ValueError("서렌더는 초기 2장 핸드에서만 가능합니다.")
            self._push_history("서렌더 선택")
            hand.surrendered = True
            self._advance_after_hand_done()
            return

        if action == "split":
            if len(hand.cards) != 2:
                raise ValueError("스플릿은 2장일 때만 가능합니다.")
            if RANK_TO_VALUE[hand.cards[0]] != RANK_TO_VALUE[hand.cards[1]]:
                raise ValueError("같은 값의 페어일 때만 스플릿할 수 있습니다.")
            if len(self.round_state.player_hands) >= 4:
                raise ValueError("최대 4핸드까지만 스플릿할 수 있습니다.")
            if hand.is_split_aces:
                raise ValueError("스플릿 에이스는 재스플릿할 수 없습니다.")

            self._push_history("스플릿 실행")
            c1, c2 = hand.cards[0], hand.cards[1]
            is_aces = RANK_TO_VALUE[c1] == 1
            h1 = PlayerHandSlot(cards=[c1], from_split=True, is_split_aces=is_aces)
            h2 = PlayerHandSlot(cards=[c2], from_split=True, is_split_aces=is_aces)
            idx = self.round_state.active_hand_idx
            self.round_state.player_hands[idx:idx + 1] = [h1, h2]
            self.phase = "player_turn"
            return

    def undo(self) -> str | None:
        """스냅샷 기반으로 직전 입력/선택을 100% 정확히 되돌립니다."""
        if not self.history:
            return None
        snap = self.history.pop()
        self.phase = snap["phase"]
        self.counts = snap["counts"]
        self.running_count = snap["running_count"]
        self.cards_dealt = snap["cards_dealt"]
        self.hands_played = snap["hands_played"]
        self.round_state = snap["round_state"]
        self.recent_cards = snap["recent_cards"]
        self._ev_cache_key = None
        return snap["desc"]

    def value_counts(self) -> list[int]:
        vc = [0] * 11
        for r, cnt in self.counts.items():
            vc[RANK_TO_VALUE[r]] += cnt
        return vc

    def _get_cached_shoe_ev(self, val_counts: list[int]) -> float:
        key = (
            tuple(val_counts[1:11]),
            self.rules.bj_payout,
            self.rules.dealer_soft_17,
            self.rules.late_surrender,
            self.rules.das,
        )
        if self._ev_cache_key != key:
            self._ev_cache_val = compute_shoe_ev(val_counts, self.rules, use_basic_strategy=False)
            self._ev_cache_key = key
        return self._ev_cache_val

    def _build_flow_prompt(self) -> dict[str, Any]:
        """현재 상태에서 사용자가 무엇을 누르면 되는지 한 줄 안내와 허용 액션을 생성합니다."""
        hands = self.round_state.player_hands
        active_hand = hands[self.round_state.active_hand_idx]
        multi = len(hands) > 1
        h_prefix = f"핸드 {self.round_state.active_hand_idx + 1} " if multi else ""

        if self.phase == "ready":
            return {
                "step_index": 0,
                "headline": "내 카드 ① 입력",
                "detail": "나온 숫자를 바로 누르면 자동으로 게임 순서대로 진행됩니다. (1=A, 2~9, 0=10/J/Q/K)",
                "available_actions": [],
            }
        if self.phase == "deal_p2":
            return {
                "step_index": 0,
                "headline": "내 카드 ② 입력",
                "detail": "두 번째 내 카드를 입력하세요.",
                "available_actions": [],
            }
        if self.phase == "deal_dealer":
            return {
                "step_index": 0,
                "headline": "딜러 오픈 카드 입력",
                "detail": "딜러의 공개 카드 1장을 입력하면 즉시 EV와 최적 행동이 계산됩니다.",
                "available_actions": [],
            }
        if self.phase == "player_turn":
            if len(active_hand.cards) < 2:
                return {
                    "step_index": 1,
                    "headline": f"{h_prefix}2번째 카드 입력",
                    "detail": "스플릿된 핸드에 새로 받은 카드를 입력하세요.",
                    "available_actions": [],
                }
            if active_hand.double_pending:
                return {
                    "step_index": 1,
                    "headline": f"{h_prefix}더블 다운 카드 1장 입력",
                    "detail": "더블로 받은 카드 1장을 입력하면 자동으로 딜러 차례로 넘어갑니다.",
                    "available_actions": [],
                }
            avail: list[str] = ["stand"]
            if len(active_hand.cards) == 2 and (not active_hand.from_split or self.rules.das):
                avail.append("double")
            if (
                len(active_hand.cards) == 2
                and RANK_TO_VALUE[active_hand.cards[0]] == RANK_TO_VALUE[active_hand.cards[1]]
                and len(hands) < 4
                and not active_hand.is_split_aces
            ):
                avail.append("split")
            if (
                len(active_hand.cards) == 2
                and not active_hand.from_split
                and len(hands) == 1
                and self.rules.late_surrender
            ):
                avail.append("surrender")
            return {
                "step_index": 1,
                "headline": f"{h_prefix}행동 선택 (히트=숫자 바로 입력)",
                "detail": "히트하면 나온 숫자를 바로 누르고, 스탠드(S) · 더블(D) · 스플릿(P) · 서렌더(R)는 키 또는 버튼을 누르세요.",
                "available_actions": avail,
            }
        if self.phase == "dealer_turn":
            if len(self.round_state.dealer_cards) == 1:
                return {
                    "step_index": 2,
                    "headline": "딜러 히든 카드 입력",
                    "detail": f"딜러의 숨겨진 카드를 입력하세요. ({self.rules.dealer_soft_17} 규칙에 맞춰 자동 종료됩니다)",
                    "available_actions": ["next_round"],
                }
            d_vals = [RANK_TO_VALUE[r] for r in self.round_state.dealer_cards]
            dt, ds = evaluate_hand_total(d_vals)
            d_lbl = f"소프트 {dt}" if ds else f"{dt}"
            return {
                "step_index": 2,
                "headline": f"딜러 추가 카드 입력 (현재 {d_lbl})",
                "detail": "딜러가 멈추는 점수(17+ 또는 버스트)에 도달하면 판이 자동으로 마무리됩니다.",
                "available_actions": ["next_round"],
            }
        if self.phase == "dealer_reveal":
            return {
                "step_index": 2,
                "headline": "딜러 히든 카드 입력 (선택) 또는 Enter로 다음 판",
                "detail": "딜러 히든 카드가 공개되면 숫자를 입력하고, 공개되지 않으면 Enter로 바로 다음 판을 시작하세요.",
                "available_actions": ["next_round"],
            }
        # round_over
        return {
            "step_index": 3,
            "headline": f"판 완료 · {self.round_state.summary_text}",
            "detail": "다음 판의 첫 번째 카드를 바로 누르면 이전 판이 자동 정리되고 새 판이 시작됩니다.",
            "available_actions": ["next_round"],
        }

    def get_state(self) -> dict[str, Any]:
        total_initial = 52 * self.rules.num_decks
        remaining_cards = sum(self.counts.values())
        remaining_decks = remaining_cards / 52.0 if remaining_cards > 0 else 0.0
        penetration_pct = (self.cards_dealt / total_initial) * 100.0 if total_initial > 0 else 0.0

        effective_decks = max(remaining_decks, 0.25)
        true_count = self.running_count / effective_decks if remaining_cards > 0 else 0.0

        val_counts = self.value_counts()
        shoe_ev = self._get_cached_shoe_ev(val_counts)
        shoe_ev_pct = shoe_ev * 100.0
        bet_rec = get_bet_recommendation(true_count, shoe_ev_pct)

        buckets = []
        for val, label, ranks_in_bucket in VALUE_BUCKET_LABELS:
            cnt = val_counts[val]
            init_cnt = 4 * self.rules.num_decks * len(ranks_in_bucket)
            prob_pct = (cnt / remaining_cards) * 100.0 if remaining_cards > 0 else 0.0
            base_prob_pct = (init_cnt / total_initial) * 100.0
            delta_pct = prob_pct - base_prob_pct
            buckets.append({
                "value": val,
                "label": label,
                "count": cnt,
                "initial": init_cnt,
                "prob_pct": round(prob_pct, 2),
                "base_prob_pct": round(base_prob_pct, 2),
                "delta_pct": round(delta_pct, 2),
                "hilo": 1 if 2 <= val <= 6 else (0 if 7 <= val <= 9 else -1),
                "breakdown": {r: self.counts[r] for r in ranks_in_bucket},
            })

        active_hand = self.round_state.player_hands[self.round_state.active_hand_idx]
        d_cards = self.round_state.dealer_cards
        d_up_label = d_cards[0] if d_cards else None
        d_up_val = RANK_TO_VALUE[d_up_label] if d_up_label else None
        d_other_vals = [RANK_TO_VALUE[r] for r in d_cards[1:]]

        # 스플릿 핸드에서는 서렌더 불가, DAS 비허용 시 더블 불가 반영
        effective_rules = self.rules
        if active_hand.from_split:
            effective_rules = self.rules.model_copy(update={"late_surrender": False})

        hand_analysis = analyze_in_hand(
            player_values=active_hand.values(),
            dealer_upcard=d_up_val,
            val_counts=val_counts,
            rules=effective_rules,
            dealer_upcard_label=d_up_label,
            dealer_other_values=d_other_vals,
        )

        # 스플릿 후 DAS 비허용인 경우 Double 비활성화 보정
        if active_hand.from_split and not self.rules.das and hand_analysis.ready:
            for act in hand_analysis.actions:
                if act.action == "double":
                    act.available = False
                    act.is_optimal = False
                    act.reason = "규칙상 스플릿 후 더블(DAS) 비허용"
            valid_acts = [a for a in hand_analysis.actions if a.available and a.ev is not None]
            if valid_acts:
                best = max(valid_acts, key=lambda a: a.ev or -999.0)
                for a in hand_analysis.actions:
                    a.is_optimal = a.action == best.action
                hand_analysis.recommended_action = best.action
                hand_analysis.recommended_label_ko = best.label_ko
                hand_analysis.recommended_ev = best.ev

        d_all_vals = [RANK_TO_VALUE[r] for r in d_cards]
        d_tot, d_soft = evaluate_hand_total(d_all_vals) if d_all_vals else (0, False)
        if not d_cards:
            d_label = "-"
        elif d_tot > 21:
            d_label = f"버스트 ({d_tot})"
        elif len(d_cards) == 2 and d_tot == 21:
            d_label = "블랙잭 (21)"
        elif len(d_cards) == 1:
            d_label = f"오픈 {d_cards[0]}"
        else:
            d_label = f"소프트 {d_tot}" if d_soft else f"합계 {d_tot}"

        serialized_hands = []
        for idx, h in enumerate(self.round_state.player_hands):
            pt, ps = h.total_info()
            serialized_hands.append({
                "index": idx,
                "cards": list(h.cards),
                "total": pt,
                "soft": ps,
                "label": h.label(),
                "is_active": idx == self.round_state.active_hand_idx and self.phase == "player_turn",
                "from_split": h.from_split,
                "doubled": h.doubled,
                "double_pending": h.double_pending,
                "surrendered": h.surrendered,
                "stood": h.stood,
                "busted": h.busted,
                "blackjack": h.blackjack,
                "outcome": h.outcome,
            })

        return {
            "rules": self.rules.model_dump(),
            "phase": self.phase,
            "prompt": self._build_flow_prompt(),
            "metrics": {
                "total_initial_cards": total_initial,
                "remaining_cards": remaining_cards,
                "cards_dealt": self.cards_dealt,
                "remaining_decks": round(remaining_decks, 2),
                "penetration_pct": round(penetration_pct, 1),
                "running_count": self.running_count,
                "true_count": round(true_count, 2),
                "player_edge_pct": round(shoe_ev_pct, 3),
                "hands_played": self.hands_played + (1 if self.phase == "round_over" else 0),
            },
            "bet_recommendation": bet_rec,
            "rank_counts": dict(self.counts),
            "buckets": buckets,
            "round": {
                "player_hands": serialized_hands,
                "active_hand_idx": self.round_state.active_hand_idx,
                "dealer_cards": list(d_cards),
                "dealer_label": d_label,
                "dealer_total": d_tot,
                "dealer_bust": d_tot > 21,
                "other_cards": list(self.round_state.other_cards),
                "summary_text": self.round_state.summary_text,
                "summary_tone": self.round_state.summary_tone,
            },
            "hand_analysis": hand_analysis.model_dump(),
            "can_undo": len(self.history) > 0,
            "recent_cards": list(self.recent_cards[-16:]),
        }
