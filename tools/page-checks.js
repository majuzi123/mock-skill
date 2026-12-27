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

function checksInPage(options) {
  const shown = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el); return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none' && Number(cs.opacity) > 0; };
  const where = (el) => { const u = el.closest('[data-u]'); return { tag: el.tagName.toLowerCase(), cls: String(el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className).slice(0, 60), unit: u ? u.getAttribute('data-u') : null }; };
  const BAD = /(^|[^\w.])(undefined|null|NaN|Invalid Date)(?![\w.])|\[object Object\]/;
  const raw = []; const clipped = []; const spills = [];
  const emailColumns = new Map(), claims = [], ux = [];
  const hasEmail = /@[^@\s]+\.[^@\s]+$/;
  // Measure only what is visible now. A footer below the fold may still be scrollable.
  const dialogSelector = 'dialog[open],[role="dialog"],.el-dialog,.ant-modal,.t-dialog';
  for (const dialog of document.querySelectorAll(dialogSelector)) {
    const rect = dialog.getBoundingClientRect();
    if (!shown(dialog) || rect.top >= innerHeight || rect.bottom <= innerHeight || rect.right <= 0 || rect.left >= innerWidth) continue;
    const submit = [...dialog.querySelectorAll('button,[role="button"],input[type="submit"]')].filter(button =>
      button.closest(dialogSelector) === dialog && shown(button) &&
      /^(确定|确认|提交|保存|发布|(?:确认|保存|提交)[\u4e00-\u9fff]{1,8}|confirm|submit|save(?:changes)?|ok|publish)$/i.test(
        (button.innerText || button.value || button.getAttribute('aria-label') || '').replace(/\s+/g, '')));
    if (submit.length && submit.every(button => {
      const box = button.getBoundingClientRect();
      return innerHeight - box.top < box.height * 0.2;
    })) {
      ux.push({check: 'dialog-submit-below-fold', level: 'medium', detail: '弹窗提交按钮有超过 80% 的高度位于当前视口下方', at: where(submit[0])});
      break;
    }
  }
  const notifications = new Map();
  const notificationSelector = '.el-message,.el-notification,.ant-message-notice,.t-message,[role="alert"]';
  for (const el of document.querySelectorAll(notificationSelector)) {
    const rect = el.getBoundingClientRect();
    if (!shown(el) || rect.top >= innerHeight || rect.bottom <= 0 || rect.left >= innerWidth || rect.right <= 0) continue;
    const text = el.innerText?.trim().replace(/\s+/g, ' ');
    if (!text || el.parentElement?.closest(notificationSelector)) continue;
    if (!notifications.has(text)) notifications.set(text, []);
    notifications.get(text).push(el);
  }
  let repeated = false, technical = false;
  for (const [text, elements] of notifications) {
    if (!repeated && elements.length >= 4 && /失败|异常|错误|error|failed|重试/i.test(text)) {
      if (options?.onlyRepeated) return text;
      ux.push({check: 'repeated-error-toast', level: 'high', detail: '视口内同时出现至少四条相同的错误提示', at: where(elements[0])});
      repeated = true;
    }
    if (!technical && /^(?:AxiosError:\s*)?(?:Request failed with status code [45]\d\d|timeout of \d+\s*ms exceeded)$/i.test(text)) {
      ux.push({check: 'raw-request-toast', level: 'medium', detail: '页面提示直接显示请求库的英文错误原文', at: where(elements[0])});
      technical = true;
    }
  }
  if (options?.onlyRepeated) return null;
  for (const input of document.querySelectorAll('input:not([type]),input[type="text"]')) {
    if (input.disabled || input.readOnly || !shown(input)) continue;
    const cue = [input.placeholder, input.getAttribute('aria-label'), input.autocomplete,
      ...Array.from(input.labels || [], x => x.textContent)].filter(Boolean).join(' ');
    if (!/密码|password/i.test(cue) || /hint|search|提示|搜索|查询/i.test(cue)) continue;
    const mask = getComputedStyle(input).webkitTextSecurity;
    if (mask && mask !== 'none') continue;
    ux.push({check: 'password-visible', level: 'high', detail: '密码输入框默认以明文显示输入内容', at: where(input)});
    break;
  }
  // Header and body can live in two separate tables in component libraries.
  // Avoid ambiguous column spans, masked text and action controls. No cell text
  // or cell-specific CSS class is included in the finding.
  for (const th of document.querySelectorAll('thead th')) {
    if (!/^(?:登录密码|用户密码|密码|password)$/i.test(th.innerText?.replace(/\s/g,'')) || !shown(th)) continue;
    const table = th.closest('table');
    if (table.tHead?.rows.length !== 1 || table.tHead.querySelector('[colspan]:not([colspan="1"])')) continue;
    const body = table.tBodies[0] || table.closest('.el-table')?.querySelector('.el-table__body tbody');
    if (!body) continue;
    const exposed = Array.from(body.rows).some(row => {
      if (row.cells.length !== th.parentElement.cells.length) return false;
      const cell = row.cells[th.cellIndex];
      if (!cell || !shown(cell) || cell.querySelector('input,button,a,[role=button]')) return false;
      const value = cell.innerText.trim();
      if (!value || /[•●∗＊*]|^x+$|^[\-—.·…]+$|^(?:null|undefined|hidden|masked|N\/?A|暂无|空|无|未设置|已设置|已设置密码|未设置密码|重置密码|修改密码)$/i.test(value)) return false;
      return [cell,...cell.querySelectorAll('*')].some(el => {
        if (!shown(el) || !Array.from(el.childNodes).some(n => n.nodeType === 3 && n.nodeValue.trim() === value)) return false;
        const css = getComputedStyle(el);
        return (!css.webkitTextSecurity || css.webkitTextSecurity === 'none') && css.filter === 'none';
      });
    });
    if (exposed) {
      ux.push({check:'password-column-visible',level:'high',detail:'密码列显示了未掩码的文本，需确认是否为敏感值',at:where(th)});
      break;
    }
  }
  let textLen = 0;
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const t = n.nodeValue.trim();
    if (!t) continue;
    const el = n.parentElement;
    if (!el || /^(SCRIPT|STYLE|NOSCRIPT|TEXTAREA|CODE|PRE)$/.test(el.tagName) || !shown(el)) continue;
    textLen += t.length;
    if (/拥有全部权限|具有所有权限|has all permissions/i.test(t)) claims.push(el);
    if (hasEmail.test(t) && !/\s/.test(t) && t.indexOf('@') > 0) {
      const cell = el.closest('td');
      const table = cell?.closest('table');
      if (table) {
        if (!emailColumns.has(table)) emailColumns.set(table, new Map());
        const columns = emailColumns.get(table);
        if (!columns.has(cell.cellIndex)) columns.set(cell.cellIndex, new Set());
        for (let box = el; box && box !== table; box = box.parentElement) {
          const style = getComputedStyle(box);
          if (style.textOverflow === 'ellipsis' && /hidden|clip/.test(style.overflowX) &&
              box.clientWidth && box.scrollWidth > box.clientWidth + 1) {
            columns.get(cell.cellIndex).add(cell);
            break;
          }
        }
      }
    }
    const m = BAD.exec(t);
    if (m && raw.length < 20) raw.push({ token: m[2] || m[0], text: t.slice(0, 80), ...where(el) });
    if (el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1) {
      const cs = getComputedStyle(el);
      const item = { text: t.slice(0, 50), by: el.scrollWidth - el.clientWidth, ...where(el) };
      if (/hidden|clip/.test(cs.overflowX)) { if (cs.textOverflow !== 'ellipsis' && clipped.length < 20) clipped.push(item); } else if (cs.overflowX === 'visible' && spills.length < 20) spills.push(item);
    }
  }
  for (const columns of emailColumns.values()) {
    for (const [index, cells] of columns) {
      if (cells.size < 2) continue;
      ux.push({check: 'email-truncated', level: 'low', detail: `表格第${index + 1}列多行邮箱被省略号截断，需悬停或展开核对`, at: where(cells.values().next().value)});
    }
  }
  for (const claim of claims) {
    const panel = claim.closest('.el-card__body,.ant-card-body,section,[role="region"],[role="dialog"],form');
    if (!panel || panel.querySelector('[aria-busy="true"]')) continue;
    const controls = Array.from(panel.querySelectorAll('table input[type=checkbox], [role=tree] input[type=checkbox], [role=treeitem][aria-checked], [role=tree] [role=checkbox]'))
      .filter(x => shown(x.closest('label') || x));
    if (controls.length < 2 || controls.some(x => x.checked || x.indeterminate ||
        x.matches('[aria-checked="true"],[aria-checked="mixed"]') || x.closest('.is-checked,.is-indeterminate'))) continue;
    ux.push({check: 'permission-selection', level: 'medium', detail: '界面说明拥有全部权限，但同一面板的可见权限选项均未勾选', at: where(claim)});
    break;
  }
  const de = document.documentElement;
  const busy = [...document.querySelectorAll('[aria-busy="true"],.el-loading-mask,.ant-spin-spinning,.t-loading__parent .t-loading')].some(shown);
  // Count data rows, not a table component's empty placeholder or header.
  // Two visible cells exclude the usual colspan placeholders and skeletons.
  const tables = new Map();
  for (const row of document.querySelectorAll('tbody > tr,[role="row"]')) {
    const table = row.closest('table,[role="grid"],[role="table"]');
    if (!table || !shown(row) || row.matches('.ant-table-placeholder,[aria-hidden="true"]') ||
        row.closest('thead,tfoot,[hidden],[aria-hidden="true"]')) continue;
    const cells = [...row.children].filter(c => c.matches('td,[role="cell"],[role="gridcell"]') && shown(c));
    if (cells.length >= 2 && cells.some(c => c.innerText.trim().length))
      tables.set(table, (tables.get(table) || 0) + 1);
  }
  const tableRows = Math.max(0, ...tables.values());
  const totals = [...document.querySelectorAll('.el-pagination__total,.ant-pagination-total-text')].filter(shown);
  const match = totals.length === 1 &&
    /^(?:共\s*(\d+)\s*条|Total\s+(\d+)(?:\s+items?)?)$/i.exec(totals[0].innerText.trim());
  const paginationTotal = match ? Number(match[1] || match[2]) : null;
  return { textLen, raw, clipped, spills, ux, busy, tableRows, paginationTotal, pageScroll: de.scrollWidth > window.innerWidth + 1 ? de.scrollWidth - window.innerWidth : 0 };
}

// `injected`: the state was made by letting a request fail. The request library then rejects with a message that only
// restates that failure ("Request failed with status code 500"); when the page does not catch it, the browser logs it as
// an uncaught error. That is the injected failure itself, not a defect of its own: it is kept apart as
// "request-error-uncaught" (low) and is not counted with the script errors.
const RESTATES = /(Request failed with status code \d+|Network Error|ERR_NETWORK|timeout of \d+ ?ms exceeded|^(Uncaught \(in promise\) )?(AxiosError|FetchError|HTTPError)(: (AxiosError|FetchError|HTTPError))?$|Failed to fetch|status code [45]\d\d)/i;
function newProblems(base, cur, baseErrors = [], curErrors = [], injected = false) {
  const out = [];
  if (!base || !cur) return out;
  for (const finding of cur.ux || []) {
    if (!(base.ux || []).some(old => old.check === finding.check && old.detail === finding.detail)) out.push(finding);
  }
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
