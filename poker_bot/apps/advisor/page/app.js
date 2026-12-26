// Advisor's page. `hand` is what you have entered; `state` is what the server works out from it.
"use strict";

const $ = (id) => document.getElementById(id);
const ME = 0; // your seat
const SUIT_SIGNS = { s: "♠", h: "♥", d: "♦", c: "♣" };
const SUIT_NAMES = { s: "spades", h: "hearts", d: "diamonds", c: "clubs" };
const RANKS = [..."AKQJT98765432"];
const BOARD_CARDS = { preflop: 0, flop: 3, turn: 4, river: 5 };
const MAX_PLAYERS = 10;
const ENOUGH_ACTIONS = 30; // before this it is too early to describe how someone plays

let hand = loadHand();
let state = null;
let winners = []; // seats picked as winners at the end of the hand
let showing = null; // seat whose shown cards are being entered
let busy = false; // waiting for the server

// ------------------------------------------------------------------ text

const ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" };
const escapeHtml = (text) => String(text).replace(/[&<>"]/g, (c) => ESCAPES[c]);
const roundCents = (x) => Math.round(x * 100) / 100;
const amount = (x) => roundCents(x).toLocaleString("en", { maximumFractionDigits: 2 });
const capitalise = (text) => text[0].toUpperCase() + text.slice(1);
const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

function signed(x) {
  const sign = x > 0 ? "+" : x < 0 ? "−" : "";
  return sign + Math.abs(x).toFixed(1);
}

const cardRank = (card) => (card[0] === "T" ? "10" : card[0]);
const cardColor = (card) => ("hd".includes(card[1]) ? "red" : "");
const cardFace = (card) => `${cardRank(card)}<br>${SUIT_SIGNS[card[1]]}`;

function cardHtml(card) {
  if (!card) return '<div class="card slot"></div>';
  return `<div class="card ${cardColor(card)}">${cardFace(card)}</div>`;
}

function showMessage(text) {
  $("msg").textContent = text || "";
  $("msg").style.display = text ? "block" : "none";
}

// ------------------------------------------------------------------ the hand

function newTable() {
  const opponents = [1, 2, 3, 4, 5].map((i) => ({ name: `Opponent ${i}`, stack: 200 }));
  return {
    players: [{ name: "You", stack: 200 }, ...opponents],
    sb: 1,
    bb: 2,
    ante: 0,
    button: 0, // seat with the dealer button
    hole: [], // like ["As", "Kd"]
    board: [],
    actions: [], // {kind: "fold" | "call" (also means check) | "raise", to: total for a raise}
    shown: {}, // seat: cards shown at the end
    bot: "Hybrid",
    stack: 200, // for new players and anyone who runs out
  };
}

function clearCards(hand) {
  hand.hole = [];
  hand.board = [];
  hand.actions = [];
  hand.shown = {};
}

function loadHand() {
  try {
    const saved = JSON.parse(localStorage.advisor);
    if (saved.players) return saved;
  } catch {
    // nothing saved yet
  }
  return newTable();
}

async function post(path, body) {
  let reply;
  try {
    reply = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch {
    throw Error("Lost contact with advisor.py. Is it still running in your terminal?");
  }
  const data = await reply.json();
  if (!reply.ok) throw Error(data.error);
  return data;
}

// Every change is tried on the server first. If it is not legal, nothing changes.
async function change(edit, message) {
  if (busy) return;
  busy = true;
  const edited = structuredClone(hand);
  edit(edited);
  try {
    state = await post("/api/state", edited);
    hand = edited;
    localStorage.advisor = JSON.stringify(hand);
    showMessage(message);
  } catch (error) {
    showMessage(error.message);
  }
  busy = false;
  draw();
}

const refresh = () => change(() => {});
const started = () => hand.actions.length > 0;

function record(kind, to) {
  const action = to === undefined ? { kind } : { kind, to };
  change((hand) => hand.actions.push(action));
}

function forgetResult() {
  winners = [];
  showing = null;
}

// ------------------------------------------------------------------ setting up the table

function drawSetup() {
  const count = hand.players.length;
  $("count").textContent = count - 1;
  $("less").disabled = started() || count <= 2;
  $("more").disabled = started() || count >= MAX_PLAYERS;
  $("lock").textContent = started() ? "Opponents and position are locked until the next hand." : "";

  const myPosition = (count - hand.button) % count; // seats after the button
  $("pos").innerHTML = state.positions
    .map((name, i) => `<option value="${i}" ${i === myPosition ? "selected" : ""}>${name}</option>`)
    .join("");
  $("pos").disabled = started();
  $("bot").value = hand.bot;
  for (const [id, value] of [
    ["sb", hand.sb],
    ["bb", hand.bb],
    ["ante", hand.ante],
    ["all", hand.stack],
  ]) {
    if (document.activeElement !== $(id)) $(id).value = value;
  }
  drawPlayerList();
}

function drawPlayerList() {
  const list = $("who");
  const contents = JSON.stringify([hand.players, started()]);
  if (list.dataset.contents === contents) return; // keep the field being typed in
  list.dataset.contents = contents;
  list.innerHTML = hand.players.map(playerRow).join("");
}

function playerRow(player, seat) {
  const name = escapeHtml(player.name);
  const locked = started() || hand.players.length <= 2 ? "disabled" : "";
  const remove = `<button data-remove="${seat}" title="Remove ${name}"
    aria-label="Remove ${name}" ${locked}>&times;</button>`;
  return `<div class="who">
    <input data-seat="${seat}" data-field="name" maxlength="24" value="${name}"
      aria-label="Name of player ${seat + 1}">
    <input data-seat="${seat}" data-field="stack" type="number" min="0" step="any"
      value="${player.stack}" aria-label="${name}'s stack">
    ${seat === ME ? "" : remove}
  </div>`;
}

function addPlayer() {
  change((hand) => {
    const taken = new Set(hand.players.map((p) => p.name.toLowerCase()));
    let number = hand.players.length;
    while (taken.has(`opponent ${number}`)) number++;
    hand.players.push({ name: `Opponent ${number}`, stack: hand.stack });
  });
}

function removePlayer(seat) {
  change((hand) => {
    hand.players.splice(seat, 1);
    if (hand.button >= seat) hand.button = Math.max(0, hand.button - 1);
  });
}

// ------------------------------------------------------------------ the table

// A place on the oval. Smaller scales are nearer the middle. Your seat is at the bottom.
function placeOnTable(seat, scaleX, scaleY) {
  const angle = Math.PI / 2 + (seat * 2 * Math.PI) / hand.players.length;
  const place = (share, margin) => `calc(50% + (50% - ${margin}px) * ${share.toFixed(3)})`;
  const left = place(Math.cos(angle) * scaleX, innerWidth < 620 ? 50 : 68);
  const top = place(Math.sin(angle) * scaleY, 76);
  return `left:${left};top:${top}`;
}

function drawTable() {
  const board = [0, 1, 2, 3, 4].map((i) => cardHtml(hand.board[i])).join("");
  const seats = state.players.map((player, seat) => seatHtml(player, seat) + betHtml(player, seat));
  $("table").innerHTML = `
    <div class="felt"></div>
    <div class="mid">
      <div class="pot">Pot ${amount(state.pot)}</div>
      <div class="cards">${board}</div>
    </div>
    ${seats.join("")}`;
}

function seatHtml(player, seat) {
  const acting = state.actor === seat;
  const classes = `seat ${acting ? "turn" : ""} ${player.folded ? "folded" : ""}`;
  const cards = seat === ME ? myCardsHtml() : (hand.shown[seat] || []).map(cardHtml).join("");
  const dealer = '<span class="btn" title="Dealer button">D</span>';
  return `<div class="${classes}" style="${placeOnTable(seat, 1, 1)}">
    <div class="cards">${cards}</div>
    <div class="box">
      <div class="name">${escapeHtml(player.name)}</div>
      <div class="small dim">${player.position}</div>
      <div class="small">${amount(player.stack)}</div>
      <div class="small last dim">${escapeHtml(player.last) || (acting ? "To act" : "")}</div>
      ${seat === hand.button % hand.players.length ? dealer : ""}
    </div>
  </div>`;
}

// Your own cards are buttons: clicking one takes it back.
function myCardsHtml() {
  return [0, 1]
    .map((i) => {
      const card = hand.hole[i];
      if (!card) return cardHtml(null);
      return `<button class="card ${cardColor(card)}" data-hole="${i}"
        title="Change this card">${cardFace(card)}</button>`;
    })
    .join("");
}

function betHtml(player, seat) {
  if (!player.bet) return "";
  return `<div class="chip" style="${placeOnTable(seat, 0.62, 0.5)}">${amount(player.bet)}</div>`;
}

// ------------------------------------------------------------------ the suggestion

function drawAdvice() {
  const advice = state.advice;
  $("advice").hidden = !advice;
  if (!advice) return;
  const reasons = advice.why.map((reason) => `<li>${escapeHtml(reason)}</li>`).join("");
  $("advice").innerHTML = `
    <span class="dim">Suggestion</span>
    <div class="big">${advice.label}</div>
    <ul>${reasons}</ul>
    <p class="small dim" style="margin-bottom:4px">Estimated value of each option, in big blinds</p>
    ${optionBars(withoutRepeats(advice.options))}
    <button class="main" id="do" style="margin-top:12px">I did this: ${advice.label}</button>`;
  $("do").onclick = () =>
    advice.kind === "raise" ? record("raise", advice.to) : record(advice.kind);
}

// Two raises can round to the same amount. Keep the chosen one, or else the first.
function withoutRepeats(options) {
  return options.filter((option) => {
    const same = options.filter((other) => other.label === option.label);
    return option === (same.find((other) => other.chosen) || same[0]);
  });
}

function optionBars(options) {
  const values = options.map((option) => option.ev).filter((value) => value !== null);
  const low = Math.min(0, ...values);
  const high = Math.max(0, ...values);
  const span = high - low || 1;
  const zero = (-low / span) * 100; // where 0 is, in percent of the width
  return options
    .map((option) => {
      if (option.ev === null) {
        return `<div class="ev dim"><span>${option.label}</span>
          <span class="small">too risky without better reads</span><span class="val">–</span></div>`;
      }
      const width = (Math.abs(option.ev) / span) * 100;
      const negative = option.ev < 0;
      const left = negative ? zero - width : zero;
      const corners = negative ? "4px 0 0 4px" : "0 4px 4px 0";
      return `<div class="ev ${option.chosen ? "pick" : ""}">
        <span>${option.label}</span>
        <span class="track">
          <span class="bar" style="left:${left}%;width:${width}%;border-radius:${corners}"></span>
          <span class="zero" style="left:${zero}%"></span>
        </span>
        <span class="val">${option.chosen ? "✓ " : ""}${signed(option.ev)}</span>
      </div>`;
    })
    .join("");
}

// ------------------------------------------------------------------ recording what happens

const STOP_BUTTON =
  '<button id="next" style="margin-top:10px">Stop here and start the next hand</button>';

function drawActions() {
  if (state.over) drawResult();
  else if (state.need) drawCardsNeeded();
  else drawMoves();
  if ($("next")) $("next").onclick = finishHand;
}

function drawCardsNeeded() {
  const cards = state.need === "flop" ? "cards" : "card";
  const text =
    hand.hole.length < 2
      ? `Pick your own cards first, then the ${state.need}.`
      : `Pick the ${cards} below.`;
  $("act").innerHTML = `<h2>Next: the ${state.need}</h2><p class="dim">${text}</p>
    ${state.players[ME].folded ? STOP_BUTTON : ""}`;
}

function drawMoves() {
  const myTurn = state.actor === ME;
  const name = escapeHtml(hand.players[state.actor].name);
  let title = myTurn ? "Your turn" : `${name} to act`;
  if (myTurn && state.advice) title = "Or record something else you did";
  const pickCards =
    '<p class="dim" style="margin-bottom:10px">Pick your two cards below to get a suggestion.</p>';
  const everyoneFolds = `<button id="folds">Everyone folds to me (${state.foldsToMe})</button>`;

  $("act").innerHTML = `<h2>${title}</h2>
    ${myTurn && hand.hole.length < 2 ? pickCards : ""}
    <div class="row">
      <button id="fold">Fold</button>
      <button id="call">${state.toCall ? "Call " + amount(state.toCall) : "Check"}</button>
      ${state.foldsToMe ? everyoneFolds : ""}
    </div>
    ${state.min === null ? "" : raiseHtml()}
    ${state.players[ME].folded ? STOP_BUTTON : ""}`;

  $("fold").onclick = () => record("fold");
  $("call").onclick = () => record("call");
  if (state.foldsToMe) $("folds").onclick = recordFoldsToMe;
  if (state.min !== null) connectRaise();
}

function recordFoldsToMe() {
  const folds = Array.from({ length: state.foldsToMe }, () => ({ kind: "fold" }));
  change((hand) => hand.actions.push(...folds));
}

function raiseHtml() {
  const potRaise = (share) => {
    const raise = roundCents(state.top + share * (state.pot + state.toCall));
    return Math.min(state.max, Math.max(state.min, raise));
  };
  const shortcuts = [
    ["Min", state.min],
    ["½ pot", potRaise(0.5)],
    ["¾ pot", potRaise(0.75)],
    ["Pot", potRaise(1)],
    ["All in", state.max],
  ];
  const buttons = shortcuts.map(([name, to]) => `<button data-raise="${to}">${name}</button>`);
  return `<div class="row" style="margin-top:10px">
      <button id="raise">${state.top ? "Raise to" : "Bet"}</button>
      <input id="to" type="number" step="any" min="${state.min}" max="${state.max}"
        value="${state.min}" aria-label="Amount" style="width:110px">
      ${buttons.join("")}
    </div>
    <p class="small dim" style="margin-top:6px">Enter the total they put in on this street.
      From ${amount(state.min)} to ${amount(state.max)}.</p>`;
}

function connectRaise() {
  const submit = () => record("raise", +$("to").value);
  $("raise").onclick = submit;
  $("to").onkeydown = (event) => {
    if (event.key === "Enter") submit();
  };
  for (const button of document.querySelectorAll("[data-raise]")) {
    button.onclick = () => ($("to").value = button.dataset.raise);
  }
}

// ------------------------------------------------------------------ the end of the hand

function drawResult() {
  const live = state.live;
  const onlyWinner = escapeHtml(hand.players[live[0]].name);
  $("act").innerHTML = `<h2>The hand is over</h2>
    ${live.length > 1 ? showdownHtml(live) : `<p style="margin-bottom:12px">${onlyWinner} won the pot.</p>`}
    <button class="main" id="next">Save and start the next hand</button>`;

  for (const button of document.querySelectorAll("[data-winner]")) {
    button.onclick = () => toggleWinner(+button.dataset.winner);
  }
  for (const button of document.querySelectorAll("[data-show]")) {
    button.onclick = () => {
      showing = +button.dataset.show;
      change((hand) => delete hand.shown[showing]);
    };
  }
}

function showdownHtml(live) {
  const winnerButtons = live.map((seat) => {
    const picked = winners.includes(seat);
    return `<button data-winner="${seat}" class="${picked ? "on" : ""}" aria-pressed="${picked}">
      ${escapeHtml(hand.players[seat].name)}</button>`;
  });
  const showButtons = live
    .filter((seat) => seat !== ME)
    .map((seat) => {
      const cards = (hand.shown[seat] || []).map((c) => cardRank(c) + SUIT_SIGNS[c[1]]).join(" ");
      return `<button data-show="${seat}" class="${showing === seat ? "on" : ""}">
        ${escapeHtml(hand.players[seat].name)}: ${cards || "add cards"}</button>`;
    });
  return `<p style="margin-bottom:8px">Who won? Pick more than one if they split the pot.</p>
    <div class="row" style="margin-bottom:12px">${winnerButtons.join("")}</div>
    <p style="margin-bottom:8px">Did anyone show their cards? Adding them teaches the bot most.</p>
    <div class="row" style="margin-bottom:12px">${showButtons.join("")}</div>`;
}

function toggleWinner(seat) {
  winners = winners.includes(seat) ? winners.filter((w) => w !== seat) : [...winners, seat];
  draw();
}

// Save the hand, update the stacks and move the button on.
async function finishHand() {
  if (busy) return;
  busy = true;
  let result;
  try {
    result = await post("/api/finish", { ...hand, winners: winners.length ? winners : null });
  } catch (error) {
    return showMessage(error.message);
  } finally {
    busy = false;
  }

  const refilled = [];
  await change((hand) => {
    if (result.stacks) {
      hand.players.forEach((player, seat) => {
        player.stack = roundCents(result.stacks[seat]);
        if (player.stack < +hand.bb + +hand.ante) {
          player.stack = hand.stack;
          refilled.push(player.name);
        }
      });
    }
    hand.button = (hand.button + 1) % hand.players.length;
    clearCards(hand);
  });
  forgetResult();
  draw();

  if (!result.stacks) {
    showMessage(
      "Saved. Stacks were not updated because no winner was picked, " +
        "so check them before you play on.",
    );
  } else if (refilled.length) {
    const who = refilled.join(" and ");
    showMessage(`Saved. ${who} ran out of chips and went back to ${amount(hand.stack)}.`);
  }
}

// ------------------------------------------------------------------ picking cards

// Which cards are being entered: {title, add(hand, card)}, or null if none are needed.
function cardsToPick() {
  const pick = (count) => `pick ${plural(count, "card")}`;
  if (hand.hole.length < 2) {
    return {
      title: `Your cards: pick ${2 - hand.hole.length}`,
      add: (hand, card) => hand.hole.push(card),
    };
  }
  if (state.need) {
    return {
      title: `The ${state.need}: ${pick(BOARD_CARDS[state.need] - hand.board.length)}`,
      add: (hand, card) => hand.board.push(card),
    };
  }
  const shown = hand.shown[showing] || [];
  if (state.over && showing !== null && shown.length < 2) {
    return {
      title: `${hand.players[showing].name}'s cards: pick ${2 - shown.length}`,
      add: (hand, card) => (hand.shown[showing] = [...shown, card]),
    };
  }
  return null;
}

function drawDeck() {
  const picking = cardsToPick();
  $("deckbox").hidden = !picking;
  if (!picking) return;
  $("decktitle").textContent = picking.title;

  const used = new Set([...hand.hole, ...hand.board, ...Object.values(hand.shown).flat()]);
  const cards = Object.keys(SUIT_SIGNS).flatMap((suit) => RANKS.map((rank) => rank + suit));
  $("deck").innerHTML = cards
    .map(
      (card) => `<button data-card="${card}" class="${cardColor(card)}"
        ${used.has(card) ? "disabled" : ""}
        aria-label="${cardRank(card)} of ${SUIT_NAMES[card[1]]}">${cardFace(card)}</button>`,
    )
    .join("");
  for (const button of $("deck").children) {
    button.onclick = () => change((hand) => picking.add(hand, button.dataset.card));
  }
}

// ------------------------------------------------------------------ the side panels

function drawLog() {
  $("log").innerHTML = state.log
    .map((entry, i) => {
      const newStreet = !i || state.log[i - 1].street !== entry.street;
      const heading = `<div class="dim small">${capitalise(entry.street)}</div>`;
      const action = entry.action === "raise" ? "raise to" : entry.action;
      const size = entry.amount ? " " + amount(entry.amount) : "";
      return `${newStreet ? heading : ""}<div>${escapeHtml(entry.player)}: ${action}${size}</div>`;
    })
    .join("");
  $("log").scrollTop = $("log").scrollHeight;
}

function drawReads() {
  $("reads").innerHTML = state.players
    .filter((_, seat) => seat !== ME)
    .map(
      (player) => `<div class="read"><b>${escapeHtml(player.name)}</b>
        <div class="small dim">${describeRead(player.read)}</div></div>`,
    )
    .join("");
}

function describeRead(read) {
  if (!read || !read.actions_seen) return "Nothing yet.";
  const seen = `${plural(read.actions_seen, "action")} seen.`;
  if (read.actions_seen < ENOUGH_ACTIONS) return `${seen} Too early to call a pattern.`;
  const leaks = read.leaks.map((leak) => escapeHtml(capitalise(leak))).join(". ");
  return `${seen} Folds to ${Math.round(read.fold_to_bet * 100)}% of bets. ${leaks}.`;
}

function draw() {
  if (!state) return;
  drawSetup();
  drawTable();
  drawAdvice();
  drawActions();
  drawDeck();
  drawLog();
  drawReads();
  $("status").textContent = `${plural(state.saved, "hand")} saved`;
  $("undo").disabled = !hand.actions.length && !hand.board.length;
  $("unsave").disabled = $("forget").disabled = !state.saved;
}

// ------------------------------------------------------------------ buttons and fields

// Undo takes back a card if one was entered since the last action, or else that action.
function undo() {
  forgetResult();
  change((hand) => {
    hand.shown = {};
    const cards = BOARD_CARDS[state.street]; // on the table for this street
    const pickingNextStreet = hand.board.length > cards;
    const streetJustDealt = cards > 0 && state.here === 0;
    if (pickingNextStreet) hand.board.pop();
    else if (streetJustDealt) hand.board.length = state.street === "flop" ? 0 : cards - 1;
    else hand.actions.pop();
  });
}

async function changeSavedHands(path) {
  try {
    await post(path, {});
    refresh();
  } catch (error) {
    showMessage(error.message);
  }
}

$("more").onclick = addPlayer;
$("less").onclick = () => removePlayer(hand.players.length - 1);
$("who").onclick = (event) => {
  if (event.target.dataset.remove) removePlayer(+event.target.dataset.remove);
};
$("who").onchange = (event) => {
  const { seat, field } = event.target.dataset;
  const value = event.target.value;
  $("who").dataset.contents = ""; // redraw, so a refused value goes back
  change((hand) => (hand.players[seat][field] = field === "name" ? value.trim() : +value));
};
$("pos").onchange = (event) =>
  change((hand) => {
    const count = hand.players.length;
    hand.button = (count - event.target.value) % count;
  });
for (const id of ["sb", "bb", "ante"]) {
  $(id).onchange = (event) => change((hand) => (hand[id] = +event.target.value));
}
$("setall").onclick = () => {
  const stack = +$("all").value;
  change((hand) => {
    hand.stack = stack;
    for (const player of hand.players) player.stack = stack;
  });
};
$("bot").onchange = (event) => change((hand) => (hand.bot = event.target.value));
$("table").onclick = (event) => {
  const card = event.target.closest("[data-hole]");
  if (card) change((hand) => hand.hole.splice(+card.dataset.hole, 1));
};
$("undo").onclick = undo;
$("clear").onclick = () => {
  forgetResult();
  change(clearCards);
};
$("unsave").onclick = () => changeSavedHands("/api/undo-save");
$("forget").onclick = () => {
  const question = "Delete all saved hands and everything learned about your opponents?";
  if (confirm(question)) changeSavedHands("/api/forget");
};

async function start() {
  await refresh();
  const refused = !state && !$("msg").textContent.startsWith("Lost");
  if (refused) {
    hand = newTable(); // the remembered hand no longer makes sense
    await refresh();
  }
}

start();
