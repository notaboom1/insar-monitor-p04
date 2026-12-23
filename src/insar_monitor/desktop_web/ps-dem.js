/* Local PS height post-analysis. The source must contain absolute heights. */
'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const tr = (uk, en) => window.sarvexT?.(uk, en) || uk;
  async function api(path, body) {
    const response = await fetch(path, body === undefined ? {} : {
      method: 'POST', headers: {'Content-Type': 'application/json', 'X-Insar-Request': '1'},
      body: JSON.stringify(body)
    });
    const value = await response.json();
    if (!response.ok) throw Error(typeof value.detail === 'string' ? value.detail : response.statusText);
    return value;
  }
  const dialog = $('ps-dem-dialog'), message = $('ps-dem-message');
  const importButton = document.createElement('button');
  importButton.id = 'viewer-import-open';
  importButton.type = 'button';
  importButton.className = 'secondary';
  importButton.textContent = tr('Імпорт продуктів', 'Import products');
  $('ps-dem-open').after(importButton);
  const importDialog = $('viewer-import-dialog');
  $('viewer-import-open').onclick = () => {
    $('viewer-import-message').textContent = '';
    $('viewer-import-link').hidden = true;
    importDialog.showModal();
  };
  $('viewer-import-close').onclick = () => importDialog.close();
  $('viewer-import-browse').onclick = () => window.sarvexBrowseFile?.(path => {
    $('viewer-import-path').value = path;
  });
  $('viewer-import-form').onsubmit = async event => {
    event.preventDefault();
    const button = $('viewer-import-submit');
    button.disabled = true;
    $('viewer-import-link').hidden = true;
    try {
      const result = await api('/api/result-viewer/import', {manifest: $('viewer-import-path').value.trim()});
      $('viewer-import-message').textContent = tr('Імпорт завершено', 'Import complete');
      $('viewer-import-link').href = result.url;
      $('viewer-import-link').hidden = false;
    } catch (error) { $('viewer-import-message').textContent = error.message; }
    finally { button.disabled = false; }
  };
  async function refresh() {
    const project = window.sarvexActiveProjectId;
    const data = await api('/api/ps-dem/jobs' + (project ? '?project_id=' + encodeURIComponent(project) : ''));
    const list = $('ps-dem-jobs');
    list.replaceChildren();
    for (const job of data.jobs) {
      const row = document.createElement('div');
      row.className = 'acquisition';
      const label = document.createElement('p');
      label.textContent = job.created_utc + ' · ' + job.state + ' · ' + job.id.slice(0, 8);
      row.append(label);
      if (job.state === 'COMPLETED') {
        const button = document.createElement('button');
        button.type = 'button'; button.className = 'secondary';
        button.textContent = tr('Переглянути', 'View');
        button.onclick = async () => {
          button.disabled = true;
          try {
            const result = await api('/api/ps-dem/' + job.id + '/viewer', {});
            const link = document.createElement('a');
            link.className = 'secondary'; link.href = result.url;
            link.target = '_blank'; link.rel = 'noopener';
            link.textContent = tr('Відкрити переглядач', 'Open viewer');
            row.append(link);
            button.remove();
          } catch (error) { message.textContent = error.message; button.disabled = false; }
        };
        row.append(button);
      }
      list.append(row);
    }
    if (!data.jobs.length) list.textContent = tr('Задач DEM поки немає.', 'No DEM jobs yet.');
  }
  $('ps-dem-open').onclick = async () => {
    message.textContent = '';
    dialog.showModal();
    try { await refresh(); } catch (error) { message.textContent = error.message; }
  };
  $('ps-dem-close').onclick = () => dialog.close();
  $('ps-dem-refresh').onclick = () => refresh().catch(error => { message.textContent = error.message; });
  $('ps-dem-browse').onclick = () => window.sarvexBrowseFile?.(path => { $('ps-dem-input').value = path; });
  $('ps-dem-form').onsubmit = async event => {
    event.preventDefault();
    const value = id => $(id).value.trim();
    const source = {source_id: value('ps-dem-source'), crs: value('ps-dem-crs'),
      vertical_reference: value('ps-dem-vertical')};
    if (value('ps-dem-ground')) source.ground_selection = value('ps-dem-ground');
    const config = {mode: value('ps-dem-mode'), cell_size_m: Number(value('ps-dem-cell')),
      min_coherence: Number(value('ps-dem-coherence')), interpolation: value('ps-dem-method'),
      max_distance_m: Number(value('ps-dem-distance')), max_edge_m: Number(value('ps-dem-edge'))};
    if (value('ps-dem-output-crs')) config.output_crs = value('ps-dem-output-crs');
    $('ps-dem-submit').disabled = true;
    try {
      const body = {input: value('ps-dem-input'), source, config};
      if (window.sarvexActiveProjectId) body.project_id = window.sarvexActiveProjectId;
      const job = await api('/api/ps-dem', body);
      message.textContent = tr('Задачу додано до черги', 'Job queued') + ' · ' + job.id.slice(0, 8);
      await refresh();
    } catch (error) { message.textContent = error.message; }
    finally { $('ps-dem-submit').disabled = false; }
  };
})();
