# Підписи на супутниковій карті

На карті Sentinel-2 підписи міст, селищ і сіл малюються окремим шаром. На дрібних масштабах показуються великі міста, на більших додаються менші населені пункти. Підписи розміщуються без перекриття і не перехоплюють події карти. На вуличній карті OpenStreetMap використовуються підписи самої підкладки.

Назви завантажуються з локальних файлів застосунку, без токена та мережевих запитів до сервісу назв. Для супутникових тайлів доступ до мережі залишається потрібним.

## Джерела

- Україна: [КАТОТТГ та координати ua-geo](https://github.com/alexbabintsev/ua-geo/tree/d37d5e967e3bb45255d180ea740e5a6ca90e00cc), файл `data/out/katottg.csv`. Координати зіставлені з OpenStreetMap. Похідна база `places-ua.json` доступна в інтерфейсі для завантаження за посиланням «Дані» та поширюється за [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
- Інші країни: [Natural Earth](https://github.com/nvkelso/natural-earth-vector/tree/ca96624a56bd078437bca8184e78163e5039ad19), файл `geojson/ne_10m_populated_places.geojson`, [умови використання](https://www.naturalearthdata.com/about/terms-of-use/). Покриття невеликих поселень за межами України неповне.

## Відтворення

Завантажте зазначені файли з відповідних комітів. Скрипт перевіряє SHA-256 обох файлів перед генерацією.

```powershell
python scripts/build_place_labels.py --ua katottg.csv --world ne_10m_populated_places.geojson --output src/insar_monitor/desktop_web
```

SHA-256 КАТОТТГ — `0952de2b19b1fed78b041cac415f296c73b663649e1325f0823082c4f7db1024`.
SHA-256 Natural Earth — `9b8e3de09048ef00dfc70357dbb9fa324493f214b5e0ae4daf1aa79a8d10116b`.

Запис містить довготу, широту, українську та англійську назви, мінімальний масштаб і пріоритет. Для українських поселень англомовний режим використовує ту саму українську назву.
