// Studio's page. It asks the server for the state several times a second and draws it.
"use strict";

const $ = (id) => document.getElementById(id);
const POLL_DELAY = 120; // milliseconds
const SPEEDS = [
  // [seconds per step, name]
  [2.5, "Slowest"],
  [1.5, "Slow"],
  [0.8, "Normal"],
  [0.35, "Fast"],
  [0.1, "Faster"],
  [0, "Max"],
];
const SUIT_SIGNS = { c: "♣", d: "♦", h: "♥", s: "♠" };
const ENOUGH_HANDS = 200; // before this it is too early to name targets
const ENOUGH_ACTIONS = 100; // before this it is too early to describe how a bot plays

let config; // sliders, defaults and bots: fetched once
let state; // what the server last sent
let settings; // the sliders' current values
let sendTimer;

// ------------------------------------------------------------------ text

const ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" };
const escapeHtml = (text) => String(text).replace(/[&<>"]/g, (c) => ESCAPES[c]);
const capitalise = (text) => text[0].toUpperCase() + text.slice(1);
const count = (x) => x.toLocaleString("en");
const hands = (x) => `${count(x)} hand${x === 1 ? "" : "s"}`;
const percent = (x) => (x === null ? "–" : (x * 100).toFixed(0) + "%");

function number(x, digits = 1) {
  const options = { minimumFractionDigits: digits, maximumFractionDigits: digits };
  return (x < 0 ? "−" : "") + Math.abs(x).toLocaleString("en", options);
}

const signed = (x, digits = 1) => (x > 0 ? "+" : "") + number(x, digits);
const seatDot = (seat) => dot(`var(--s${seat})`);
const dot = (color) => `<span class="dot" style="background:${color}"></span>`;

function tile(name, value, note) {
  const noteHtml = note === undefined ? "" : `<span class="small dim">${note}</span>`;
  return `<div class="tile"><span class="small dim">${name}</span><b>${value}</b>${noteHtml}</div>`;
}

function showMessage(text) {
  $("msg").textContent = text || "";
  $("msg").style.display = text ? "block" : "none";
}

// Only touch the page when something really changed, so clicks, focus and animations survive.
const drawn = {};
function put(id, html) {
  if (drawn[id] === html) return false;
  drawn[id] = html;
  $(id).innerHTML = html;
  return true;
}

// ------------------------------------------------------------------ talking to the server

async function getJson(path) {
  const reply = await fetch(path);
  if (!reply.ok) throw Error(`${path} failed`);
  return reply.json();
}

async function send(command) {
  try {
    const reply = await fetch("/api/command", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(command),
    });
    const data = await reply.json();
    if (!reply.ok) throw Error(data.error);
    return true;
  } catch (error) {
    showMessage("That did not work: " + error.message);
    return false;
  }
}

async function poll() {
  try {
    state = await getJson("/api/state");
    draw();
    const message = $("msg").textContent;
    if (state.error) {
      showMessage(`The simulation stopped: ${state.error}. Press Restart.`);
    } else if (message.startsWith("Lost") || message.startsWith("The sim")) {
      showMessage();
    }
  } catch (error) {
    showMessage("Lost contact with studio.py. Is it still running in your terminal?");
    console.error(error);
  }
  setTimeout(poll, POLL_DELAY);
}

// ------------------------------------------------------------------ sliders

// The server describes each slider as a list, in this order.
function readSlider([key, index, label, low, high, step, unit, help]) {
  return { key, index, label, low, high, step, unit, help };
}

const getSetting = (from, { key, index }) => (index === null ? from[key] : from[key][index]);

function setSetting({ key, index }, value) {
  if (index === null) settings[key] = value;
  else settings[key][index] = value;
}

function formatSetting(value, unit) {
  if (unit === "pot") return `${Math.round(value * 100)}% pot`;
  if (unit === "%") return `${Math.round(value * 100)}%`;
  if (unit === "memory") return `~${Math.round(1 / (1 - value))} actions`;
  if (unit === "sims") return `${value} hands`;
  return value.toFixed(2);
}

let sliders = []; // readSlider() plus the input and output elements

function buildSliders() {
  const helpHtml = (help) => (help ? `<p class="small dim">${help}</p>` : "");
  const sliderHtml = (slider, id) => `<div class="slider">
      <label class="top" for="slider${id}">
        <span>${slider.label}</span><output id="value${id}"></output>
      </label>
      <input type="range" id="slider${id}"
        min="${slider.low}" max="${slider.high}" step="${slider.step}">
      ${helpHtml(slider.help)}
    </div>`;
  const all = [];
  const groups = config.groups.map((group) => {
    const contents = group.sliders.map((raw) => {
      all.push(readSlider(raw));
      return sliderHtml(all.at(-1), all.length - 1);
    });
    return `<details ${group.open ? "open" : ""}><summary>${group.title}</summary>
      ${helpHtml(group.help)}${contents.join("")}</details>`;
  });
  $("sliders").innerHTML = groups.join("");

  sliders = all.map((slider, id) => ({
    ...slider,
    input: $(`slider${id}`),
    output: $(`value${id}`),
  }));
  for (const slider of sliders) {
    slider.input.oninput = () => {
      setSetting(slider, +slider.input.value);
      drawSliders();
      sendSettingsSoon();
    };
  }
}

function drawSliders() {
  for (const slider of sliders) {
    const value = getSetting(settings, slider);
    const changed = Math.abs(value - getSetting(config.defaults, slider)) > slider.step / 2;
    slider.input.value = value;
    slider.output.textContent = formatSetting(value, slider.unit);
    slider.input.setAttribute("aria-valuetext", slider.output.textContent);
    slider.input.parentElement.classList.toggle("changed", changed);
  }
}

// Wait until the slider stops moving for a moment.
function sendSettingsSoon() {
  $("saved").textContent = "Playing with these settings. Not saved yet.";
  clearTimeout(sendTimer);
  sendTimer = setTimeout(sendSettings, 90);
}

function sendSettings() {
  clearTimeout(sendTimer);
  return send({ do: "settings", settings });
}

// ------------------------------------------------------------------ the table

function cardHtml(card) {
  if (!card) return '<div class="card back"></div>';
  const color = "dh".includes(card[1]) ? "red" : "";
  const rank = card[0] === "T" ? "10" : card[0];
  return `<div class="card ${color}">${rank}<br>${SUIT_SIGNS[card[1]]}</div>`;
}

// A place on the oval. Smaller scales are nearer the middle. The main bot is at the bottom.
function placeOnTable(seat, scaleX, scaleY) {
  const angle = Math.PI / 2 + (seat * 2 * Math.PI) / state.seats.length;
  const place = (share, margin) => `calc(50% + (50% - ${margin}px) * ${share.toFixed(3)})`;
  const left = place(Math.cos(angle) * scaleX, state.seats.length > 5 ? 66 : 82);
  const top = place(Math.sin(angle) * scaleY, 66);
  return `left:${left};top:${top}`;
}

// Empty seats, filled in one by one so a card only animates when it changes.
function buildTable() {
  for (const id in drawn) {
    if (/^(pot|board|cards|box|chip)/.test(id)) delete drawn[id];
  }
  $("table").className = "panel table" + (state.seats.length > 5 ? " big" : "");
  const seats = state.seats.map(
    (_, i) => `<div class="seat" style="${placeOnTable(i, 1, 1)}" id="seat${i}">
        <div class="cards" id="cards${i}"></div><div class="box" id="box${i}"></div>
      </div>
      <div class="chip" style="${placeOnTable(i, 0.66, 0.53)}" id="chip${i}"></div>`,
  );
  $("table").innerHTML = `<div class="felt"></div>
    <div class="mid"><div class="pot" id="pot"></div><div class="board" id="board"></div></div>
    ${seats.join("")}`;
}

function drawTable() {
  if (drawn.seatCount !== state.seats.length) {
    drawn.seatCount = state.seats.length;
    buildTable();
  }
  put("pot", `Pot ${number(state.pot)} bb`);
  const slot = '<div class="card slot"></div>';
  const board = [0, 1, 2, 3, 4].map((i) => (state.board[i] ? cardHtml(state.board[i]) : slot));
  put("board", board.join(""));
  state.seats.forEach(drawSeat);
}

function drawSeat(player, seat) {
  const acting = state.actor === seat;
  const classes = `seat ${acting ? "turn" : ""} ${player.folded ? "folded" : ""}`;
  $("seat" + seat).className = classes;

  const over = state.stage === "end";
  const visible = seat === 0 || $("peek").checked || (over && player.shown);
  put("cards" + seat, player.cards.map((card) => cardHtml(visible ? card : null)).join(""));

  let status = escapeHtml(player.last) || (acting ? "Thinking…" : "");
  if (player.won) {
    const won = player.won > 0;
    status = `<span class="${won ? "up" : "down"}">
      ${won ? "Won" : "Lost"} ${number(Math.abs(player.won))}</span>`;
  }
  const odds = state.odds[seat];
  const oddsHtml = `<span class="odds" title="True chance of winning at showdown">
    ${percent(odds)}</span>`;
  put(
    "box" + seat,
    `<div class="name">${seatDot(seat)}${escapeHtml(player.name)}</div>
    <div class="small dim">${number(player.stack)} bb</div>
    <div class="small last">${status}</div>
    ${$("peek").checked && odds !== null ? oddsHtml : ""}
    ${player.dealer ? '<span class="btn" title="Dealer">D</span>' : ""}`,
  );
  $("chip" + seat).style.display = player.bet ? "" : "none";
  put("chip" + seat, number(player.bet));
}

// ------------------------------------------------------------------ the last decision

function drawDecision() {
  const decision = state.evs;
  if (!decision) {
    put("evs", '<p class="dim">Waiting for its turn.</p>');
    put("evhead", "");
    put("odds", "");
    return;
  }
  const fixedPlan =
    state.main === "Hybrid" &&
    state.seats.length >= config.fullTable &&
    decision.street === "Preflop";
  put(
    "evhead",
    `${decision.street}, pot ${number(decision.pot)} bb. Bars show expected big blinds won or lost.` +
      (fixedPlan
        ? " Before the flop it follows BalancedBot, so it may not pick the longest bar."
        : ""),
  );
  put(
    "odds",
    tile("Its win estimate", percent(decision.equity)) +
      tile("Needs to call", decision.need ? percent(decision.need) : "Free") +
      tile("True odds now", state.odds[0] === null ? "Folded" : percent(state.odds[0])),
  );
  put("evs", optionBars(decision));
}

function optionBars({ options, chosen: [chosenKind, chosenRaise] }) {
  const values = options.map((option) => option.ev).filter((value) => value !== null);
  const low = Math.min(0, ...values);
  const high = Math.max(0, ...values);
  const span = high - low || 1;
  const zero = (-low / span) * 100; // where 0 is, in percent of the width
  return options
    .map((option) => {
      if (option.ev === null) {
        return `<div class="ev dim" title="Too few reads on this opponent to bluff this big">
          <span>${option.label}</span><span class="small">ruled out</span>
          <span class="val">–</span></div>`;
      }
      const chosen =
        option.kind === chosenKind && (option.kind !== "raise" || option.to === chosenRaise);
      const width = (Math.abs(option.ev) / span) * 100;
      const negative = option.ev < 0;
      const left = negative ? zero - width : zero;
      const corners = negative ? "4px 0 0 4px" : "0 4px 4px 0";
      return `<div class="ev ${chosen ? "pick" : ""}">
        <span>${option.label}</span>
        <span class="track">
          <span class="bar" style="left:${left}%;width:${width}%;border-radius:${corners}"></span>
          <span class="zero" style="left:${zero}%"></span>
        </span>
        <span class="val">${chosen ? "✓ " : ""}${signed(option.ev)}</span>
      </div>`;
    })
    .join("");
}

// ------------------------------------------------------------------ the winnings chart

const CHART = { height: 220, left: 52, right: 12, top: 8, bottom: 24 };
let chart; // how to turn hands into places, for the mouse
let mouseX = null; // over the chart, or null

// About four round numbers between low and high.
function axisTicks(low, high) {
  const rough = (high - low) / 4 || 1;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((k) => k * power).find((size) => size >= rough);
  const ticks = [];
  for (let x = Math.ceil(low / step) * step; x <= high + 1e-9; x += step) {
    ticks.push(Math.round(x * 100) / 100);
  }
  return ticks;
}

function chartLines() {
  const { curves, fair } = state.stats;
  if ($("view").value === "all") {
    return state.seats.map((player, seat) => ({
      name: player.name,
      color: `var(--s${seat})`,
      values: curves[seat],
    }));
  }
  return [
    { name: "Actual", color: "var(--s0)", values: curves[0] },
    { name: "Luck removed", color: "var(--fair)", values: fair },
  ];
}

function drawChart() {
  const stats = state.stats;
  const width = Math.max(320, $("chart").clientWidth);
  const names = state.seats.map((player) => player.name);
  const key = [stats.hands, width, stats.changes.length, $("view").value, names].join();
  if (drawn.chart === key) return;
  drawn.chart = key;

  const lines = chartLines();
  const legend = lines.map(
    ({ name, color }) =>
      `<span style="margin-right:14px;white-space:nowrap">${dot(color)}${escapeHtml(name)}</span>`,
  );
  put("legend", legend.join(""));

  const values = lines.flatMap((line) => line.values);
  let low = Math.min(0, ...values);
  let high = Math.max(0, ...values);
  if (high - low < 10) {
    high += 5;
    low -= 5;
  }
  const { height, left, right, top, bottom } = CHART;
  const total = Math.max(1, stats.hands);
  const toX = (hand) => left + (hand / total) * (width - left - right);
  const toY = (value) => top + ((high - value) / (high - low)) * (height - top - bottom);
  chart = { toX, total, width, lines };

  const label = 'fill="var(--ink2)" font-size="11"';
  const grid = axisTicks(low, high).map(
    (tick) => `
      <line x1="${left}" x2="${width - right}" y1="${toY(tick)}" y2="${toY(tick)}"
        stroke="var(--${tick ? "grid" : "axis"})"/>
      <text x="${left - 8}" y="${toY(tick) + 4}" text-anchor="end" ${label}>${number(tick, 0)}</text>`,
  );
  const changes = stats.changes.map(
    (hand) => `<line x1="${toX(hand)}" x2="${toX(hand)}" y1="${top}" y2="${height - bottom}"
      stroke="var(--ink2)" stroke-dasharray="6 4" opacity=".6"/>`,
  );
  const curves = lines.map(({ color, values }) => {
    const points = stats.x.map((hand, i) => `${toX(hand).toFixed(1)},${toY(values[i]).toFixed(1)}`);
    return `<polyline fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round"
      stroke-linecap="round" points="${points.join(" ")}"/>`;
  });
  curves.reverse(); // so the main bot is drawn on top

  $("chart").innerHTML = `
    <svg viewBox="0 0 ${width} ${height}" role="img"
      aria-label="Cumulative winnings per player; the table below has the values">
      ${grid.join("")}${changes.join("")}${curves.join("")}
      <text x="${left}" y="${height - 6}" ${label}>0</text>
      <text x="${width - right}" y="${height - 6}" text-anchor="end" ${label}>
        ${hands(stats.hands)}</text>
      <line id="cross" y1="${top}" y2="${height - bottom}" stroke="var(--ink2)"
        visibility="hidden"/>
    </svg><div id="tip"></div>`;
  if (mouseX !== null) drawTooltip();
}

function drawTooltip() {
  const tip = $("tip");
  const cross = $("cross");
  const points = state.stats.x;
  if (!tip || !state.stats.hands) return;
  if (mouseX === null) {
    tip.style.display = "none";
    cross.setAttribute("visibility", "hidden");
    return;
  }
  const { left, right } = CHART;
  const hand = ((mouseX - left) / (chart.width - left - right)) * chart.total;
  const distance = (i) => Math.abs(points[i] - hand);
  const nearest = points.reduce((best, _, i) => (distance(i) < distance(best) ? i : best), 0);

  const x = chart.toX(points[nearest]);
  cross.setAttribute("x1", x);
  cross.setAttribute("x2", x);
  cross.setAttribute("visibility", "visible");
  const rows = chart.lines.map(
    ({ name, color, values }) =>
      `<div>${dot(color)}${escapeHtml(name)} ${signed(values[nearest])}</div>`,
  );
  tip.innerHTML = `<b>Hand ${count(points[nearest])}</b>${rows.join("")}`;
  tip.style.display = "block";
  const onRight = x > chart.width / 2;
  tip.style.left = (onRight ? x - tip.offsetWidth - 12 : x + 12) + "px";
}

// ------------------------------------------------------------------ results

function describeLuck(luck) {
  if (Math.abs(luck) < 1) return "about even";
  return luck > 0 ? "ran above the odds" : "ran below the odds";
}

function drawResults() {
  const { stats, hero } = state;
  const me = stats.players[0];
  const [rate, margin] = me.fair;
  const tiles = [
    tile("Profit", `${signed(me.total, 0)} bb`, `over ${hands(stats.hands)}`),
    tile(
      "bb/100, luck removed",
      rate === null ? "–" : signed(rate),
      margin === null ? "" : `±${number(margin)} margin`,
    ),
    tile("Hands won", percent(me.won), `even share is ${percent(1 / state.seats.length)}`),
    tile("Showdowns won", percent(me.showsWon), `of ${count(me.shows)}`),
    tile("All-in luck", `${signed(me.luck, 0)} bb`, describeLuck(me.luck)),
    tile("Cards dealt", percent(hero.cards), "average strength, 50% is normal"),
    tile("Best and worst hand", `${signed(hero.best, 0)} / ${signed(hero.worst, 0)}`, "bb"),
  ];
  put("tiles", tiles.join(""));
  const since =
    `Since your last slider change: ${signed(hero.since ?? 0)} bb/100 ` +
    `over ${count(stats.sinceHands)} hands, luck removed.`;
  put("since", hero.since === null ? "" : since);
  put("stats", playersTable(stats.players));
}

function playersTable(players) {
  const rateHtml = ([rate, margin]) => {
    if (rate === null) return "–";
    if (margin === null) return signed(rate);
    return `${signed(rate)} <span class="dim small">±${number(margin)}</span>`;
  };
  const rows = players.map(
    (player, seat) => `<tr>
      <td>${seatDot(seat)}${escapeHtml(player.name)}</td>
      <td>${signed(player.total)}</td>
      <td>${signed(player.luck)}</td>
      <td>${rateHtml(player.fair)}</td>
      <td>${percent(player.won)}</td>
      <td>${percent(player.showsWon)}</td>
    </tr>`,
  );
  return `<table>
    <tr><th>Player</th><th>Profit, bb</th><th>All-in luck, bb</th><th>bb/100, luck removed</th>
      <th>Hands won</th><th>Showdowns won</th></tr>
    ${rows.join("")}</table>`;
}

// ------------------------------------------------------------------ who to target

function verdict([rate, margin]) {
  if (state.stats.hands < ENOUGH_HANDS) return { text: "Too early", style: "dim" };
  if (rate - margin > 0) return { text: "✓ Target", style: "up" };
  if (rate + margin < 0) return { text: "✗ Avoid", style: "down" };
  return { text: "Unclear", style: "dim" };
}

function describeRead(read) {
  if (!read || read.actions_seen < ENOUGH_ACTIONS) return "Still learning how it plays.";
  const leaks = read.leaks.map((leak) => escapeHtml(capitalise(leak))).join(". ");
  return `Folds to ${Math.round(read.fold_to_bet * 100)}% of bets. ${leaks}.`;
}

function drawTargets() {
  const seatOf = (name) => state.seats.findIndex((player) => player.name === name);
  const targets = state.targets.map((target) => {
    const [rate, margin] = target.fair;
    const { text, style } = verdict(target.fair);
    return `<div class="read">
      <div style="display:flex;justify-content:space-between;gap:8px">
        <b>${seatDot(seatOf(target.name))}${escapeHtml(target.name)}</b>
        <span class="tag ${style}">${text}</span>
      </div>
      <div>${rate === null ? "–" : signed(rate)}
        <span class="dim small">${margin === null ? "" : "±" + number(margin)}</span></div>
      <div class="small dim">${describeRead(target.read)}</div>
    </div>`;
  });
  put("reads", targets.join(""));
}

// ------------------------------------------------------------------ testing your settings

function drawTest() {
  const test = state.test;
  $("test").disabled = test.state === "running";
  put("testvs", "Against: " + state.opponents.map(escapeHtml).join(", "));
  put("result", testResult(test));
}

function testResult(test) {
  if (test.state === "idle") return "";
  if (test.state === "failed") return `<p>Test failed: ${escapeHtml(test.error)}</p>`;
  if (test.state === "running") {
    return `<progress max="${test.total}" value="${test.done}" style="width:100%"></progress>
      <p class="small dim">${test.done} of ${test.total} matches finished</p>`;
  }
  const rows = [
    ["Yours", test.mine],
    ["Defaults", test.default],
    ["Difference", test.diff],
  ].map(
    ([name, [rate, margin]]) =>
      `<tr><td>${name}</td><td>${signed(rate)}</td><td>±${number(margin)}</td></tr>`,
  );
  const outOfDate =
    JSON.stringify(test.settings) !== JSON.stringify(state.settings) ||
    test.opponents.join() !== state.opponents.join() ||
    test.main !== state.main;
  return `<p><b>${testVerdict(test.diff)}</b></p>
    <table><tr><th></th><th>bb/100</th><th>95% margin</th></tr>${rows.join("")}</table>
    ${outOfDate ? '<p class="small dim">You have changed something since this test.</p>' : ""}`;
}

function testVerdict([difference, margin]) {
  if (difference === 0 && margin === 0) {
    return "These are the default settings, so the results are identical.";
  }
  if (difference - margin > 0) return "✓ Your settings did better.";
  if (difference + margin < 0) return "✗ Your settings did worse.";
  return "No clear difference. The gap is within the margin of error.";
}

// ------------------------------------------------------------------ choosing the bots

function buildBotPicker() {
  $("main").innerHTML = config.mains
    .map((name) => `<option ${state.main === name ? "selected" : ""}>${name}</option>`)
    .join("");
  $("main").onchange = (event) => send({ do: "main", name: event.target.value });

  const kinds = Object.keys(config.opponents);
  const picked = Object.fromEntries(kinds.map((kind) => [kind, 0])); // how many of each
  for (const kind of state.opponents) picked[kind]++;
  const pickedList = () => kinds.flatMap((kind) => Array(picked[kind]).fill(kind));

  const amounts = Array.from(
    { length: config.seats },
    (_, i) => `<option value="${i + 1}">×${i + 1}</option>`,
  );
  $("opps").innerHTML = kinds
    .map(
      (kind, i) => `<div class="pick">
        <label><input type="checkbox" id="bot${i}">
          <span>${escapeHtml(kind)}<br>
            <span class="small dim">${escapeHtml(config.opponents[kind])}</span></span></label>
        <select id="amount${i}" aria-label="How many ${escapeHtml(kind)}">${amounts.join("")}</select>
      </div>`,
    )
    .join("");

  const draw = () => {
    kinds.forEach((kind, i) => {
      $("bot" + i).checked = picked[kind] > 0;
      $("amount" + i).value = picked[kind] || 1;
      $("amount" + i).style.visibility = picked[kind] ? "visible" : "hidden";
    });
    const total = pickedList().length;
    const playing = pickedList().sort().join() === [...state.opponents].sort().join();
    const possible = total >= 2 && total <= config.seats;
    $("seat").disabled = !possible || playing;
    $("seat").className = $("seat").disabled ? "" : "main";
    if (total < 2) {
      $("picked").textContent = "Tick at least two bots.";
    } else if (!possible) {
      $("picked").textContent = `${total} bots is too many. The table fits ${config.seats}.`;
    } else {
      $("picked").textContent =
        `${total} bots, ${total + 1} players at the table. ` +
        (playing ? "Playing now." : "Not started yet.");
    }
  };
  const pickAll = (choose) => () => {
    for (const kind of kinds) picked[kind] = choose(picked[kind]);
    draw();
  };

  kinds.forEach((kind, i) => {
    $("bot" + i).onchange = (event) => {
      picked[kind] = event.target.checked ? 1 : 0;
      draw();
    };
    $("amount" + i).onchange = (event) => {
      picked[kind] = +event.target.value;
      draw();
    };
  });
  $("all").onclick = pickAll((amount) => amount || 1);
  $("none").onclick = pickAll(() => 0);
  $("seat").onclick = async () => {
    const opponents = pickedList();
    if (await send({ do: "opponents", kinds: opponents })) {
      showMessage();
      state.opponents = opponents;
      draw();
    }
  };
  draw();
}

// ------------------------------------------------------------------ the whole page

function drawControls() {
  $("handno").textContent = "Hand " + count(state.hand);
  $("play").textContent = state.paused ? "Play" : "Pause";
  if (document.activeElement !== $("speed")) {
    const distance = (i) => Math.abs(SPEEDS[i][0] - state.delay);
    $("speed").value = SPEEDS.reduce((best, _, i) => (distance(i) < distance(best) ? i : best), 0);
  }
  $("speedname").textContent = SPEEDS[$("speed").value][1];
}

function drawLog() {
  const lines = state.log.map(([street, player, action], i) => {
    const newStreet = !i || state.log[i - 1][0] !== street;
    const heading = newStreet ? `<div class="dim small">${street}</div>` : "";
    return `${heading}<div>${escapeHtml(player)}: ${escapeHtml(action)}</div>`;
  });
  if (put("log", lines.join(""))) $("log").scrollTop = $("log").scrollHeight;
}

function draw() {
  drawControls();
  drawTable();
  drawDecision();
  drawChart();
  drawResults();
  drawTargets();
  drawTest();
  drawLog();
}

$("play").onclick = () => send({ do: state.paused ? "play" : "pause" });
$("step").onclick = () => send({ do: "step" });
$("restart").onclick = async () => {
  if (await send({ do: "restart" })) showMessage();
};
$("speed").oninput = (event) => {
  const [delay, name] = SPEEDS[event.target.value];
  $("speedname").textContent = name;
  send({ do: "speed", delay });
};
$("test").onclick = async () => {
  if (await sendSettings()) send({ do: "test" });
};
$("reset").onclick = () => {
  settings = structuredClone(config.defaults);
  drawSliders();
  sendSettingsSoon();
};
$("save").onclick = async () => {
  if ((await sendSettings()) && (await send({ do: "save" }))) {
    $("saved").textContent = "Saved to saved/my_settings.json.";
  }
};
$("view").onchange = drawChart;
$("chart").onpointermove = (event) => {
  mouseX = event.clientX - $("chart").getBoundingClientRect().left;
  drawTooltip();
};
$("chart").onpointerleave = () => {
  mouseX = null;
  drawTooltip();
};

async function start() {
  try {
    config = await getJson("/api/config");
    state = await getJson("/api/state");
  } catch {
    showMessage("Could not reach studio.py. Start it, then reload this page.");
    return;
  }
  settings = structuredClone(state.settings);
  $("testn").textContent = count(config.testHands);
  buildSliders();
  drawSliders();
  buildBotPicker();
  poll();
}

start();
