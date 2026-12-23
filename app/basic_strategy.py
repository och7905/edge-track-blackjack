"""다중 덱(6D/8D) 기본 전략(Basic Strategy) 엔진.

S17 / H17, DAS 허용 여부, Late Surrender 허용 여부를 반영한 표준 기본 전략을 반환합니다.
"""

from __future__ import annotations

from app.models import TableRules

ACTION_LABELS_KO: dict[str, str] = {
    "hit": "히트 (Hit)",
    "stand": "스탠드 (Stand)",
    "double": "더블 다운 (Double)",
    "split": "스플릿 (Split)",
    "surrender": "서렌더 (Surrender)",
}


def evaluate_hand_total(values: list[int]) -> tuple[int, bool]:
    """카드 값(A=1, 2..9, T=10) 목록에서 (최적 합계, 소프트 여부)를 계산합니다."""
    total = sum(values)
    has_ace = 1 in values
    if has_ace and total + 10 <= 21:
        return total + 10, True
    return total, False


def get_basic_strategy_action(
    player_values: list[int],
    dealer_upcard: int,
    rules: TableRules,
) -> str:
    """현재 핸드와 테이블 규칙에 대한 기본 전략 액션을 반환합니다.

    반환값: 'hit' | 'stand' | 'double' | 'split' | 'surrender'
    """
    if not player_values:
        return "hit"

    total, is_soft = evaluate_hand_total(player_values)
    if total >= 21:
        return "stand"

    is_two_cards = len(player_values) == 2
    is_pair = is_two_cards and (player_values[0] == player_values[1])
    can_double = is_two_cards
    can_surrender = is_two_cards and rules.late_surrender
    h17 = rules.is_h17
    das = rules.das
    d = dealer_upcard  # 1 (Ace), 2..10

    # 1. Late Surrender 체크 (초기 2장 핸드)
    if can_surrender:
        if is_pair and player_values[0] == 8 and h17 and d == 1:
            return "surrender"
        if not is_soft and not is_pair:
            if total == 16 and d in (9, 10, 1):
                return "surrender"
            if total == 15 and (d == 10 or (h17 and d == 1)):
                return "surrender"
            if total == 17 and h17 and d == 1:
                return "surrender"

    # 2. Pair Split 체크 (초기 2장 페어)
    if is_pair:
        r = player_values[0]
        if r == 1:  # A, A
            return "split"
        if r == 10:  # 10, 10
            return "stand"
        if r == 9:  # 9, 9
            if d in (2, 3, 4, 5, 6, 8, 9):
                return "split"
            return "stand"
        if r == 8:  # 8, 8
            return "split"
        if r == 7:  # 7, 7
            if 2 <= d <= 7:
                return "split"
        if r == 6:  # 6, 6
            if (3 <= d <= 6) or (das and d == 2):
                return "split"
        if r == 4:  # 4, 4
            if das and d in (5, 6):
                return "split"
        if r in (2, 3):  # 2,2 / 3,3
            if (4 <= d <= 7) or (das and d in (2, 3)):
                return "split"
        # 5, 5 및 위 조건에 해당하지 않는 페어는 아래 Hard 규칙으로 처리

    # 3. Soft Totals (A를 11로 계산 중인 상태)
    if is_soft:
        if total >= 20:
            return "stand"
        if total == 19:
            if h17 and d == 6 and can_double:
                return "double"
            return "stand"
        if total == 18:
            if h17:
                if 2 <= d <= 6:
                    return "double" if can_double else "stand"
                if d in (7, 8):
                    return "stand"
                return "hit"
            else:
                if 3 <= d <= 6:
                    return "double" if can_double else "stand"
                if d in (2, 7, 8):
                    return "stand"
                return "hit"
        if total == 17:
            if 3 <= d <= 6 and can_double:
                return "double"
            return "hit"
        if total in (15, 16):
            if 4 <= d <= 6 and can_double:
                return "double"
            return "hit"
        if total in (13, 14):
            if d in (5, 6) and can_double:
                return "double"
            return "hit"
        return "hit"

    # 4. Hard Totals
    if total >= 17:
        return "stand"
    if 13 <= total <= 16:
        return "stand" if 2 <= d <= 6 else "hit"
    if total == 12:
        return "stand" if 4 <= d <= 6 else "hit"
    if total == 11:
        if can_double and (h17 or d != 1):
            return "double"
        return "hit"
    if total == 10:
        if can_double and 2 <= d <= 9:
            return "double"
        return "hit"
    if total == 9:
        if can_double and 3 <= d <= 6:
            return "double"
        return "hit"
    return "hit"
