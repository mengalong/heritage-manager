// Use the same near-viewport threshold for gallery tiles and batches.
window.createGalleryLoader=function() {
  const pending=new Map();
  const observer=typeof IntersectionObserver==='function'
    ? new IntersectionObserver(entries=>{
      for (const entry of entries) if (entry.isIntersecting) pending.get(entry.target)?.();
    },{rootMargin:'480px 0px'})
    : null;
  return {
    watch(target,render) {
      const load=()=>{
        if (!pending.delete(target)) return;
        observer?.unobserve(target);
        render();
      };
      pending.set(target,load);
      if (observer) observer.observe(target);
      return load;
    },
    get automatic() { return Boolean(observer); },
    disconnect() {
      observer?.disconnect();
      pending.clear();
    },
  };
};

window.gallerySearchMatcher=function(query) {
  const normalize=value=>String(value ?? '').normalize('NFKC').toLowerCase();
  const terms=normalize(query).trim().split(/\s+/).filter(Boolean);
  if (!terms.length) return null;
  return (...values)=>{
    const text=values.map(normalize).join('\n');
    return terms.every(term=>text.includes(term));
  };
};

window.bindGallerySearch=function(form,input,apply) {
  let composing=false;
  input.addEventListener('compositionstart',()=>{ composing=true; });
  input.addEventListener('compositionend',()=>{
    composing=false;
    requestAnimationFrame(()=>{ if (!composing) apply(); });
  });
  input.addEventListener('input',event=>{
    if (!composing && !event.isComposing) apply();
  });
  input.addEventListener('search',()=>{ if (!composing) apply(); });
  form.addEventListener('submit',event=>{
    event.preventDefault();
    if (!composing) apply(true);
  });
};
