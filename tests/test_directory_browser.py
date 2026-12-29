"""Exercise parent-directory navigation with the actual Desktop browser code."""
import os
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / 'src/insar_monitor/desktop_web'


def test_back_goes_to_parent_not_navigation_history():
    playwright = pytest.importorskip('playwright.sync_api')
    with playwright.sync_playwright() as p:
        executable = os.getenv('SARVEX_TEST_CHROMIUM') or p.chromium.executable_path
        if not Path(executable).is_file():
            pytest.skip('Install Playwright Chromium')
        browser = p.chromium.launch(executable_path=executable, headless=True)
        page = browser.new_page()
        page.set_content('''<input id="directory"><button id="parent-directory">Назад</button>
          <div id="file-list"></div><select id="drives"></select>
          <button id="select-directory" hidden></button>''')
        page.add_script_tag(content='''
          const $=id=>document.getElementById(id), state={directory:''};
          let browserProjectMode=true, directoryRequest=0, directoryEdit=0;
          const element=(tag,text)=>{const e=document.createElement(tag);e.textContent=text??'';return e};
          const button=(text,action)=>{const e=element('button',text);e.onclick=action;return e};
          const message=()=>{};
          const api=async url=>{
            const path=new URL(url,'http://local').searchParams.get('directory');
            const parents={'E:/':'E:/','E:/sarvex':'E:/','E:/sarvex/a':'E:/sarvex','E:/sarvex/b':'E:/sarvex'};
            const children={'E:/':['E:/sarvex'],'E:/sarvex':['E:/sarvex/a','E:/sarvex/b']};
            return {directory:path,parent:parents[path],drives:['E:/'],entries:(children[path]||[]).map(x=>
              ({path:x,name:x.split('/').pop(),directory:true,is_project:false}))};
          };
        ''')
        source = (WEB / 'app.js').read_text(encoding='utf-8')
        page.add_script_tag(content=source[source.index('async function openDirectory'):source.index("$('choose-input')")])
        page.evaluate("openDirectory('E:/sarvex/a')")
        page.evaluate("openDirectory('E:/sarvex/b')")
        page.locator('#parent-directory').click()
        page.wait_for_function("document.getElementById('directory').value==='E:/sarvex'")
        assert page.locator('#directory').input_value() == 'E:/sarvex'
        page.locator('#parent-directory').click()
        page.wait_for_function("document.getElementById('directory').value==='E:/'")
        assert page.locator('#directory').input_value() == 'E:/'
        assert page.locator('#parent-directory').is_disabled()
        browser.close()
