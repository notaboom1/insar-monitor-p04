'use strict';
(() => {
  // Only EOxCloudless 2025 is used for satellite imagery.
  window.sarvexImagery = {
    getSource: () => 'eox-2025',
    maxZoom: () => 14,
    tileAvailable: () => true,
    referrerPolicy: () => 'no-referrer',
    tileUrl: (z, y, x) => '/api/basemap/tile/2025/' + z + '/' + y + '/' + x,
    credit(element) {
      const link = document.createElement('a');
      link.href = 'https://cloudless.eox.at/';
      link.textContent = 'EOxCloudless';
      const provider = document.createElement('a');
      provider.href = 'https://eox.at/';
      provider.textContent = 'EOX IT Services GmbH';
      for (const item of [link, provider]) { item.target = '_blank'; item.rel = 'noreferrer'; }
      element.replaceChildren(link, ' by ', provider, ' (Contains modified Copernicus Sentinel data 2025)');
    },
    renderLabels() { /* Street labels are provided by the OSM basemap. */ }
  };
})();
