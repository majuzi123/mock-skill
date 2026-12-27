'use strict';

// Runs in the page. Only counts and flags leave the DOM. Keep typed values and
// element identities local to one browser context, never in the saved trace.
function observeUX() {
  const form = '[role="dialog"],dialog,.el-drawer,.ant-modal';
  const text = 'textarea,input:not([type]),input[type=text],input[type=search]';
  const busy = '[aria-busy=true],.el-loading-mask,.ant-spin-spinning,.t-loading__parent .t-loading,.vxe-grid.is--loading';
  const button = 'button,[role=button],input[type=submit]';
  const visible = (el) => el.isConnected && el.getClientRects().length &&
    getComputedStyle(el).visibility !== 'hidden' && getComputedStyle(el).opacity !== '0';
  const shown = (selector) => [...document.querySelectorAll(selector)].filter(visible);
  const disabled = (el) => el.matches(':disabled,[aria-disabled=true],.is-disabled,.is-loading');
  const inputs = new Map();
  let pressed, fields, beforeBusy, beforeErrors, previous, previousRows, markers;
  const errors = () => {
    const alerts = shown('[role=alert],.el-alert,.ant-alert,.el-form-item__error,.ant-form-item-explain-error,[aria-live],.error,.error-message,.ant-notification-notice,.vxe-modal--content');
    const lines = document.body.innerText.split(/\n/).filter((v) =>
      /失败|错误|异常|出错|重试|超时|无法加载|未能|error|failed|retry|try again|timed? out|unavailable/i.test(v));
    return lines.concat(alerts.map((e) => e.innerText?.trim()).filter(Boolean));
  };
  const cells = () => new Set(shown('tbody td,[role=cell],[role=gridcell]').map((el) => el.innerText.trim()));
  const snapshot = () => [...inputs].filter(([el, v]) => visible(el) && el.value === v);
  document.addEventListener('input', (e) => {
    const el = e.target;
    if (window.__functionStep == null || !el.matches?.(text) || el.autocomplete === 'one-time-code') return;
    if (el.value.trim()) inputs.set(el, el.value);
    else inputs.delete(el);
  }, true);
  document.addEventListener('click', (e) => {
    const el = e.target.closest?.(button);
    if (window.__functionStep == null || !el || disabled(el)) return;
    pressed = el;
    const parent = el.closest(form) || el.closest('form');
    fields = snapshot().filter(([input]) => parent ? parent.contains(input) : !input.closest(form));
  }, true);

  window.__functionUX = {
    begin({ write, failure, refresh }) {
      pressed = null;
      fields = [];
      beforeBusy = new Set(shown(busy));
      beforeErrors = failure ? new Set(errors()) : null;
      if (refresh) previousRows = cells();
      markers = write ? snapshot() : [];
    },
    sample() {
      return {
        loading: shown(busy).some((el) => !beforeBusy.has(el)),
        disabled: !!pressed && !!visible(pressed) && disabled(pressed),
        inline: !!beforeErrors && errors().some((v) => !beforeErrors.has(v)),
      };
    },
    finish({ cancel, open, refresh }) {
      const result = this.sample();
      // Lost input requires the very same field still visible, or a form
      // containing edited data disappearing. An untouched prefill is not a draft.
      const edits = pressed ? fields : markers;
      result.edited = edits.length;
      result.cleared = edits.filter(([el]) => visible(el) && !el.value.trim()).length;
      result.closed = edits.filter(([el]) => !visible(el) && !shown(form).length && !!el.closest(form)).length;
      if (previous?.length && open) {
        result.afterCancel = shown(text).filter((el) => el.closest(form) && previous.includes(el.value)).length;
      }
      previous = cancel && !shown(form).length ? edits.map(([, v]) => v).filter((v) => v.length >= 6) : [];
      if (refresh?.length && previousRows && !shown(form).length) {
        const now = cells();
        result.refresh = refresh.filter(([old, value]) => previousRows.has(old) && !previousRows.has(value))
          .map(([old, value]) => ({ oldVisible: now.has(old), newVisible: now.has(value) }));
      }
      return result;
    },
  };
}

module.exports = { observeUX };
