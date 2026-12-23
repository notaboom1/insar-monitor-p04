'use strict';
(() => {
  const root=document.documentElement;
  let theme='dark',language='uk';
  try {
    const selected=localStorage.getItem('sarvex-theme');
    if(selected==='system'){
      theme='light';
      localStorage.setItem('sarvex-theme','light');
    }else if(['dark','light'].includes(selected))theme=selected;
    if(['uk','en'].includes(localStorage.getItem('sarvex-language')))language=localStorage.getItem('sarvex-language');
  } catch { /* Preferences remain optional when browser storage is disabled. */ }
  root.dataset.themeChoice=theme;
  root.dataset.theme=theme;
  root.lang=language;
  root.dataset.language=language;
})();
