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

window.trackGalleryDirectory=function(jumps,content,destinations,toolbar) {
  let active, clickedAt, frame=0;
  function highlight(jump) {
    if (jump!==active) {
      active?.removeAttribute('aria-current');
      active=jump;
      jump.setAttribute('aria-current','location');
    }
    const item=jump.getBoundingClientRect();
    const list=jumps.getBoundingClientRect();
    if (item.top<list.top) jumps.scrollTop+=item.top-list.top;
    else if (item.bottom>list.bottom) jumps.scrollTop+=item.bottom-list.bottom;
  }
  function update() {
    frame=0;
    if (!content.getClientRects().length) return;
    if (clickedAt===window.scrollY) {
      highlight(active);
      return;
    }
    clickedAt=undefined;
    const gutter=parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0;
    let first=0, last=destinations.length-1;
    const atEnd=window.scrollY>0 && window.scrollY+innerHeight>=document.documentElement.scrollHeight-1;
    if (atEnd) first=last;
    while (first<last) {
      const middle=Math.ceil((first+last)/2);
      if (destinations[middle].target().getBoundingClientRect().top<=gutter+24) first=middle;
      else last=middle-1;
    }
    highlight(destinations[first].jump);
  }
  for (const {jump,reveal} of destinations) jump.onclick=event=>{
    reveal(event).scrollIntoView({block:'start'});
    clickedAt=window.scrollY;
    highlight(jump);
  };
  function schedule() {
    if (!frame) frame=requestAnimationFrame(update);
  }
  window.addEventListener('scroll',schedule,{passive:true});
  const resize=new ResizeObserver(schedule);
  resize.observe(content);
  resize.observe(toolbar);
  resize.observe(jumps);
  schedule();
  return ()=>{
    cancelAnimationFrame(frame);
    resize.disconnect();
    window.removeEventListener('scroll',schedule);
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
