/* Relative orbit choices come from an explicit, metadata-only ASF search. */
(() => {
  const picker = $('asf-stack-relative-orbit');
  const discover = $('asf-orbits-discover');
  const search = $('asf-stack-search');
  const status = $('asf-orbits-status');
  const tr = (uk, en) => window.sarvexT?.(uk, en) ?? uk;
  let filterKey = null, preferredOrbit = null, request = 0;
  const key = () => {
    const filters = JSON.parse(asfStackSearchSignature());
    delete filters.relativeOrbit;
    return JSON.stringify(filters);
  };
  function updateSearch() {
    search.disabled = !filterKey || filterKey !== key() || !picker.value;
  }
  function clearChoices() {
    filterKey = null;
    picker.replaceChildren(new Option(tr('Спочатку визначте орбіти', 'Discover orbits first'), ''));
    picker.disabled = true;
    updateSearch();
  }
  function invalidate() {
    if (filterKey !== null && filterKey !== key()) {
      preferredOrbit = null;
      clearChoices();
      status.textContent = tr('Параметри змінилися. Визначте орбіти знову.', 'Filters changed. Discover orbits again.');
    }
    updateSearch();
  }
  window.sarvexInvalidateOrbitChoices = invalidate;
  window.sarvexRestoreOrbit = value => {
    ++request;
    discover.disabled = false;
    preferredOrbit = /^\d+$/.test(String(value ?? '')) ? String(value) : null;
    clearChoices();
    status.textContent = tr('Після вибору параметрів отримайте список орбіт з каталогу ASF.', 'Discover available orbits from ASF after setting the filters.');
  };
  window.sarvexRequireOrbit = () => {
    if (!filterKey || filterKey !== key() || !picker.value) {
      invalidate();
      throw new Error(tr('Спочатку визначте та оберіть доступну орбіту.', 'Discover and select an available orbit first.'));
    }
  };
  picker.addEventListener('change', updateSearch);
  discover.addEventListener('click', async () => {
    let query;
    try {
      query = asfStackSearchQuery();
      delete query.relative_orbit;
    } catch (error) { status.textContent = error.message; return; }
    const current = key(), id = ++request;
    preferredOrbit = picker.value || preferredOrbit;
    clearChoices();
    discover.disabled = true;
    status.textContent = tr('Запит метаданих ASF…', 'Querying ASF metadata…');
    try {
      const result = await api('/api/asf-stacks/orbits', {query});
      if (id !== request) return;
      if (current !== key()) {
        status.textContent = tr('Параметри змінилися. Визначте орбіти знову.', 'Filters changed. Discover orbits again.');
        return;
      }
      if (!result.catalogue_complete || !result.metadata_valid) {
        status.textContent = tr('Список неповний або метадані некоректні. Зменште період чи область або збільште ліміт і повторіть запит.', 'The list is incomplete or metadata is invalid. Reduce the date range or area, or increase the limit and retry.');
        return;
      }
      const orbits = result.orbits || [];
      if (!orbits.length) {
        status.textContent = tr('За цими параметрами орбіт не знайдено.', 'No orbits match these filters.');
        return;
      }
      picker.replaceChildren(new Option(tr('Оберіть орбіту', 'Select an orbit'), ''));
      for (const orbit of orbits) {
        const directions = orbit.directions.map(d => d === 'ASCENDING' ? tr('висхідна', 'ascending') : tr('низхідна', 'descending')).join(', ');
        const label = `R${String(orbit.relative_orbit).padStart(3, '0')} · ${directions} · ${orbit.acquisition_count} ${tr('знімань', 'acquisitions')}`;
        picker.add(new Option(label, String(orbit.relative_orbit)));
      }
      picker.disabled = false;
      filterKey = current;
      if (preferredOrbit && [...picker.options].some(option => option.value === preferredOrbit)) picker.value = preferredOrbit;
      else if (orbits.length === 1) picker.value = String(orbits[0].relative_orbit);
      preferredOrbit = null;
      status.textContent = tr(`Знайдено орбіт: ${orbits.length}. Кількість знімань наведено за метаданими ASF.`, `Orbits found: ${orbits.length}. Acquisition counts are from ASF metadata.`);
      updateSearch();
      window.sarvexProjectSearchDraftChanged?.();
    } catch (error) {
      if (id === request) status.textContent = error.message;
    } finally {
      if (id === request) discover.disabled = false;
    }
  });
  clearChoices();
})();
