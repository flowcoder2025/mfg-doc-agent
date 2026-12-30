{
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const store = { get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* works without storage */ } } };

/* ---- try it ---- */
const SWITCH = { supplier: "수달전자부품", item: "토글 스위치 2단", date: "2026-11-11", number: "PO-2611-1639", oqty: "100", price: "4600", box: "24" };
const TAPE = { supplier: "다람쥐포장", item: "포장 테이프 48mm 투명", date: "2026-10-08", number: "PO-2609-8002", oqty: "300", price: "850", box: "50" };
const PLATE = { supplier: "고래섬상사", item: "고정판 SUS304 3T 120x80", date: "2026-10-26", number: "PO-2610-4077", oqty: "60", price: "7600", box: "20" };
const PRESETS = [
  ["나눠서 옴", SWITCH, { unit: "EA", qty: "60", price: "4,600", amount: "276,000" }],
  ["상자로 적힘", TAPE, { unit: "BOX", qty: "6", price: "42,500", amount: "255,000" }],
  ["금액이 틀림", PLATE, { unit: "EA", qty: "60", price: "7,600", amount: "465,000" }],
  ["더 많이 옴", SWITCH, { unit: "EA", qty: "110", price: "4,600", amount: "506,000" }],
  ["단가가 다름", SWITCH, { unit: "EA", qty: "100", price: "4,800", amount: "480,000" }],
  ["단위가 빔", TAPE, { unit: "", qty: "6", price: "42,500", amount: "255,000" }],
  ["발주번호 없음", SWITCH, { unit: "EA", qty: "100", price: "4,600", amount: "460,000", po: "" }],
  ["같은 파일 또 올림", SWITCH, { unit: "EA", qty: "60", price: "4,600", amount: "276,000", dup: true, done: "60" }],
];
let scene = SWITCH, log = [], lastState = "";
const F = { po: "f-po", unit: "f-unit", qty: "f-qty", price: "f-price", amount: "f-amount" };
const O = { qty: "o-qty", done: "o-done", price: "o-price", perBox: "o-box" };

$("presets").innerHTML = PRESETS.map(([name], i) => `<button type="button" data-i="${i}" aria-pressed="false">${name}</button>`).join("");
$("presets").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) load(+b.dataset.i); });

function load(i) {
  const [, s, doc] = PRESETS[i];
  scene = s; log = [];
  $("d-supplier").textContent = s.supplier; $("d-item").textContent = s.item; $("d-date").textContent = s.date;
  $("f-po").value = doc.po ?? s.number;
  for (const k of ["unit", "qty", "price", "amount"]) $(F[k]).value = doc[k];
  $("o-qty").value = s.oqty; $("o-done").value = doc.done || "0"; $("o-price").value = s.price; $("o-box").value = s.box;
  $("o-over").value = "0"; $("o-ptol").value = "0"; $("o-dup").checked = !!doc.dup;
  if ($("why")) $("why").value = "";
  document.querySelectorAll("#presets button").forEach((b, n) => b.setAttribute("aria-pressed", n === i));
  draw();
}

function readCase() {
  const c = { dup: $("o-dup").checked, order: { number: scene.number }, tol: { over: $("o-over").value, price: $("o-ptol").value } };
  for (const k in F) c[k] = $(F[k]).value;
  for (const k in O) c.order[k] = $(O[k]).value;
  return c;
}
const WORD = { MATCH: "일치", WITHIN: "허용 안의 차이", MISMATCH: "불일치", NA: "비교할 수 없음", HUMAN: "사람이 판단", PASS: "통과", FAIL: "실패" };
const NAME = { qty: "수량", price: "단가", amount: "공급가액" };

function draw() {
  const c = readCase();
  const wrong = [["o-qty", "발주 수량", 1], ["o-done", "이미 승인한 수량", 0], ["o-price", "발주 단가", 0], ["o-box", "한 상자에 든 개수", 1], ["o-over", "초과 납품 허용", 0], ["o-ptol", "단가 차이 허용", 0]]
    .filter(([id, , min]) => { const v = Rules.number($(id).value); return !v || (min && v.n === 0n); }).map(([, n]) => n);
  if (wrong.length) {
    $("say").textContent = `${wrong.join(", ")} 칸에 숫자를 넣어 주세요.`;
    $("verdict").innerHTML = ""; $("act").innerHTML = ""; $("stamp").textContent = ""; $("stamp").style.visibility = "hidden";
    return;
  }
  const r = Rules.judge(c), n = Rules.show, qty = Rules.number(c.qty), price = Rules.number(c.price);
  const rows = [];
  rows.push(["발주 찾기", r.R3, r.R3 === "MATCH" ? `${esc(scene.number)}, 낱개 ${n(Rules.number(c.order.qty))}개를 발주했습니다.`
    : !Rules.blank(c.po) ? "이 번호의 발주가 없습니다. 후보 가운데 사람이 고릅니다." : "발주번호가 없습니다. 후보 가운데 사람이 고릅니다."]);
  rows.push(["단위", r.R7, r.R7 === "MATCH" ? (r.factor.n === 1n && r.factor.d === 1n ? "낱개로 봅니다." : `한 상자를 낱개 ${n(r.factor)}개로 환산합니다.`)
    : r.R7 === "NA" ? "발주를 먼저 찾아야 합니다." : !Rules.blank(c.unit) ? "등록되지 않은 단위 표기입니다. 사람이 고릅니다." : "단위가 적혀 있지 않습니다. 짐작하지 않고 사람에게 묻습니다."]);
  rows.push(["수량", r.R8, r.R8 === "NA" ? (qty ? "발주와 단위가 정해져야 비교합니다." : "수량을 읽지 못했습니다.")
    : r.R8 === "HUMAN" ? "수량이 0입니다." : r.R8 === "MATCH" ? (r.partial ? `낱개 ${n(r.base)}개를 받아도 ${n(r.left)}개가 더 와야 합니다.` : `남은 수량 ${n(r.remaining)}개와 같습니다.`)
    : `남은 수량보다 ${n(r.over)}개 많습니다.`]);
  rows.push(["단가", r.R9, r.R9 === "NA" ? (price ? "발주와 단위가 정해져야 비교합니다." : "단가를 읽지 못했습니다.")
    : `낱개 하나에 문서 ${n(r.perBase)}원, 발주 ${n(Rules.number(c.order.price))}원입니다.`]);
  rows.push(["금액 계산", r.C1, r.C1 === "NA" ? "수량, 단가, 공급가액이 모두 있어야 계산합니다." : r.C1 === "PASS" ? `수량 x 단가 = ${n(r.product)}원입니다.` : `수량 x 단가는 ${n(r.product)}원인데 다르게 적혀 있습니다.`]);
  rows.push(["중복", r.R10, r.R10 === "MISMATCH" ? "같은 파일이 이미 있습니다." : r.R10 === "NA" ? "총액을 알 수 없어 비교하지 못합니다." : "앞서 올린 문서와 겹치지 않습니다."]);
  $("verdict").innerHTML = rows.map(([k, v, t]) => `<div class="${["MISMATCH", "FAIL", "HUMAN"].includes(v) ? "no" : ""}"><b>${k}</b><strong>${WORD[v]}</strong><span>${t}</span></div>`).join("");

  const bad = { po: r.R3 !== "MATCH", unit: r.R7 === "HUMAN", qty: ["MISMATCH", "HUMAN"].includes(r.R8) || r.malformed.includes("qty"),
    price: r.R9 === "MISMATCH" || r.malformed.includes("price"), amount: r.C1 === "FAIL" || r.malformed.includes("amount") };
  for (const k in bad) $(`c-${k}`).classList.toggle("bad", bad[k]);

  const odd = r.malformed.length ? ` ${r.malformed.map((k) => NAME[k]).join(", ")} 칸의 글자는 숫자로 읽을 수 없습니다.` : "";
  const skipped = r.state !== "blocked" && [r.R9, r.C1, r.R10].includes("NA") ? " 비교하지 못한 항목이 있습니다." : "";
  $("say").textContent = { clean: "어긋난 곳이 없습니다. 담당자가 바로 승인할 수 있습니다.", needs_review: "어긋난 곳이 있습니다. 사유를 적어야 승인됩니다.",
    blocked: "이대로는 승인할 수 없습니다. 빠진 것을 사람이 먼저 정해야 합니다." }[r.state] + odd + skipped;
  const stamp = $("stamp");
  stamp.style.visibility = "visible";
  stamp.innerHTML = { clean: "승인<br>가능", needs_review: "사유<br>필요", blocked: "승인<br>불가" }[r.state];
  if (r.state !== lastState) { stamp.classList.remove("hit"); void stamp.offsetWidth; stamp.classList.add("hit"); lastState = r.state; }

  const keep = $("why") ? $("why").value : "";
  $("act").innerHTML = r.state === "blocked" ? `<button type="button" disabled>승인</button>`
    : `${r.state === "needs_review" ? `<input id="why" placeholder="승인 사유" aria-label="승인 사유">` : ""}<button type="button" class="go" id="ok">승인하고 남은 수량 보기</button>`;
  if ($("why")) { $("why").value = keep; $("ok").disabled = Rules.blank(keep); $("why").addEventListener("input", () => { $("ok").disabled = Rules.blank($("why").value); }); }
  if ($("ok")) $("ok").addEventListener("click", () => approve(r));
  $("log").innerHTML = log.map((t) => `<li>${esc(t)}</li>`).join("");
}

function approve(r) {
  const n = Rules.show, done = Rules.add(Rules.number($("o-done").value), r.base);
  const left = Rules.sub(Rules.number($("o-qty").value), done);
  const why = $("why") ? ` 사유: ${Rules.strip($("why").value)}` : "";
  const over = left.n < 0n;
  log.unshift(`낱개 ${n(r.base)}개를 승인했습니다. 남은 수량 ${over ? "0" : n(left)}개${over ? `, 초과 ${n(Rules.sub(done, Rules.number($("o-qty").value)))}개` : ""}.${why}`);
  $("o-done").value = n(done);
  if (!over && left.n > 0n && r.factor.n === 1n && r.factor.d === 1n) {
    const p = Rules.number($("f-price").value);
    $("f-qty").value = n(left);
    if (p) $("f-amount").value = n(Rules.mul(left, p));
    log.unshift(`나머지 ${n(left)}개가 적힌 다음 명세서로 바꿔 두었습니다.`);
  } else log.unshift("위의 판정은 문서번호만 다른 같은 내용의 명세서가 한 번 더 왔을 때의 결과입니다.");
  if ($("why")) $("why").value = "";
  $("o-dup").checked = false; /* the next delivery note is another file */
  document.querySelectorAll("#presets button").forEach((b) => b.setAttribute("aria-pressed", false));
  draw();
  /* draw() made the button anew: keep the focus on it, or on the record while it is off. */
  ($("ok") && !$("ok").disabled ? $("ok") : $("log")).focus();
}
$("slip").addEventListener("submit", (e) => e.preventDefault());
for (const id of [...Object.values(F), ...Object.values(O), "o-over", "o-ptol", "o-dup"]) $(id).addEventListener("input", draw);
load(0);
/*MORE*/
}
