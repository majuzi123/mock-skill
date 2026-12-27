'use strict';
// Element UI/Plus dropdowns mount their menu outside the trigger's DOM.
// Join the two by sibling slots in the original template, not by matching text.
function menuEntry(node, buttons) {
  const name = n => (n.tag || '').toLowerCase().replaceAll('-', '');
  const elements = n => n.children.filter(c => c.type === 1);
  const slot = n => {
    const p = n.props.find(x => (x.type===7 && x.name==='slot') || (x.type===6 && x.name==='slot'));
    if (!p) return 'default';
    return p.type===6 ? p.value?.content : (p.arg?.isStatic && p.arg.content);
  };
  const dirs = node.props.filter(p => p.type===7 && p.name==='bind');
  if (dirs.some(p => !p.arg?.isStatic || ['trigger','splitButton','split-button','disabled'].includes(p.arg.content))) return;
  if (node.props.some(p => p.type===6 && (['disabled','split-button'].includes(p.name) ||
      (p.name==='trigger' && p.value?.content!=='hover')))) return;
  const children=elements(node);
  const menus=children.filter(n => slot(n)==='dropdown');
  let controls=children.filter(n => slot(n)==='default');
  if (controls.length===1 && name(controls[0])==='template') controls=elements(controls[0]);
  if (menus.length!==1 || controls.length!==1) return;
  const trigger=buttons.get(controls[0]);
  if (!trigger) return;
  function visit(n) {
    if (name(n)==='eldropdown') return;
    const item=buttons.get(n);
    if (item) item.hoverBefore=trigger.id;
    for (const child of elements(n)) visit(child);
  }
  visit(menus[0]);
}
module.exports = {menuEntry};
