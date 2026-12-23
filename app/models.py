"""Pydantic 데이터 모델 및 테이블 규칙 정의."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


RankLiteral = Literal["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "T"]
PhaseLiteral = Literal[
    "ready",          # 베팅 전 (다음 입력 = 내 카드 1)
    "deal_p2",        # 내 카드 1 입력됨 (다음 입력 = 내 카드 2)
    "deal_dealer",    # 내 카드 2장 입력됨 (다음 입력 = 딜러 오픈 카드)
    "player_turn",    # EV 분석 활성화 (숫자 입력 = 히트 / S=스탠드 / D=더블 / P=스플릿 / R=서렌더)
    "dealer_turn",    # 딜러 히든 및 추가 드로우 (규칙 S17/H17에 따라 17+ 또는 버스트 시 자동 종료)
    "dealer_reveal",  # 플레이어 버스트/블랙잭/서렌더 후 딜러 히든 1장 공개(선택) 또는 Enter로 다음 판
    "round_over",     # 판 자동 종료 (결과 표시, 숫자 입력 시 자동으로 새 판 시작)
]
InputModeLiteral = Literal["auto", "shoe"]
PlayerActionLiteral = Literal["stand", "double", "split", "surrender", "next_round"]


class TableRules(BaseModel):
    num_decks: Literal[6, 8] = 6
    bj_payout: Literal["3:2", "6:5"] = "3:2"
    dealer_soft_17: Literal["S17", "H17"] = "S17"
    late_surrender: bool = True
    das: bool = True

    @property
    def bj_multiplier(self) -> float:
        return 1.5 if self.bj_payout == "3:2" else 1.2

    @property
    def is_h17(self) -> bool:
        return self.dealer_soft_17 == "H17"


class RulesUpdateRequest(BaseModel):
    num_decks: Literal[6, 8] | None = None
    bj_payout: Literal["3:2", "6:5"] | None = None
    dealer_soft_17: Literal["S17", "H17"] | None = None
    late_surrender: bool | None = None
    das: bool | None = None


class CardInputRequest(BaseModel):
    card: RankLiteral
    mode: InputModeLiteral = "auto"


class PlayerActionRequest(BaseModel):
    action: PlayerActionLiteral


class ResetRequest(BaseModel):
    num_decks: Literal[6, 8] | None = None


class ActionEvaluation(BaseModel):
    action: Literal["hit", "stand", "double", "split", "surrender"]
    label_ko: str
    ev: float | None = None
    available: bool = True
    reason: str | None = None
    is_optimal: bool = False
    is_basic_strategy: bool = False


class HandAnalysis(BaseModel):
    ready: bool
    status: Literal["waiting", "active", "blackjack", "bust", "twenty_one"] = "waiting"
    player_total: int = 0
    player_soft: bool = False
    player_label: str = ""
    dealer_upcard: str | None = None
    dealer_total: int = 0
    dealer_soft: bool = False
    recommended_action: str | None = None
    recommended_label_ko: str | None = None
    recommended_ev: float | None = None
    basic_strategy_action: str | None = None
    basic_strategy_label_ko: str | None = None
    is_deviation: bool = False
    ev_gain_over_basic: float = 0.0
    actions: list[ActionEvaluation] = Field(default_factory=list)
    dealer_distribution: dict[str, float] = Field(default_factory=dict)
    method_note: str = ""
