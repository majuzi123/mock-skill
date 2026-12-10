'use strict';

// Program checks on a rendered page (no LLM). `checksInPage` runs inside the browser page and
// measures what can be measured; `newProblems` compares a state with the normal page and keeps
// only what the normal page does not already have.
//   raw-value     visible text shows "undefined", "null", "NaN", "Invalid Date" or "[object Object]"
//   clipped       text is cut off by its box and there is no ellipsis
//   spills        text is wider than its own box and runs over what is next to it
//   page-scroll   the page as a whole became wider than the window (horizontal scrollbar)
//   blank         almost all text of the page is gone
//   script-error  an uncaught script error that the normal page does not have

function checksInPage() {
  const shown = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none' && Number(cs.opacity) > 0; };
  const where = (el) => { const u = el.closest('[data-u]'); return { tag: el.tagName.toLowerCase(), cls: String(el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className).slice(0, 60), unit: u ? u.getAttribute('data-u') : null }; };
  const BAD = /(^|[^\w.])(undefined|null|NaN|Invalid Date)(?![\w.])|\[object Object\]/;
  const raw = []; const clipped = []; const spills = [];
  let textLen = 0;
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const t = n.nodeValue.trim();
    if (!t) continue;
    const el = n.parentElement;
    if (!el || /^(SCRIPT|STYLE|NOSCRIPT|TEXTAREA|CODE|PRE)$/.test(el.tagName) || !shown(el)) continue;
    textLen += t.length;
    const m = BAD.exec(t);
    if (m && raw.length < 20) raw.push({ token: m[2] || m[0], text: t.slice(0, 80), ...where(el) });
    if (el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1) {
      const cs = getComputedStyle(el);
      const item = { text: t.slice(0, 50), by: el.scrollWidth - el.clientWidth, ...where(el) };
      if (/hidden|clip/.test(cs.overflowX)) { if (cs.textOverflow !== 'ellipsis' && clipped.length < 20) clipped.push(item); } else if (cs.overflowX === 'visible' && spills.length < 20) spills.push(item);
    }
  }
  const de = document.documentElement;
  return { textLen, raw, clipped, spills, pageScroll: de.scrollWidth > window.innerWidth + 1 ? de.scrollWidth - window.innerWidth : 0 };
}

// `injected`: the state was made by letting a request fail. The request library then rejects with a message that only
// restates that failure ("Request failed with status code 500"); when the page does not catch it, the browser logs it as
// an uncaught error. That is the injected failure itself, not a defect of its own: it is kept apart as
// "request-error-uncaught" (low) and is not counted with the script errors.
const RESTATES = /(Request failed with status code \d+|Network Error|ERR_NETWORK|timeout of \d+ ?ms exceeded|^(Uncaught \(in promise\) )?(AxiosError|FetchError|HTTPError)(: (AxiosError|FetchError|HTTPError))?$|Failed to fetch|status code [45]\d\d)/i;
function newProblems(base, cur, baseErrors = [], curErrors = [], injected = false) {
  const out = [];
  if (!base || !cur) return out;
  const key = (x) => `${x.token || ''}|${x.text}|${x.cls}`;
  const fresh = (name) => { const old = new Set((base[name] || []).map(key)); return (cur[name] || []).filter((x) => !old.has(key(x))); };
  for (const x of fresh('raw')) out.push({ check: 'raw-value', level: 'high', detail: `"${x.token}" is shown to the user: ${x.text}`, at: x });
  for (const x of fresh('clipped')) out.push({ check: 'clipped', level: 'medium', detail: `text cut off without an ellipsis (${x.by}px hidden): ${x.text}`, at: x });
  for (const x of fresh('spills')) out.push({ check: 'spills', level: 'medium', detail: `text runs ${x.by}px out of its box: ${x.text}`, at: x });
  if (cur.pageScroll && !base.pageScroll) out.push({ check: 'page-scroll', level: 'medium', detail: `the page became ${cur.pageScroll}px wider than the window` });
  if (base.textLen > 200 && cur.textLen < base.textLen * 0.1) out.push({ check: 'blank', level: 'high', detail: `visible text dropped from ${base.textLen} to ${cur.textLen} characters` });
  const oldErr = new Set(baseErrors);
  for (const e of [...new Set(curErrors)].filter((x) => !oldErr.has(x)).slice(0, 5)) out.push(injected && RESTATES.test(String(e).trim()) ? { check: 'request-error-uncaught', level: 'low', detail: e } : { check: 'script-error', level: 'high', detail: e });
  return out;
}

module.exports = { checksInPage, newProblems };
