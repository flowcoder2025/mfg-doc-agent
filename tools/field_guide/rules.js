/* The judgement of one line of a delivery note: the rules this page needs (R3, R7, R8, R9,
   R10, C1) and the summary, from mda/normalize.py, mda/checks.py and mda/reconcile.py.
   Numbers are fractions of BigInt. tests/test_field_guide.py compares it with the app. */
const Rules = (() => {
  const gcd = (a, b) => { while (b) [a, b] = [b, a % b]; return a < 0n ? -a : a; };
  const fr = (n, d = 1n) => { const g = gcd(n, d) || 1n; return { n: n / g, d: d / g }; };
  const mul = (a, b) => fr(a.n * b.n, a.d * b.d);
  const div = (a, b) => fr(a.n * b.d, a.d * b.n);
  const sub = (a, b) => fr(a.n * b.d - b.n * a.d, a.d * b.d);
  const add = (a, b) => fr(a.n * b.d + b.n * a.d, a.d * b.d);
  const cmp = (a, b) => { const x = a.n * b.d - b.n * a.d; return x < 0n ? -1 : x > 0n ? 1 : 0; };
  const zero = fr(0n);
  const UNITS = { EA: "EA", ea: "EA", Ea: "EA", "개": "EA", PCS: "EA", pcs: "EA", "낱개": "EA",
    BOX: "BOX", Box: "BOX", box: "BOX", BX: "BOX", "박스": "BOX", "상자": "BOX" };

  /* The app's spaces (WHITE_SPACE of mda/normalize.py), which are not those of trim(). */
  const SPACE = "[\\t-\\r \\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]";
  const LEADING = new RegExp(`^${SPACE}+`), TRAILING = new RegExp(`${SPACE}+$`);
  const strip = (text) => text.replace(LEADING, "").replace(TRAILING, "");
  const blank = (text) => strip(text) === "";

  /* undefined: not in the document, null: not readable as a number */
  function number(text) {
    if (blank(text)) return undefined;
    let t = strip(text.normalize("NFKC"));
    if (/^[₩\\]/.test(t)) t = strip(t.slice(1));
    if (t.endsWith("원")) t = strip(t.slice(0, -1));
    const m = /^([0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.([0-9]+))?$/.exec(t);
    if (!m) return null;
    const whole = m[1].replaceAll(",", "");
    if (whole.length > 15) return null;
    const part = m[2] || "";
    return fr(BigInt(whole + part), 10n ** BigInt(part.length));
  }

  function judge(c) {
    const qty = number(c.qty), price = number(c.price), amount = number(c.amount);
    const read = (v) => v !== undefined && v !== null;
    const order = { qty: number(c.order.qty), price: number(c.order.price),
      done: number(c.order.done), perBox: number(c.order.perBox) };
    const tol = { over: number(c.tol.over) || zero, price: number(c.tol.price) || zero };
    const out = { malformed: [["qty", qty], ["price", price], ["amount", amount]]
      .filter(([, v]) => v === null).map(([k]) => k) };

    out.R3 = !blank(c.po) && strip(c.po) === c.order.number ? "MATCH" : "HUMAN";
    const linked = out.R3 === "MATCH";
    const unit = UNITS[c.unit] || null; /* to the letter, as the app does */
    const factor = unit === "EA" ? fr(1n) : unit === "BOX" ? order.perBox : null;
    out.R7 = !linked ? "NA" : factor ? "MATCH" : "HUMAN";
    out.factor = factor;
    out.remaining = sub(order.qty, order.done);

    if (out.R7 !== "MATCH" || !read(qty)) out.R8 = "NA";
    else if (cmp(qty, zero) === 0) { out.R8 = "HUMAN"; out.base = zero; }
    else {
      out.base = mul(qty, factor);
      const over = sub(out.base, out.remaining);
      out.over = cmp(over, zero) > 0 ? over : zero;
      out.left = cmp(over, zero) < 0 ? sub(out.remaining, out.base) : zero;
      out.partial = cmp(over, zero) < 0;
      out.R8 = cmp(over, zero) <= 0 ? "MATCH"
        : cmp(over, div(mul(order.qty, tol.over), fr(100n))) <= 0 ? "WITHIN" : "MISMATCH";
    }

    if (out.R7 !== "MATCH" || !read(price)) out.R9 = "NA";
    else {
      out.perBase = div(price, factor);
      const gap = sub(out.perBase, order.price);
      const size = cmp(gap, zero) < 0 ? sub(zero, gap) : gap;
      out.R9 = cmp(size, zero) === 0 ? "MATCH"
        : cmp(size, div(mul(order.price, tol.price), fr(100n))) <= 0 ? "WITHIN" : "MISMATCH";
    }

    out.product = read(qty) && read(price) ? mul(qty, price) : null;
    out.C1 = out.product && read(amount) ? (cmp(out.product, amount) === 0 ? "PASS" : "FAIL") : "NA";
    out.R10 = c.dup ? "MISMATCH" : read(amount) ? "MATCH" : "NA";

    if (!linked || out.R7 === "HUMAN" || !read(qty)) out.state = "blocked";
    else if ([out.R8, out.R9, out.R10].includes("MISMATCH") || out.R8 === "HUMAN"
      || out.C1 === "FAIL" || out.malformed.length) out.state = "needs_review";
    else out.state = "clean";
    return out;
  }

  /* A decimal that ends is written in full, any other number to two places.
     The fraction must be in lowest terms, as fr() makes it. */
  function show(v) {
    if (!v) return "";
    let rest = v.d, twos = 0, fives = 0;
    while (rest % 2n === 0n) { rest /= 2n; twos += 1; }
    while (rest % 5n === 0n) { rest /= 5n; fives += 1; }
    const places = rest === 1n ? Math.max(twos, fives) : 2, scale = 10n ** BigInt(places);
    const size = v.n < 0n ? -v.n : v.n;
    const units = (2n * size * scale + v.d) / (2n * v.d); /* exact, or rounded half up */
    const part = places ? (units % scale).toString().padStart(places, "0").replace(/0+$/, "") : "";
    return (v.n < 0n && units ? "-" : "") + (units / scale).toLocaleString("ko-KR") + (part && `.${part}`);
  }
  return { judge, number, show, add, sub, mul, strip, blank };
})();
