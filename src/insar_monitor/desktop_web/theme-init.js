'use strict';
(() => {
  const root=document.documentElement;
  let theme='system',language='uk';
  try {
    const selected=localStorage.getItem('sarvex-theme');
    if(['system','dark','light'].includes(selected))theme=selected;
    if(['uk','en'].includes(localStorage.getItem('sarvex-language')))language=localStorage.getItem('sarvex-language');
  } catch { /* Preferences remain optional when browser storage is disabled. */ }
  const dark=()=>window.matchMedia?.('(prefers-color-scheme: dark)').matches??true;
  root.dataset.themeChoice=theme;
  root.dataset.theme=theme==='system'?(dark()?'dark':'light'):theme;
  root.lang=language;
  root.dataset.language=language;
})();
