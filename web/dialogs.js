(() => {
  function dismiss(dialog) {
    if (!dialog?.open) return;
    if (typeof dialog.requestClose==='function') dialog.requestClose();
    else if (dialog.dispatchEvent(new Event('cancel',{cancelable:true}))) dialog.close();
  }

  function isBackdrop(event) {
    const dialog=event.target;
    if (!(dialog instanceof HTMLDialogElement) || !dialog.matches('[open][data-dismiss-backdrop]')) return false;
    const {left,right,top,bottom}=dialog.getBoundingClientRect();
    return event.clientX<left || event.clientX>=right || event.clientY<top || event.clientY>=bottom;
  }

  let pressedBackdrop=null;
  document.addEventListener('pointerdown',event=>{
    pressedBackdrop=event.button===0 && isBackdrop(event) ? event.target : null;
  });
  document.addEventListener('pointercancel',()=>{pressedBackdrop=null;});
  document.addEventListener('click',event=>{
    const backdrop=pressedBackdrop;
    pressedBackdrop=null;
    const close=event.target.closest('button[data-close]');
    if (close) dismiss(close.closest('dialog'));
    else if (backdrop===event.target && isBackdrop(event)) dismiss(backdrop);
  });
})();
