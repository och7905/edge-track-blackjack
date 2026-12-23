/* EdgeTrack Blackjack 프론트엔드 — 자동 게임 진행 상태 동기화 & 단축키 */

(() => {
  "use strict";

  const RANKS = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"];
  const HILO_MAP = {
    "2": 1, "3": 1, "4": 1, "5": 1, "6": 1,
    "7": 0, "8": 0, "9": 0,
    "10": -1, "J": -1, "Q": -1, "K": -1, "A": -1,
  };
  const SHORTCUT_HINT = {
    "A": "1", "2": "2", "3": "3", "4": "4", "5": "5",
    "6": "6", "7": "7", "8": "8", "9": "9",
    "10": "0", "J": "0", "Q": "0", "K": "0",
  };

  const ACTION_BTN_META = {
    stand: { label: "스탠드", key: "S" },
    double: { label: "더블 다운", key: "D" },
    split: { label: "스플릿", key: "P" },
    surrender: { label: "서렌더", key: "R" },
    next_round: { label: "다음 판 비우기", key: "Enter" },
  };

  let appState = null;
  let inputMode = "auto"; // "auto" | "shoe"
  let busy = false;
  let toastTimer = null;

  const $ = (id) => document.getElementById(id);

  function showToast(msg, isError = false) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden", "toast-error");
    if (isError) el.classList.add("toast-error");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 2200);
  }

  async function apiRequest(url, options = {}) {
    if (busy) return null;
    busy = true;
    try {
      const res = await fetch(url, {
        headers: { "Content-Type": "application/json" },
        ...options,
      });
      const data = await res.json();
      if (!res.ok) {
        showToast(data.detail || "요청 처리 중 오류가 발생했습니다.", true);
        return null;
      }
      return data;
    } catch (err) {
      showToast("로컬 서버와 통신할 수 없습니다.", true);
      return null;
    } finally {
      busy = false;
    }
  }

  function formatSigned(val, decimals = 0, suffix = "") {
    const num = Number(val);
    const sign = num > 0 ? "+" : "";
    return `${sign}${num.toFixed(decimals)}${suffix}`;
  }

  function renderRules(rules) {
    document.querySelectorAll(".seg-btn").forEach((btn) => {
      const key = btn.dataset.rule;
      const val = btn.dataset.value;
      btn.classList.toggle("active", String(rules[key]) === val);
    });
  }

  function renderKPIs(state) {
    const m = state.metrics;
    const rec = state.bet_recommendation;

    $("kpi-remaining-cards").textContent = String(m.remaining_cards);
    $("kpi-total-cards").textContent = `/ ${m.total_initial_cards}장`;
    $("kpi-remaining-decks").textContent = `${m.remaining_decks.toFixed(2)} 덱`;
    $("kpi-penetration").textContent = `소진 ${m.penetration_pct.toFixed(1)}%`;
    $("kpi-penetration-bar").style.width = `${Math.min(100, m.penetration_pct)}%`;
    $("kpi-hands-played").textContent = `진행 ${m.hands_played}판`;
    $("kpi-dealt-count").textContent = `누적 입력 ${m.cards_dealt}장`;

    const rcEl = $("kpi-rc");
    rcEl.textContent = formatSigned(m.running_count, 0);
    rcEl.classList.toggle("text-pos", m.running_count > 0);
    rcEl.classList.toggle("text-neg", m.running_count < 0);

    const tcEl = $("kpi-tc");
    tcEl.textContent = formatSigned(m.true_count, 2);
    tcEl.classList.toggle("text-pos", m.true_count >= 2.0);
    tcEl.classList.toggle("text-warn", m.true_count >= 1.0 && m.true_count < 2.0);
    tcEl.classList.toggle("text-neg", m.true_count <= -1.0);

    const edgeEl = $("kpi-edge");
    edgeEl.textContent = formatSigned(m.player_edge_pct, 2, "%");
    edgeEl.classList.toggle("text-pos", m.player_edge_pct > 0);
    edgeEl.classList.toggle("text-neg", m.player_edge_pct < -0.15);
    edgeEl.classList.toggle("text-warn", m.player_edge_pct >= -0.15 && m.player_edge_pct <= 0);

    $("kpi-edge-note").textContent =
      m.player_edge_pct > 0
        ? "양(+)의 기댓값 (+EV 구간)"
        : m.player_edge_pct > -0.15
        ? "손익분기점 부근 (EV ≈ 0%)"
        : "음(-)의 기댓값 구간";

    const sigCard = $("bet-signal-card");
    sigCard.classList.remove("signal-entry", "signal-neutral", "signal-wait");
    if (rec.is_entry) sigCard.classList.add("signal-entry");
    else if (rec.signal === "neutral") sigCard.classList.add("signal-neutral");
    else sigCard.classList.add("signal-wait");

    $("bet-mult-badge").textContent = rec.multiplier_label;
    $("bet-badge-title").textContent = rec.badge;
    $("bet-guidance").textContent = rec.guidance;

    document.querySelectorAll(".spread-step").forEach((step) => {
      const isAct = step.dataset.level === rec.signal;
      step.classList.toggle("active", isAct);
      step.classList.toggle("is-pos", isAct && rec.is_entry);
    });
  }

  function renderFlowAndPrompt(state) {
    const p = state.prompt;
    const stepIdx = p.step_index;

    document.querySelectorAll(".flow-step").forEach((el) => {
      const s = Number(el.dataset.step);
      el.classList.toggle("active", s === stepIdx);
      el.classList.toggle("done", s < stepIdx);
    });

    const banner = $("prompt-banner");
    const badge = $("prompt-mode-badge");
    const toggleBtn = $("btn-toggle-mode");
    const toggleLabel = $("mode-toggle-label");

    banner.classList.remove("is-pos", "is-neg", "is-shoe-mode");
    if (inputMode === "shoe") {
      banner.classList.add("is-shoe-mode");
      badge.textContent = "타 좌석 차감";
      badge.className = "mode-badge mode-shoe";
      $("prompt-headline").textContent = "타 좌석 / 관전 카드 슈 차감 모드";
      $("prompt-detail").textContent =
        "현재 입력하는 카드는 내 핸드에 넣지 않고 잔여 슈에서만 차감합니다. Tab 또는 버튼을 다시 누르면 자동 진행으로 복귀합니다.";
      toggleBtn.classList.add("is-shoe-mode");
      toggleLabel.textContent = "자동 진행 복귀";
    } else {
      badge.textContent = "자동 진행";
      badge.className = "mode-badge mode-auto";
      $("prompt-headline").textContent = p.headline;
      $("prompt-detail").textContent = p.detail;
      toggleBtn.classList.remove("is-shoe-mode");
      toggleLabel.textContent = "타 좌석 차감";

      if (state.phase === "round_over") {
        if (state.round.summary_tone === "pos") banner.classList.add("is-pos");
        else if (state.round.summary_tone === "neg") banner.classList.add("is-neg");
      }
    }
  }

  function createCardChip(rank, cls = "") {
    const el = document.createElement("span");
    el.className = `card-chip ${cls}`.trim();
    el.textContent = rank;
    return el;
  }

  function renderTableBoard(state) {
    const r = state.round;
    const phase = state.phase;

    const pWrap = $("player-board-wrap");
    const dWrap = $("dealer-board-wrap");
    pWrap.classList.toggle(
      "is-turn",
      inputMode === "auto" && (phase === "ready" || phase === "deal_p2" || phase === "player_turn")
    );
    dWrap.classList.toggle(
      "is-turn",
      inputMode === "auto" && (phase === "deal_dealer" || phase === "dealer_turn" || phase === "dealer_reveal")
    );

    // 내 카드 영역 (단일 핸드 / 스플릿 멀티 핸드 모두 지원)
    const pContainer = $("player-hands-container");
    pContainer.innerHTML = "";
    const hands = r.player_hands;

    if (hands.length === 1) {
      const h = hands[0];
      const overall = $("player-overall-badge");
      overall.textContent = h.label;
      overall.classList.remove("is-bust", "is-bj");
      if (h.busted) overall.classList.add("is-bust");
      if (h.blackjack) overall.classList.add("is-bj");

      const slot = document.createElement("div");
      slot.className = "card-slots";
      if (h.cards.length === 0) {
        slot.innerHTML = '<span class="slot-placeholder">나온 숫자키(1~9, 0)를 누르면 내 카드 ①부터 자동 입력됩니다</span>';
      } else {
        h.cards.forEach((c) => slot.appendChild(createCardChip(c)));
      }
      pContainer.appendChild(slot);
    } else {
      $("player-overall-badge").textContent = `스플릿 (${hands.length}핸드)`;
      $("player-overall-badge").classList.remove("is-bust", "is-bj");
      hands.forEach((h, idx) => {
        const row = document.createElement("div");
        row.className = `split-hand-row${h.is_active ? " is-active-hand" : ""}`;

        const left = document.createElement("div");
        left.className = "card-slots";
        h.cards.forEach((c) => left.appendChild(createCardChip(c)));

        const right = document.createElement("div");
        right.className = "split-hand-meta";
        const tag = h.is_active ? "▶ 진행중" : h.outcome ? h.outcome.toUpperCase() : h.stood ? "스탠드" : "대기";
        right.innerHTML = `<span>핸드 ${idx + 1}</span><span class="total-badge mono${h.busted ? " is-bust" : ""}">${h.label}</span><span class="muted">${tag}</span>`;

        row.append(left, right);
        pContainer.appendChild(row);
      });
    }

    // 딜러 카드 영역
    const dSlot = $("dealer-cards-slot");
    dSlot.innerHTML = "";
    const dBadge = $("dealer-total-badge");
    dBadge.textContent = r.dealer_label;
    dBadge.classList.toggle("is-bust", r.dealer_bust);

    if (r.dealer_cards.length === 0) {
      dSlot.innerHTML = '<span class="slot-placeholder">내 카드 2장 입력 후 3번째 입력이 딜러 오픈 카드로 들어갑니다</span>';
    } else {
      r.dealer_cards.forEach((c, idx) => {
        dSlot.appendChild(createCardChip(c, idx === 0 ? "" : "card-chip-dealer-hidden"));
      });
    }

    // 타 좌석 카드 스트립
    const otherStrip = $("other-cards-strip");
    const otherList = $("other-cards-list");
    if (r.other_cards && r.other_cards.length > 0) {
      otherStrip.classList.remove("hidden");
      otherList.innerHTML = "";
      r.other_cards.forEach((c) => otherList.appendChild(createCardChip(c, "card-chip-sm")));
    } else {
      otherStrip.classList.add("hidden");
    }
  }

  function renderActionBar(state) {
    const avail = state.prompt.available_actions || [];
    const bar = $("action-bar");
    const btns = $("action-buttons");
    const hint = $("action-bar-hint");

    if (avail.length === 0) {
      bar.classList.add("hidden");
      return;
    }

    bar.classList.remove("hidden");
    btns.innerHTML = "";

    const recAct = state.hand_analysis && state.hand_analysis.ready ? state.hand_analysis.recommended_action : null;

    if (state.phase === "player_turn") {
      hint.textContent =
        recAct === "hit"
          ? "최대 EV 행동: 히트(Hit) — 추가 카드를 숫자키로 바로 입력하세요"
          : "히트(Hit)는 숫자키 바로 입력 · 그 외 행동은 버튼 또는 단축키 선택";
    } else if (state.phase === "dealer_reveal") {
      hint.textContent = "딜러 히든 카드가 공개되면 숫자 입력 · 없으면 Enter로 바로 다음 판";
    } else if (state.phase === "dealer_turn") {
      hint.textContent = "딜러 카드를 숫자키로 입력하세요 (17+ 또는 버스트 시 자동 판 종료)";
    } else {
      hint.textContent = "바로 다음 판 숫자를 눌러 새 판을 시작하거나, 테이블만 먼저 비울 수 있습니다";
    }

    avail.forEach((act) => {
      const meta = ACTION_BTN_META[act];
      if (!meta) return;
      const btn = document.createElement("button");
      btn.type = "button";
      const isOpt = state.phase === "player_turn" && recAct === act;
      btn.className = `btn${isOpt ? " btn-optimal" : act === "next_round" ? " btn-primary" : ""}`;
      btn.innerHTML = `<span>${meta.label}</span><kbd>${meta.key}</kbd>`;
      btn.addEventListener("click", () => submitAction(act));
      btns.appendChild(btn);
    });
  }

  function renderEVAndSpread(state) {
    const ha = state.hand_analysis;
    const evPanel = $("ev-result-panel");
    const spreadPanel = $("spread-panel");
    const showEV = ha && ha.ready && state.phase !== "ready";

    evPanel.classList.toggle("hidden", !showEV);
    spreadPanel.classList.toggle("hidden", state.phase === "player_turn");

    if (!showEV) return;

    const recName = $("rec-action-name");
    const recEv = $("rec-action-ev");
    const bsName = $("basic-action-name");
    const devBadge = $("deviation-badge");
    const listEl = $("action-ev-list");
    const distBox = $("dealer-dist-box");

    recName.textContent = ha.recommended_label_ko || "-";
    recName.className = ha.status === "bust" ? "text-neg" : "text-pos";

    if (ha.recommended_ev !== null && ha.recommended_ev !== undefined) {
      recEv.classList.remove("hidden");
      recEv.textContent = `EV ${formatSigned(ha.recommended_ev, 4)}`;
      recEv.className = `rec-ev-pill mono ${ha.recommended_ev >= 0 ? "text-pos" : "text-neg"}`;
    } else {
      recEv.classList.add("hidden");
    }

    bsName.textContent = ha.basic_strategy_label_ko || "-";
    if (ha.is_deviation) {
      devBadge.classList.remove("hidden");
      devBadge.textContent = `전략 편차 (+${ha.ev_gain_over_basic.toFixed(4)} EV)`;
    } else {
      devBadge.classList.add("hidden");
    }

    listEl.innerHTML = "";
    if (ha.actions && ha.actions.length > 0) {
      const availEvs = ha.actions.filter((a) => a.available && a.ev !== null).map((a) => a.ev);
      const minEv = Math.min(...availEvs, -1.0);
      const maxEv = Math.max(...availEvs, 0.5);
      const span = Math.max(0.2, maxEv - minEv);

      ha.actions.forEach((act) => {
        const row = document.createElement("div");
        row.className = "action-row";
        if (act.is_optimal) row.classList.add("is-optimal");
        if (!act.available) row.classList.add("is-disabled");

        const nameCell = document.createElement("div");
        nameCell.className = "action-name-cell";
        nameCell.innerHTML = `<span class="action-name">${act.label_ko}</span>`;
        if (act.is_optimal) nameCell.innerHTML += '<span class="mini-tag mini-tag-opt">최적</span>';
        if (act.is_basic_strategy) nameCell.innerHTML += '<span class="mini-tag mini-tag-bs">기본전략</span>';

        const midCell = document.createElement("div");
        if (act.available && act.ev !== null) {
          const pct = Math.max(6, Math.min(100, ((act.ev - minEv) / span) * 100));
          midCell.innerHTML = `<div class="action-bar-track"><div class="action-bar-fill" style="width:${pct.toFixed(1)}%"></div></div>`;
        } else {
          midCell.innerHTML = `<span class="action-reason">${act.reason || "선택 불가"}</span>`;
        }

        const valCell = document.createElement("div");
        valCell.className = "action-ev-val mono";
        if (act.available && act.ev !== null) {
          valCell.textContent = formatSigned(act.ev, 4);
          if (act.ev > 0) valCell.classList.add("text-pos");
          else if (act.ev < -0.5) valCell.classList.add("text-neg");
        } else {
          valCell.textContent = "—";
          valCell.classList.add("muted");
        }

        row.append(nameCell, midCell, valCell);
        listEl.appendChild(row);
      });
    }

    const dist = ha.dealer_distribution || {};
    if (Object.keys(dist).length > 0) {
      distBox.classList.remove("hidden");
      $("dealer-bust-highlight").textContent = `딜러 버스트 확률 ${dist.bust.toFixed(1)}%`;
      const grid = $("dealer-dist-grid");
      grid.innerHTML = "";
      [
        ["17", "17"], ["18", "18"], ["19", "19"],
        ["20", "20"], ["21", "21"], ["bust", "버스트"],
      ].forEach(([key, label]) => {
        const cell = document.createElement("div");
        cell.className = `dist-cell${key === "bust" ? " is-bust-cell" : ""}`;
        cell.innerHTML = `<span class="dist-cell-label">${label}</span><span class="dist-cell-val mono">${Number(dist[key] || 0).toFixed(1)}%</span>`;
        grid.appendChild(cell);
      });
    } else {
      distBox.classList.add("hidden");
    }
  }

  function renderKeypad(state) {
    const pad = $("card-keypad");
    pad.innerHTML = "";
    RANKS.forEach((rank) => {
      const rem = state.rank_counts[rank] ?? 0;
      const hilo = HILO_MAP[rank];
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "key-card";
      btn.disabled = rem <= 0;
      btn.title = `${rank} 입력 (잔여 ${rem}장, 단축키 ${SHORTCUT_HINT[rank]})`;

      const hiloClass = hilo > 0 ? "h-pos" : hilo < 0 ? "h-neg" : "h-zero";
      const hiloText = hilo > 0 ? "+1" : hilo < 0 ? "-1" : "0";

      btn.innerHTML = `
        <span class="key-hilo ${hiloClass}">${hiloText}</span>
        <span class="key-rank">${rank}</span>
        <span class="key-rem">${rem}</span>
        <span class="key-shortcut-hint">[${SHORTCUT_HINT[rank]}]</span>
      `;
      btn.addEventListener("click", () => submitCard(rank));
      pad.appendChild(btn);
    });
  }

  function renderRecentTape(state) {
    const el = $("recent-cards-list");
    el.innerHTML = "";
    const recent = state.recent_cards || [];
    if (recent.length === 0) {
      el.innerHTML = '<span class="muted">아직 입력된 카드가 없습니다.</span>';
      return;
    }
    recent.forEach((item, idx) => {
      const chip = document.createElement("span");
      chip.className = `recent-chip${idx === recent.length - 1 ? " is-latest" : ""}`;
      chip.textContent = item.tag ? `${item.rank}·${item.tag}` : item.rank;
      el.appendChild(chip);
    });
  }

  function renderShoeBuckets(state) {
    const grid = $("bucket-grid");
    grid.innerHTML = "";
    let tenBucket = null;

    state.buckets.forEach((b) => {
      if (b.value === 10) tenBucket = b;
      const row = document.createElement("div");
      row.className = `bucket-row${b.value === 10 ? " is-ten-row" : ""}`;

      const dotCls = b.hilo > 0 ? "dot-low" : b.hilo < 0 ? "dot-high" : "dot-mid";
      const ratioPct = b.initial > 0 ? (b.count / b.initial) * 100 : 0;
      const deltaClass = b.delta_pct > 0.15 ? "text-pos" : b.delta_pct < -0.15 ? "text-neg" : "";

      row.innerHTML = `
        <div class="bucket-label-cell">
          <i class="dot ${dotCls}"></i>
          <span>${b.value === 10 ? "10" : b.label}</span>
        </div>
        <div class="bucket-bar-track" title="초기 대비 ${ratioPct.toFixed(1)}% 잔존">
          <div class="bucket-bar-fill" style="width: ${ratioPct.toFixed(1)}%"></div>
        </div>
        <div class="bucket-count mono">${b.count}/${b.initial}</div>
        <div class="bucket-prob mono">${b.prob_pct.toFixed(2)}%</div>
        <div class="bucket-delta mono ${deltaClass}">${formatSigned(b.delta_pct, 2, "%")}</div>
      `;
      grid.appendChild(row);
    });

    if (tenBucket) {
      $("ten-total-badge").textContent = `${tenBucket.count} / ${tenBucket.initial}장 (${tenBucket.prob_pct.toFixed(2)}%)`;
      const tenGrid = $("ten-breakdown-grid");
      tenGrid.innerHTML = "";
      ["10", "J", "Q", "K"].forEach((r) => {
        const cnt = tenBucket.breakdown[r] ?? 0;
        const cell = document.createElement("div");
        cell.className = "ten-mini-cell";
        cell.innerHTML = `<strong>${r}</strong><span>${cnt}장</span>`;
        tenGrid.appendChild(cell);
      });
    }
  }

  function renderAll(state) {
    if (!state || !state.prompt || !state.round) {
      $("prompt-headline").textContent = "서버 재시작이 필요합니다 (구버전 백엔드 연결됨)";
      $("prompt-detail").textContent =
        "터미널에서 실행 중인 기존 python run.py를 Ctrl+C로 종료한 뒤 다시 python run.py를 실행하고 새로고침해 주세요.";
      showToast("기존 python run.py 서버를 종료 후 재시작해 주세요.", true);
      return;
    }
    appState = state;
    renderRules(state.rules);
    renderKPIs(state);
    renderFlowAndPrompt(state);
    renderTableBoard(state);
    renderActionBar(state);
    renderEVAndSpread(state);
    renderKeypad(state);
    renderRecentTape(state);
    renderShoeBuckets(state);
    $("btn-undo").disabled = !state.can_undo;
  }

  // ── API 호출 ──
  async function loadState() {
    const data = await apiRequest("/api/state");
    if (data) renderAll(data);
  }

  async function submitCard(cardCode) {
    const data = await apiRequest("/api/card", {
      method: "POST",
      body: JSON.stringify({ card: cardCode, mode: inputMode }),
    });
    if (data) renderAll(data);
  }

  async function submitAction(action) {
    if (inputMode === "shoe") inputMode = "auto";
    const data = await apiRequest("/api/action", {
      method: "POST",
      body: JSON.stringify({ action }),
    });
    if (data) renderAll(data);
  }

  async function undoLast() {
    const data = await apiRequest("/api/undo", { method: "POST" });
    if (data) {
      renderAll(data);
      if (data.undone_desc) showToast(`되돌림: ${data.undone_desc}`);
    }
  }

  async function resetShoe() {
    if (appState && appState.metrics.cards_dealt > 0) {
      if (!window.confirm("현재 슈 기록을 모두 초기화하고 새 슈를 시작할까요?")) return;
    }
    inputMode = "auto";
    const data = await apiRequest("/api/reset", {
      method: "POST",
      body: JSON.stringify({}),
    });
    if (data) {
      renderAll(data);
      showToast(`새 슈(${data.rules.num_decks}덱)가 셔플되었습니다.`);
    }
  }

  async function updateRule(key, rawValue) {
    let value = rawValue;
    if (key === "num_decks") value = Number(rawValue);
    if (key === "late_surrender" || key === "das") value = rawValue === "true";

    if (key === "num_decks" && appState && appState.rules.num_decks !== value && appState.metrics.cards_dealt > 0) {
      if (!window.confirm(`덱 수를 ${value}덱으로 변경하면 현재 슈가 초기화됩니다. 계속할까요?`)) return;
    }

    const data = await apiRequest("/api/rules", {
      method: "POST",
      body: JSON.stringify({ [key]: value }),
    });
    if (data) renderAll(data);
  }

  function toggleMode() {
    inputMode = inputMode === "auto" ? "shoe" : "auto";
    if (appState) {
      renderFlowAndPrompt(appState);
      renderTableBoard(appState);
    }
  }

  function bindEvents() {
    document.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => updateRule(btn.dataset.rule, btn.dataset.value));
    });

    $("btn-undo").addEventListener("click", undoLast);
    $("btn-reset").addEventListener("click", resetShoe);
    $("btn-toggle-mode").addEventListener("click", toggleMode);

    window.addEventListener("keydown", (e) => {
      if (!appState) return;
      const tag = e.target && e.target.tagName ? e.target.tagName.toLowerCase() : "";
      if (tag === "input" || tag === "textarea" || tag === "select") return;
      if (e.altKey || e.metaKey) return;

      const code = e.code || "";
      const k = (e.key || "").toLowerCase();

      // Undo: Ctrl+Z / Z(한글 ㅋ 포함) / Backspace
      if ((e.ctrlKey && (code === "KeyZ" || k === "z")) || (!e.ctrlKey && (code === "KeyZ" || k === "z" || e.key === "Backspace"))) {
        if (appState.can_undo) {
          e.preventDefault();
          undoLast();
        }
        return;
      }
      if (e.ctrlKey) return;

      // 숫자키 1..9, 0 (상단 숫자키 + 우측 넘패드 + 한글 IME 상태 모두 지원)
      if (code === "Digit1" || code === "Numpad1" || e.key === "1") { e.preventDefault(); submitCard("A"); return; }
      if (code === "Digit0" || code === "Numpad0" || e.key === "0") { e.preventDefault(); submitCard("T"); return; }
      for (let n = 2; n <= 9; n++) {
        if (code === `Digit${n}` || code === `Numpad${n}` || e.key === String(n)) {
          e.preventDefault();
          submitCard(String(n));
          return;
        }
      }

      // Tab -> 타 좌석 차감 모드 토글
      if (e.key === "Tab" || code === "Tab") {
        e.preventDefault();
        toggleMode();
        return;
      }

      // 플레이어 액션 단축키 (한글 IME 상태에서도 물리 키 code로 정상 동작)
      const avail = appState.prompt.available_actions || [];
      if ((code === "KeyS" || k === "s") && avail.includes("stand")) { e.preventDefault(); submitAction("stand"); return; }
      if ((code === "KeyD" || k === "d") && avail.includes("double")) { e.preventDefault(); submitAction("double"); return; }
      if ((code === "KeyP" || k === "p") && avail.includes("split")) { e.preventDefault(); submitAction("split"); return; }
      if ((code === "KeyR" || k === "r") && avail.includes("surrender")) { e.preventDefault(); submitAction("surrender"); return; }

      // Enter -> 딜러 공개 스킵 또는 다음 판 비우기
      if ((e.key === "Enter" || code === "Enter" || code === "NumpadEnter") && avail.includes("next_round")) {
        e.preventDefault();
        submitAction("next_round");
      }
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    loadState();
  });
})();
