'use strict';

// Work only inside the visible dialog identified by the inferred edit input.
// Never write values into the component state or bypass form validation.
async function submitEdit(page, { anchor, submit, allowClosed, preserve, creating, value = 'UX-edit-731' }, settle) {
  const dialog = page.locator('[role="dialog"]:visible');
  const evidence = { filled: [], outcome: 'closed' };
  if (allowClosed && !await dialog.count()) return evidence;
  const field = page.locator(anchor + ' >> visible=true');
  if (await dialog.count() !== 1 || await field.count() !== 1 ||
      !await field.evaluate((el) => !!el.closest('[role="dialog"]'))) {
    throw Error('cannot identify one visible edit dialog and input');
  }
  const timeout = 2000;
  if (!preserve && await field.isEditable()) {
    await field.fill(value, { timeout });
    evidence.filled.push('anchor');
  }
  const required = dialog.locator('.el-form-item.is-required:visible, .ant-form-item:has(.ant-form-item-required):visible');
  for (const item of await required.all()) {
    // Mock creation only. Never toggle an existing choice or a lone consent box.
    if (creating) {
      const groups = item.locator(':is(.el-checkbox-group,.ant-checkbox-group):visible');
      const count = await groups.count();
      if (count) {
        if (count !== 1 || await groups.locator('input:checked,[aria-checked="true"],[aria-checked="mixed"],input:indeterminate').count()) continue;
        const options = groups.locator('label:visible:has(input[type=checkbox])');
        if (await options.count() < 2) continue;
        const available = options.filter({
          hasNot: page.locator('input:disabled, [aria-disabled="true"]')
        });
        for (const label of await available.all()) {
          if (await label.evaluate(el => !!el.closest('.is-disabled,.ant-checkbox-wrapper-disabled,[aria-disabled="true"]'))) continue;
          const box = label.locator('input[type=checkbox]');
          if (await box.count() !== 1) continue;
          await label.click({ timeout });
          await settle();
          if (!await box.isChecked({ timeout })) throw Error('required choice was not selected');
          evidence.filled.push('checkbox-group');
          break;
        }
        continue;
      }
    }
    const select = item.locator('.el-select:visible');
    if (await select.count()) {
      if (await select.locator('.el-select__placeholder:not(.is-transparent), .el-tag, .el-select__tags-text').count()) continue;
      if (await select.locator('.is-disabled').count()) continue;
      // Element UI (Vue 2) keeps the selected label in a readonly input, without ARIA popup metadata.
      const legacy = select.locator('input.el-input__inner[readonly]:not([role])');
      if (await legacy.count() === 1 && (await legacy.inputValue()).trim()) continue;
      if (creating && await legacy.count() === 1) {
        await select.click({ timeout });
        await settle();
        const popup = page.locator('.el-select-dropdown:visible');
        if (await popup.count() !== 1) throw Error('cannot identify one visible list of options');
        await popup.locator('li.el-select-dropdown__item:visible:not(.is-disabled)').first().click({ timeout });
        evidence.filled.push('select');
        await settle();
        continue;
      }
      const id = await select.locator('[role="combobox"]').getAttribute('aria-controls', { timeout });
      if (!id || !/^[\w-]+$/.test(id)) throw Error('cannot identify required select popup');
      await select.click({ timeout });
      // In fast runs the page clock is paused between actions, including popup transitions.
      await settle();
      // The popup may be teleported to the document body. Match only this select's own list.
      await page.locator('[id="' + id + '"] [role="option"]:visible:not(.is-disabled):not([aria-disabled="true"])')
        .first().click({ timeout });
      evidence.filled.push('select');
      await settle();
      continue;
    }
    const text = item.locator('input[type="text"]:visible:not([role]), input:not([type]):visible:not([role]), textarea:visible, [contenteditable="true"]:visible' +
      (creating ? ', input:is([type=password],[type=email],[type=tel]):visible' : ''));
    if (await text.count() !== 1 || !await text.isEditable()) continue;
    const editor = await text.evaluate((el) => el.isContentEditable);
    const value = editor ? await text.innerText() : await text.inputValue();
    if (value.replace(/[\s\u200b\ufeff]/g, '')) continue;
    let sample = 'Test731';
    if (creating) {
      const hint = await text.evaluate((el) => [el.type, el.placeholder, el.name,
        el.closest('.el-form-item,.ant-form-item')?.querySelector('label')?.innerText].join(' '));
      if (/密码|password/i.test(hint)) sample = 'Test-only!731';
      else if (/邮箱|邮件|e-?mail/i.test(hint)) sample = 'ux731@example.invalid';
      else if (/手机|电话|\btel\b|mobile/i.test(hint)) sample = '13800000731';
    }
    await text.fill(sample, { timeout });
    evidence.filled.push(editor ? 'editor' : 'text');
    if (editor) await settle();
  }
  const primary = submit.click.replaceAll(':not([disabled]):not(.is-disabled):not([aria-disabled="true"])', '');
  let button = page.locator(primary + ' >> visible=true');
  if (!await button.count() && submit.or) button = page.locator(submit.or + ' >> visible=true');
  if (await button.count() !== 1 || !await button.evaluate((el) => !!el.closest('[role="dialog"]'))) {
    throw Error('cannot identify one edit submit control');
  }
  if (allowClosed && (await button.isDisabled() || await button.evaluate((el) => el.classList.contains('is-disabled')))) {
    return { ...evidence, outcome: 'disabled' };
  }
  await button.click({ timeout });
  return { ...evidence, outcome: 'clicked' };
}

module.exports = { submitEdit };
