'use strict';

// Marker strings are synthetic. Keep request values and user input out of traces.
const values = { A: 'TrialA731', B: 'TrialB732' };
const draft = 'DraftUX731';
const dialog = ':is([role=dialog],dialog,.el-dialog,.ant-modal-content,.el-drawer):visible';
const editable = ':is(input:not([type]),input[type=text],input[type=search],textarea):visible:not([disabled],[readonly],[role=combobox])';

function probes(scenario, seeds) {
  const spec = scenario.queryProbe;
  let input, field, draftVerified = false;

  async function prepare(page, action) {
    if (action.markDraft) {
      const fields = page.locator(dialog).locator(editable);
      // Skip date/time and combobox widgets that also expose text inputs.
      const candidates = await fields.evaluateAll(els => els.map(el =>
        !el.closest('.el-date-editor,.el-select,.ant-picker,.ant-select,[role=combobox]')));
      const index = candidates.indexOf(true);
      if (index < 0) throw Error('missing draft field');
      const target = fields.nth(index);
      await target.fill(draft, {timeout: 1200});
      draftVerified = await target.inputValue({timeout: 800}) === draft;
      if (!draftVerified) throw Error('draft not accepted');
      return;
    }
    // The submit button may become disabled during a request. Resolve its
    // form independently of that state, including at later checkpoints.
    const selector = action.click.replaceAll(':not([disabled]):not(.is-disabled):not([aria-disabled="true"])', '');
    const target = page.locator(selector + ' >> visible=true');
    if (await target.count() !== 1) throw Error('ambiguous form control');
    if (action.query) {
      // Look only in the nearest filter group, never in global navigation.
      if (!input) {
        let group = target;
        for (let n = 0; n < 6; n++) {
          group = group.locator('..');
          if (await group.evaluate(e => e.matches('body,html') || e.querySelector('table,[role=grid]') !== null)) break;
          const fields = group.locator(editable);
          if (await fields.count()) { input = fields.first(); break; }
        }
      }
      if (!input) throw Error('missing local query input');
      await input.fill(values[action.query], { timeout: 1200 });
    } else if (action.draft !== undefined) {
      const scope = page.locator(dialog).filter({ has: target }).last();
      const field = scope.locator(editable).first();
      if (!await field.isVisible()) throw Error('missing dialog text field');
      if (action.draft) await field.fill(draft, { timeout: 1200 });
      draftVerified = ((await field.inputValue({ timeout: 800 })) === draft) === action.draft;
      if (!draftVerified) throw Error('draft marker not verified');
    }
  }

  function queryReply(key, body, query, step, ev) {
    const seed = seeds.get(key);
    if (!seed || seed.status !== 200 || !seed.json) return;
    const params = key.startsWith('POST ') ? body : query;
    const keys = Object.keys(params || {}).filter(k => params[k] === values[step.query]);
    ev.query = keys.length === 1 && (!field || field === keys[0]) ? step.query : 'other';
    if (step.fail) return { status: 500, body: { msg: '请求失败' } };
    if (ev.query === 'other') return;
    field = keys[0];
    const data = structuredClone(seed.json);
    const rows = spec.items ? spec.items.split('.').reduce((o,k) => Object.hasOwn(o || {}, k) ? o[k] : undefined, data) : data;
    if (!Array.isArray(rows) || !rows[0] || !Object.hasOwn(rows[0], field) || typeof rows[0][field] !== 'string') return;
    rows[0][field] = values[step.query];
    return { status: 200, body: data, hold: step.hold ? 'A' : undefined };
  }

  async function snapshot(page) {
    if (spec) {
      const value = await input?.inputValue({ timeout: 800 });
      const rows = await page.locator('tbody tr:visible,[role=row]:visible').evaluateAll((elements, values) =>
        Object.keys(values).filter(k => elements.some(el => el.innerText.includes(values[k]))), values);
      return { input: Object.keys(values).find(k => value === values[k]) || 'other', rows };
    }
    const scope = page.locator(dialog);
    if (scenario.interrupt) {
      const cancel = scope.locator(scenario.interrupt + ' >> visible=true');
      return { dialog: !!await scope.count(), sameCancel: await cancel.count() === 1 };
    }
    const fields = await scope.locator(editable).evaluateAll((els, marker) =>
      els.length ? els.some(e => e.value === marker) : null, draft);
    const extra = scenario.pathProbe ? {
      draftInTable: await page.locator('tbody tr:visible,[role=row]:visible').evaluateAll(
        (els, marker) => els.some(el => el.innerText.includes(marker)), draft)
    } : {};
    return { dialog: !!await scope.count(), residue: fields, draftVerified, ...extra };
  }
  return { prepare, queryReply, snapshot };
}
module.exports = { probes };
