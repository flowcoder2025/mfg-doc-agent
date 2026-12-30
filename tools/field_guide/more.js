/* ---- `code` inside a sentence ---- */
const rich = (s) => esc(s).replace(/`([^`]+)`/g, "<code>$1</code>");
async function copy(text, said) {
  try { await navigator.clipboard.writeText(text); said.textContent = "복사했습니다."; }
  catch { said.textContent = "복사하지 못했습니다. 글을 직접 선택해 복사해 주세요."; }
}

/* ---- the steps ---- */
$("belt").innerHTML = DATA.stages.map((s, i) => `<button type="button" role="tab" id="s-${i}" aria-controls="stage" class="${s.who === "모델" ? "who-model" : ""}">${esc(s.name)}<small>${esc(s.who)}</small></button>`).join("");
function stage(i, focus) {
  const s = DATA.stages[i];
  [...$("belt").children].forEach((b, n) => { b.setAttribute("aria-selected", n === i); b.tabIndex = n === i ? 0 : -1; });
  if (focus) $(`s-${i}`).focus();
  const tab = $(`s-${i}`);
  $("belt").scrollLeft = tab.offsetLeft - $("belt").offsetLeft - 60;
  const alt = { page: "공급가액이 틀린 거래명세서 그림", review: "왼쪽에 거래명세서, 오른쪽에 어긋난 곳 두 가지가 나온 검토 화면" }[s.img];
  const show = s.img ? `<img src="${IMG[s.img]}" alt="${alt}">`
    : `<div class="scroll"><table><thead><tr>${s.head.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${s.rows.map((r) => `<tr>${r.map((c) => c[0] === "!" ? `<td class="bad">${esc(c.slice(1))}</td>` : `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  $("stage").setAttribute("aria-labelledby", `s-${i}`);
  $("stage").innerHTML = `<dl><div><dt>${esc(s.name)}: ${s.who === "사람" ? "사람이 합니다" : s.who === "모델" ? "AI 모델이 합니다" : "코드가 합니다"}</dt><dd>${rich(s.do)}</dd></div><div><dt>우리 현장에서 확인할 것</dt><dd>${rich(s.site)}</dd></div><div><dt>코드</dt><dd><code>${esc(s.file)}</code></dd></div></dl>${show}`;
}
$("belt").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) stage([...$("belt").children].indexOf(b)); });
$("belt").addEventListener("keydown", (e) => {
  const n = DATA.stages.length, now = [...$("belt").children].findIndex((b) => b.getAttribute("aria-selected") === "true");
  const to = { ArrowRight: (now + 1) % n, ArrowLeft: (now + n - 1) % n, Home: 0, End: n - 1 }[e.key];
  if (to !== undefined) { e.preventDefault(); stage(to, true); }
});
stage(3);

/* ---- ideas to take ---- */
$("take").innerHTML = DATA.ideas.map(([t, a, b]) => `<article><h3>${esc(t)}</h3><div><p>${rich(a)}</p><p class="note">${rich(b)}</p></div></article>`).join("");

/* ---- fitting a site ---- */
const ITEMS = DATA.fit.flatMap(([, list]) => list), ORDER = ["data", "weak", "code", "new"];
const saved = store.get("mfg-guide-fit");
$("pick").innerHTML = DATA.fit.map(([g, list]) => `<fieldset><legend>${esc(g)}</legend>${list.map(([id, t, , , , , on]) => `<label for="p-${esc(id)}"><input type="checkbox" id="p-${esc(id)}" ${(Array.isArray(saved) ? saved.includes(id) : on) ? "checked" : ""}>${esc(t)}</label>`).join("")}</fieldset>`).join("");
const picked = () => ITEMS.filter(([id]) => $(`p-${id}`).checked).sort((a, b) => ORDER.indexOf(a[2]) - ORDER.indexOf(b[2]));
let shut = new Set();
function plan() {
  const list = picked();
  store.set("mfg-guide-fit", list.map(([id]) => id));
  const counts = ORDER.map((k) => `<div><b>${list.filter((x) => x[2] === k).length}</b>${esc(DATA.kinds[k])}</div>`).join("");
  $("plan").innerHTML = `<div class="count">${counts}</div>${list.length ? `<div class="list">${list.map(([id, t, k, how, files, watch]) => `<details data-id="${esc(id)}" ${shut.has(id) ? "" : "open"}><summary><i class="${k === "new" || k === "weak" ? "hard" : ""}">${esc(DATA.kinds[k])}</i><span>${esc(t)}</span></summary><p>${rich(how)}</p><ul>${files.map((f) => `<li>${rich(f)}</li>`).join("")}</ul><p class="note">${rich(watch)}</p></details>`).join("")}</div>`
    : `<p>위에서 우리 현장에 해당하는 것을 고르세요.</p>`}<div class="act"><button type="button" class="go" id="copy-plan" ${list.length ? "" : "disabled"}>고른 내용을 글로 복사</button><button type="button" id="clear">모두 해제</button><span class="note" id="plan-said" role="status"></span></div>`;
}
$("pick").addEventListener("change", plan);
$("plan").addEventListener("toggle", (e) => { const id = e.target.dataset?.id; if (id) e.target.open ? shut.delete(id) : shut.add(id); }, true);
$("plan").addEventListener("click", (e) => {
  if (e.target.id === "clear") { ITEMS.forEach(([id]) => { $(`p-${id}`).checked = false; }); plan(); $("clear").focus(); }
  if (e.target.id === "copy-plan") copy(`# mfg-doc-agent를 우리 현장에 맞출 때 할 일\n\n${picked().map(([, t, k, how, files, watch]) => `## [${DATA.kinds[k]}] ${t}\n\n${how}\n\n${files.map((f) => `- ${f}`).join("\n")}\n\n주의: ${watch}`).join("\n\n")}\n`, $("plan-said"));
});
plan();

/* ---- the models ---- */
const M = DATA.model, USD = Number(M.usd), pct = (v, all) => Math.max(v / all * 100, 0.3);
const bars = (title, vals, texts) => `<div><h3>${title}</h3><div class="bars">${M.names.map((n, i) => `<div class="bar ${i ? "b" : ""}"><span>${esc(n)}</span><span><u style="width:${pct(vals[i], Math.max(...vals)) * 0.72}%"></u><em>${esc(texts[i])}</em></span></div>`).join("")}</div></div>`;
$("bars").innerHTML = bars(`읽어야 할 값 ${M.cells.toLocaleString("ko-KR")}개 가운데 틀리거나 놓친 것`, M.wrong.map((w, i) => w + M.missed[i]), M.wrong.map((w, i) => `틀림 ${w}개, 놓침 ${M.missed[i]}개`))
  + bars("문서 한 건을 읽는 시간", [10, 135.5], M.median.map((t, i) => `가운데 값 ${t}, 가장 긴 것 ${M.longest[i]}`))
  + `<div class="scroll"><table class="stack"><thead><tr><th>문서로 본 결과</th>${M.names.map((n) => `<th>${esc(n)}</th>`).join("")}</tr></thead><tbody><tr><td>멈추거나 확인해야 할 문서를 "이상 없음"이라고 한 것</td>${M.passed.map((t) => `<td>${esc(t)}</td>`).join("")}</tr><tr><td>이상 없는 문서를 고치지 않고 승인해도 되는 것</td>${M.clean.map((t) => `<td>${esc(t)}</td>`).join("")}</tr><tr><td>빈칸 ${M.blank}개 가운데 지어낸 값</td>${M.made_up.map((t) => `<td>${esc(t)}</td>`).join("")}</tr><tr><td>문서가 가는 곳</td><td>Anthropic으로 전송</td><td>내 컴퓨터 안</td></tr></tbody></table></div>`;
$("about").textContent = M.about; $("calc-note").innerHTML = rich(M.calc);
const STEPS = [10, 20, 50, 100, 200, 300, 500, 1000, 2000, 3000, 5000, 10000];
$("docs").max = STEPS.length - 1; $("docs").value = 6;
const span = (sec) => sec < 5400 ? `약 ${Math.round(sec / 60)}분` : `약 ${Math.round(sec / 3600).toLocaleString("ko-KR")}시간`;
function calc() {
  const n = STEPS[+$("docs").value];
  $("docs-n").textContent = `${n.toLocaleString("ko-KR")}건`;
  $("docs").setAttribute("aria-valuetext", `${n}건`);
  $("calc-out").innerHTML = `<div><b>${esc(M.names[0])}</b><output>약 ${(n * USD).toLocaleString("ko-KR", { maximumFractionDigits: n * USD < 10 ? 1 : 0 })}달러</output><span class="note">차례로 읽으면 ${span(n * M.sec[0])}${n * USD >= 150 ? ". 누적 150달러에서 멈추므로 상한을 고쳐야 합니다" : ""}</span></div><div><b>${esc(M.names[1])}</b><output>모델 사용료 없음</output><span class="note">차례로 읽으면 ${span(n * M.sec[1])}. 24GB 메모리의 M4 Mac 한 대 기준</span></div>`;
}
$("docs").addEventListener("input", calc); calc();

/* ---- the trial and the checklist ---- */
$("test-list").innerHTML = DATA.test.map(([t, d], i) => `<li><b>${i + 1}</b><b>${esc(t)}</b><p>${rich(d)}</p></li>`).join("");
$("pack").textContent = DATA.pack; $("cmd").textContent = DATA.commands;
$("copy-cmd").addEventListener("click", () => copy(DATA.commands, $("cmd-said")));
const kept = store.get("mfg-guide-before"), was = Array.isArray(kept) ? kept : [];
$("before-list").innerHTML = DATA.before.map(([t, d], i) => `<li><input type="checkbox" id="b-${i}" ${was.includes(i) ? "checked" : ""}><b><label for="b-${i}">${esc(t)}</label></b><p>${rich(d)}</p></li>`).join("");
function meter() {
  const on = DATA.before.map((_, i) => i).filter((i) => $(`b-${i}`).checked);
  store.set("mfg-guide-before", on);
  $("done-n").textContent = `${DATA.before.length}개 가운데 ${on.length}개를 채웠습니다.`;
  $("done-bar").style.width = `${on.length / DATA.before.length * 100}%`;
}
$("before-list").addEventListener("change", meter); meter();
