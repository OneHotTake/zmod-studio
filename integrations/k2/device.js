const el = id => document.getElementById(id);
const headers = {'X-K2-Device': '1'};
let uid = '', bay = '', busy = false;
function add(parent, tag, text, cls) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.textContent = text;
  parent.append(node);
  return node;
}
async function refresh() {
  if (busy) return;
  busy = true;
  el('refresh').disabled = true;
  try {
    const res = await fetch('/status', {headers, cache:'no-store'});
    if (!res.ok) throw Error();
    const {temps, slots, review, machine, storage} = await res.json();
    el('machine').textContent = machine;
    el('mode').textContent = storage ? 'Manual file transfer' : 'Local review only';
    bay = review?.matches.length === 1 ? review.matches[0] : '';
    el('store').hidden = !storage || !bay || !!review?.transfer;
    el('transfer').textContent = review?.transfer || '';
    el('status').textContent = 'Nozzle '+temps[0]+' °C   ·   Bed '+temps[1]+' °C   ·   Chamber '+temps[2]+' °C   ·   Updated '+new Date().toLocaleTimeString();
    el('boxes').replaceChildren();
    for (let box=1; box<=slots.length/4; box++) {
      add(el('boxes'),'h2','CFS '+box);
      const grid = add(el('boxes'),'div','','bays');
      for (const slot of slots.slice(4*box-4,4*box)) {
        const card = add(grid,'div','','card');
        card.setAttribute('aria-disabled',String(!slot.loaded));
        const row = add(card,'div','','stat');
        add(row,'h3',slot.bay);
        add(row,'div','','swatch').style.backgroundColor = slot.color;
        add(card,'p',slot.loaded ? slot.name || slot.material : 'Empty');
        add(card,'small',slot.loaded ? (slot.preset ? slot.color : 'No matching preset') : 'Input '+slot.number);
      }
    }
    uid = review ? review.uid : '';
    el('clear').hidden = !review;
    el('job').textContent = review ? review.preset+' · '+review.color+' · '+(
      review.matches.length===1 ? 'Matching bay '+review.matches[0] :
      review.matches.length ? 'Multiple matches. Check bays '+review.matches.join(', ') :
      'No exact match. Check filament and color.') : 'Use Print in the modified Studio or Upload in stock Studio for local review.';
    el('hash').textContent = review ? 'SHA-256 '+review.digest.slice(0,16)+'… · Review expires after 30 minutes.' : '';
  } catch {
    el('boxes').replaceChildren();
    el('status').textContent = 'Inventory unavailable. Check that K2 and the CFS units are connected.';
    el('clear').hidden = el('store').hidden = true;
    el('job').textContent = 'Cannot verify material assignments.';
    el('hash').textContent = '';
  } finally {
    busy = false;
    el('refresh').disabled = false;
  }
}
el('store').onclick = async () => {
  if (busy || !uid || !bay || el('store').hidden) return;
  if (!confirm('Send this slice to printer storage? Check bay '+bay+' again on the printer. No print will start.')) return;
  busy = true;
  el('store').disabled = el('clear').disabled = true;
  let ok = false;
  try {
    ok = (await fetch('/store/'+uid+'/'+bay, {method:'POST',headers})).ok;
  } catch {} finally {
    busy = el('store').disabled = el('clear').disabled = false;
    await refresh();
    if (!ok) alert('Transfer unconfirmed. Check the printer files, CFS and queue before retrying.');
  }
};
el('refresh').onclick = refresh;
el('clear').onclick = async () => {
  if (uid) await fetch('/discard/'+uid, {method:'POST',headers});
  await refresh();
};
refresh();
setInterval(()=>{ if(!document.hidden) refresh(); },15000);
document.addEventListener('visibilitychange',()=>{ if (!document.hidden) refresh(); });
