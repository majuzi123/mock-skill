#!/usr/bin/env node
'use strict';

// 内容清单：列出源码里“可能显示、但不一定总是显示”的每一块界面内容，并（可选）给它们打上标记。
//   branch   带 v-if / v-else-if / v-else / v-show 的元素
//   overlay  弹窗、抽屉、气泡确认框等浮层组件
//   tab      标签页的每一页
//   message  脚本里弹出的提示、通知、确认框（文字写死的才列入）
// 每一项记录：所在文件和行号、显示条件、里面的固定文字、所在的上一级内容（比如“在某个弹窗里”）。
// 加 --apply 时，在每一项的根元素上写入 data-u="<编号>"，渲染时就能知道哪些内容已经显示出来。
// 标记直接写进源码文件（同一行内插入，不改变行号）；用 git checkout 还原。正式使用时应改成构建插件。
//   node content-inventory.js --root <仓库> [--apply] --out inventory.json

const fs = require('fs');
const path = require('path');
const { parse } = require('@vue/compiler-sfc');

function arg(name) { const a = process.argv; const i = a.indexOf(`--${name}`); return i >= 0 ? (a[i + 1] && !a[i + 1].startsWith('--') ? a[i + 1] : true) : null; }
function listVue(root, dir, out = []) {
  const abs = path.join(root, dir);
  if (!fs.existsSync(abs)) return out;
  for (const e of fs.readdirSync(abs, { withFileTypes: true })) {
    if (e.name === 'node_modules' || e.name.startsWith('.')) continue;
    const rel = path.join(dir, e.name);
    if (e.isDirectory()) listVue(root, rel, out); else if (e.name.endsWith('.vue')) out.push(rel);
  }
  return out.sort();
}
const OVERLAY = /(^|-)(dialog|drawer|modal|popconfirm|popover)$/i;
const NO_DOM = new Set(['template', 'slot', 'transition', 'transition-group', 'keep-alive', 'router-view', 'component', 'teleport', 'suspense']);
const kebab = (t) => t.replace(/([a-z0-9])([A-Z])/g, '$1-$2').toLowerCase();

function staticText(node, limit = 60) {
  let out = '';
  const walk = (n) => {
    if (out.length > limit) return;
    if (n.type === 2) out += ` ${n.content.trim()}`;
    for (const p of n.props || []) if (p.type === 6 && ['title', 'label', 'placeholder', 'description', 'content', 'empty-text'].includes(p.name) && p.value) out += ` ${p.value.content}`;
    for (const c of n.children || []) walk(c);
  };
  walk(node);
  return out.replace(/\s+/g, ' ').trim().slice(0, limit);
}

// Literal parts of a string that may contain ${...} holes; used to recognise the text on screen.
function segments(raw) { return String(raw).split(/\$\{[^}]*\}/).map((x) => x.trim()).filter(Boolean); }

// Bubbles such as el-popconfirm are moved out of their place by the component library, so the marker is lost.
// They are recognised by their title text instead.
function titlePattern(node) {
  for (const p of node.props || []) {
    if (p.type === 6 && ['title', 'content'].includes(p.name) && p.value && p.value.content.trim().length >= 2) return [p.value.content.trim()];
    if (p.type === 7 && p.name === 'bind' && p.arg && ['title', 'content'].includes(p.arg.content) && p.exp) {
      const m = /^\s*(['"`])([\s\S]*)\1\s*$/.exec(p.exp.content);
      if (m && segments(m[2]).join('').length >= 4) return segments(m[2]);
    }
  }
  return null;
}

function scanMessages(file, code, startLine, units, nextId) {
  const re = /(?<![\w$.])(?:this\.|proxy\.|vm\.)?(ElMessageBox|MessageBox|ElMessage|ElNotification|Notification|Message|\$message|\$notify|\$confirm|\$alert|\$msgbox|message)\s*(?:\.\s*(success|error|warning|info|confirm|alert|prompt))?\s*\(\s*(?:\{[^}]*?(?:message|title)\s*:\s*)?(['"`])((?:(?!\3).){2,80})\3/g;
  let m;
  while ((m = re.exec(code))) {
    const text = m[4].replace(/\$\{[^}]*\}/g, '').trim();
    if (text.length < 2) continue;
    const line = startLine + code.slice(0, m.index).split('\n').length - 1;
    units.push({ id: nextId(), kind: 'message', file, line, condition: `${m[1]}${m[2] ? `.${m[2]}` : ''}(...)`, text, pattern: segments(m[4]), parent: null, observable: 'text' });
  }
}

function main() {
  const root = path.resolve(arg('root'));
  const apply = !!arg('apply');
  const verify = !!arg('verify-marked');
  if (apply && verify) throw Error('Cannot verify and rewrite source marks in one pass');
  const units = []; const selections = []; const tabs = [];
  // Elements with a click handler get a mark of their own (data-uxb="bN"), so that a click can be aimed at exactly
  // this element: a button without text can be clicked, and two buttons with the same text are not confused.
  const buttons = []; let nb = 0;
  let n = 0;
  const nextId = () => `u${(n += 1)}`;
  let touched = 0;
  for (const file of listVue(root, 'src')) {
    let source = fs.readFileSync(path.join(root, file), 'utf8');
    const original = source;
    if (!apply && (verify || arg('read-marked'))) source = source.replace(/ data-(?:u|uxb)="[^"]*"/g, '');
    if (source.includes('data-u="') || source.includes('data-uxb="')) { console.error(`already instrumented: ${file} (restore it first)`); process.exit(2); }
    let sfc;
    try { sfc = parse(source, { filename: file }).descriptor; } catch (e) { if (verify && original !== source) throw e; continue; }
    const inserts = [];
    if (sfc.template && sfc.template.ast) {
      const mark = (node, id, attr = 'data-u') => {
        // 在开始标签的标签名后面插入标记。没有自己 DOM 元素的标签（template 等）改为标在它的子元素上。
        if (node.type !== 1) return 0;
        if (NO_DOM.has(kebab(node.tag))) { let c = 0; for (const ch of node.children || []) c += mark(ch, id, attr); return c; }
        const off = node.loc.start.offset;
        if (source.slice(off, off + node.tag.length + 1) !== `<${node.tag}`) return 0;
        inserts.push({ at: off + node.tag.length + 1, id, attr });
        return 1;
      };
      const byNode = new WeakMap();
      const visit = (node, ctx) => {
        if (node.type !== 1) return;
        const dir = (name) => (node.props || []).find((p) => p.type === 7 && p.name === name);
        const dIf = dir('if'); const dElseIf = dir('else-if'); const dElse = dir('else'); const dShow = dir('show');
        const tag = kebab(node.tag);
        let kind = null; let condition = '';
        if (dIf || dElseIf || dElse) { kind = 'branch'; condition = dIf ? `v-if="${dIf.exp ? dIf.exp.content : ''}"` : dElseIf ? `v-else-if="${dElseIf.exp ? dElseIf.exp.content : ''}"` : 'v-else'; }
        else if (dShow) { kind = 'branch'; condition = `v-show="${dShow.exp ? dShow.exp.content : ''}"`; }
        if (OVERLAY.test(tag)) {
          const model = (node.props || []).find((p) => p.type === 7 && (p.name === 'model' || (p.name === 'bind' && p.arg && /^(visible|model-value|visible\.sync)$/.test(p.arg.content))));
          condition = [condition, `<${node.tag}${model && model.exp ? ` visible="${model.exp.content}"` : ''}>`].filter(Boolean).join(' ');
          kind = 'overlay';
        } else if (/(^|-)tab-pane$/.test(tag)) { kind = kind || 'tab'; condition = condition || `<${node.tag}>`; }
        let inner = ctx;
        const onClick = (node.props || []).find((p) => p.type === 7 && p.name === 'on' && p.arg && p.arg.content === 'click');
        if (onClick && !NO_DOM.has(tag)) {
          const id = `b${(nb += 1)}`;
          if (mark(node, id, 'data-uxb')) {
            const item = { id, file, line: node.loc.start.line, tag: node.tag, tip: ctx.tip || '', selection: false };
            buttons.push(item);
            byNode.set(node,item);
          }
        }
        // a tooltip around an icon button is its only name
        const tipAttr = /tooltip/.test(tag) ? (node.props || []).find((p) => p.type === 6 && ['content', 'title'].includes(p.name) && p.value) : null;
        if (tipAttr) inner = { ...inner, tip: tipAttr.value.content };
        // a table whose rows can be ticked
        if (/table-column$/.test(tag) && (node.props || []).some((p) => p.type === 6 && p.name === 'type' && p.value && p.value.content === 'selection')) selections.push({ file, line: node.loc.start.line });
        if (/(^|-)tab-pane$/.test(tag)) { const at = (name) => { const a = (node.props || []).find((p) => p.type === 6 && p.name === name && p.value); return a ? a.value.content : ''; }; tabs.push({ file, line: node.loc.start.line, label: at('label') || at('tab') || at('title'), name: at('name') || at('key') }); }
        if (kind) {
          const id = nextId();
          let marked = mark(node, id);
          // Component libraries and wrapper components do not always forward attributes to the element they render
          // (el-scrollbar and el-table-column are common examples), or they render the content elsewhere. The children
          // only exist when this branch is active, so carrying the same id on their first real DOM node is a safe
          // fallback that still disappears with the branch itself.
          if (kind && /[A-Z-]/.test(node.tag) && !NO_DOM.has(tag)) for (const ch of node.children || []) marked += mark(ch, id);
          const unit = { id, kind, file, line: node.loc.start.line, endLine: node.loc.end.line, tag: node.tag, condition: condition.replace(/\s+/g, ' ').slice(0, 200), text: staticText(node), parent: ctx.parent, perRow: ctx.perRow, observable: marked ? 'marker' : 'none' };
          const tp = /popconfirm|popover|tooltip/.test(tag) ? titlePattern(node) : null;
          if (tp) { unit.pattern = tp; unit.observable = 'text'; }
          units.push(unit);
          inner = { ...inner, parent: id };
        }
        const loops = !!dir('for') || (node.props || []).some((p) => (p.type === 7 && p.name === 'slot' && p.exp) || (p.type === 6 && p.name === 'slot-scope'));
        if (loops) inner = { ...inner, perRow: true };
        for (const ch of node.children || []) visit(ch, inner);
        if (tag==='el-dropdown') require('./menu-entry').menuEntry(node,byNode);
      };
      for (const ch of sfc.template.ast.children) visit(ch, { parent: null, perRow: false });
    }
    for (const s of [sfc.script, sfc.scriptSetup]) if (s) scanMessages(file, s.content, source.slice(0, s.loc.start.offset).split('\n').length, units, nextId); // counted from the offset: the reported line is one too high in some files
    if (verify || (apply && inserts.length)) {
      let out = source;
      // 同一个元素可能同时属于几项内容（例如外层是 <template v-if>，自己又带 v-else）：编号写在同一个属性里，用空格隔开
      const byAt = new Map();
      for (const ins of inserts) byAt.set(ins.at, (byAt.get(ins.at) || []).concat(ins.id));
      const attrsAt = new Map();
      for (const ins of inserts) { const m = attrsAt.get(ins.at) || {}; (m[ins.attr || 'data-u'] = m[ins.attr || 'data-u'] || []).push(ins.id); attrsAt.set(ins.at, m); }
      for (const [at, m] of [...attrsAt].sort((a, b) => b[0] - a[0])) out = out.slice(0, at) + Object.entries(m).map(([attr, ids]) => ` ${attr}="${ids.join(' ')}"`).join('') + out.slice(at);
      if (verify && original !== out) throw Error('Source marks differ from current inventory: ' + file);
      if (apply) {
        fs.writeFileSync(path.join(root, file), out);
        touched += 1;
      }
    }
  }
  // 页面文件之外的 ts/js 里弹出的提示（请求封装、组合函数）
  const scanJs = (dir) => {
    const abs = path.join(root, dir);
    if (!fs.existsSync(abs)) return;
    for (const e of fs.readdirSync(abs, { withFileTypes: true })) {
      const rel = path.join(dir, e.name);
      if (e.isDirectory()) { if (e.name !== 'node_modules') scanJs(rel); } else if (/\.(ts|tsx|js|jsx)$/.test(e.name) && !/\.d\.ts$/.test(e.name)) scanMessages(rel, fs.readFileSync(path.join(root, rel), 'utf8'), 1, units, nextId);
    }
  };
  scanJs('src');
  const out = arg('out');
  fs.mkdirSync(path.dirname(path.resolve(out)), { recursive: true });
  fs.writeFileSync(out, JSON.stringify({ root: path.basename(root), instrumented: apply || verify, units, buttons, selections, tabs }, null, 1) + '\n');
  const by = {};
  for (const u of units) by[u.kind] = (by[u.kind] || 0) + 1;
  console.log(`${path.basename(root)}: ${units.length} units ${JSON.stringify(by)}; unobservable=${units.filter((u) => u.observable === 'none').length}; files written=${touched}`);
}

main();
