'use strict';

// Executed in a browser. Do not persist input values, names or request bodies.
function inspect() {
  const visible = el => el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
  const dialog = [...document.querySelectorAll('[role=dialog],dialog,.el-dialog,.ant-modal-content,.el-drawer')].filter(visible).at(-1);
  const fields = dialog ? [...dialog.querySelectorAll('input:not([type]),input[type=text],input[type=email],textarea')]
    .filter(el => visible(el) && !el.disabled && !el.readOnly) : [];
  const rows = [...document.querySelectorAll('tbody tr,[role=rowgroup] [role=row]')].filter(visible);
  return {
    dialog: !!dialog, fields: fields.length, empty: fields.filter(el => !el.value.trim()).length,
    placeholder: !!dialog && /请自行完善|暂未实现|尚未实现|under construction|not implemented/i.test(dialog.innerText),
    rows: rows.length, unnamed: rows.filter(row => {
      const cells = [...row.querySelectorAll('td,[role=cell]')];
      return cells.length > 1 && cells.slice(0,-1).some(c => !c.innerText.trim() && !c.querySelector('input,img,svg,button'));
    }).length,
    successes: (window.__uxMsgs || []).filter(t => /成功|\bsuccess(?:ful(?:ly)?)?\b/i.test(t)
      && !/未成功|不成功|失败|unsuccessful|not successful/i.test(t)).length,
  };
}

// An explicit synthetic identifier is useful for clients that dereference the result
// of a create request. Only infer its field from an empty identifier in the request.
function createReply(envelope, submitted) {
  if (!submitted || typeof submitted !== 'object' || envelope.data !== null) return;
  const field = ['id','key'].find(k => Object.hasOwn(submitted, k) && [null,''].includes(submitted[k]));
  if (field) return { ...envelope, data: { [field]: 100000001 } };
}

function finding(c) {
  const e = c.commitEvidence;
  // Derived variants vary a later request, not the original submit.
  if (c.kind === 'click-then' || !e || c.actionErrors?.length || c.skippedActions?.length || !e.success || !e.closed ||
      !e.fields || e.fields !== e.empty || !e.mockedWrites.length) return;
  if (!e.placeholder && !(e.moreRows && e.moreUnnamed)) return;
  return {
    relation: 'blank-form-success', level: 'high', endpoint: e.mockedWrites[0],
    situations: ['empty-submit', 'mock-success'], candidates: [c.id], endpointVisible: true,
    note: '弹窗中 ' + e.fields + ' 个可编辑文本框全部为空，提交后弹窗关闭并提示成功。' +
      (e.placeholder ? '表单仍含未实现的占位说明。' : '表格增加了含空白单元格的行。') +
      '写请求由工具模拟成功，不能据此断定后端已保存。',
  };
}
module.exports = { inspect, createReply, finding };

// Pair only when the same operation actually reached the same write endpoint.
// A failed refresh *after* a successful save must not qualify.
function pairs(candidates) {
  const byId = new Map(candidates.map(c => [c.id,c]));
  const related = new Map();
  for (const c of candidates) {
    const trial = c.commitEvidence, control = byId.get(c.controlId);
    const reference = control?.commitEvidence;
    if (!trial || !reference || !trial.failedWrites?.length || trial.mockedWrites.length ||
        c.actionErrors?.length || control.actionErrors?.length || c.skippedActions?.length || control.skippedActions?.length ||
        trial.fields !== reference.fields || trial.empty !== reference.empty) continue;
    const endpoint = trial.failedWrites.find(k => reference.mockedWrites.includes(k));
    if (!endpoint || reference.failedWrites?.length || !reference.success) continue;
    const feedback = e => ({ successMessage: e.success, dialogClosed: e.closed, addedRows: e.moreRows });
    const pair = { endpoint, controlId:control.id, failureId:c.id, simulatedSuccess:feedback(reference), http500:feedback(trial) };
    related.set(c.id, pair);
    if (!related.has(control.id)) related.set(control.id, pair);
  }
  return related;
}
module.exports.pairs = pairs;
