# Реєстр зовнішніх джерел

Перевірено через відкриті офіційні документи / репозиторії 7 жовтня 2026 року. Ця дата означає перевірку документації, а не виконання мережевих інтеграцій чи InSAR-обробки. Посилання на `main` / `latest` можуть змінюватись. Для валідованого релізу необхідно зафіксувати commit SHA, образи за digest і сумісний набір залежностей.

| ID | Первинне джерело | Що підтверджує |
|---|---|---|
| S01 | https://sentinel1-burst-documentation.asf.alaska.edu/ | Реальний ASF Burst Extractor, формати, параметри URL, 202/307, авторизація |
| S02 | https://docs.asf.alaska.edu/api/keywords/ | Параметри каталогу ASF, SLC-BURST, fullBurstID, relativeOrbit |
| S03 | https://docs.asf.alaska.edu/asf_search/BestPractices/ | ASF SDK, search_generator, groupID, additionalUrls, .netrc |
| S04 | https://github.com/ASFHyP3/burst2safe | Відновлення SAFE з bursts, перелік сумісності, команди, обмеження |
| S05 | https://github.com/ASFHyP3/burst2safe/blob/main/src/burst2safe/burst2safe.py | Реальні аргументи burst2safe, зокрема --output-dir |
| S06 | https://documentation.dataspace.copernicus.eu/APIs/Sentinel-1%20SLC%20Burst.html | Каталог CDSE Bursts, complex SLC, можливості subset |
| S07 | https://documentation.dataspace.copernicus.eu/notebook-samples/geo/bursts_processing_on_demand.html | CDSE on-demand POST для burst UUID |
| S08 | https://hyp3-docs.asf.alaska.edu/guides/burst_insar_product_guide/ | HyP3 INSAR_ISCE_MULTI_BURST, вхідні bursts, обмеження |
| S09 | https://hyp3-docs.asf.alaska.edu/using/api/ | HyP3 POST /jobs та структура job_parameters |
| S10 | https://hyp3-docs.asf.alaska.edu/using/ | Публічність HyP3 jobs/results та обмежений строк зберігання |
| S11 | https://github.com/isce-framework/isce2 | ISCE2, залежності, ліцензійні та експлуатаційні застереження |
| S12 | https://github.com/isce-framework/isce2/blob/main/contrib/stack/topsStack/README.md | SLC/IFG workflows, NESD, run-файли, орбіти та DEM |
| S13 | https://github.com/isce-framework/isce2/blob/main/contrib/timeseries/prepStackToStaMPS/bin/make_single_reference_stack_isce | Міст у StaMPS: реалізований slc_stack; slc_stack_burst містить незавершену гілку |
| S14 | https://github.com/isce-framework/isce2-docs/blob/master/StackToStaMPS_Manual/Manual.tex | Формат input_file, призначення і статус contrib-мосту |
| S15 | https://github.com/dbekaert/StaMPS | Класичний PS/SB, MATLAB/C++, GPL-3.0 |
| S16 | https://github.com/dbekaert/StaMPS/blob/master/matlab/stamps.m | Фактична послідовність обчислювальних кроків StaMPS |
| S17 | https://mintpy.readthedocs.io/en/latest/ | Вхідні unwrapped IFG та time-series processing, не raw SLC processor |
| S18 | https://mintpy.readthedocs.io/en/latest/FAQs/ | Одиниці, знаки LOS і вимоги до узгоджених растрів |
| S19 | https://github.com/insarlab/MintPy/blob/main/src/mintpy/asc_desc2horz_vert.py | Геометричне розкладання, обробка кутів і растрової геометрії |
| S20 | https://github.com/insarlab/MintPy/blob/main/src/mintpy/defaults/smallbaselineApp.cfg | Налаштування корекцій, інверсії та контролю якості |
| S21 | https://github.com/isce-framework/isce3 | Модульна ISCE3, CPU/CUDA, окрема архітектура |
| S22 | https://github.com/isce-framework/dolphin | Phase linking PS/DS, вхід coregistered SLC, CPU/GPU |
| S23 | https://step.esa.int/main/wp-content/help/versions/13.0.0/snap-toolboxes/org.esa.s1tbx.s1tbx.op.insar.ui/operators/StaMPSExportOp.html | Реальний SNAP StaMPS Export та вимоги TOPS deburst |
| S24 | https://github.com/gmtsar/gmtsar | GMTSAR як альтернативний InSAR processor |
| S25 | https://github.com/GeoscienceAustralia/PyRate | PyRate, unwrapped IFG workflow; репозиторій позначений archived |
| S26 | https://research.tudelft.nl/en/publications/insar-datum-connection-using-gnss-augmented-radar-transponders/ | Відносність InSAR datum і зовнішня GNSS-прив'язка |
| S27 | https://research.tudelft.nl/en/publications/on-the-treatment-of-the-reference-image-for-insar-parameter-estim/ | Просторова/часова прив'язка та коваріації |
| S28 | https://agupubs.onlinelibrary.wiley.com/doi/10.1002/2015JB012419 | Атмосферні похибки та просторово-часова невизначеність |
| S29 | https://www.mdpi.com/2072-4292/13/23/4800 | A/D, порівняння з наземними вимірюваннями, обмеження інтерпретації |
| S30 | https://documentation.dataspace.copernicus.eu/Data/SentinelMissions/Sentinel1.html | SLC як complex I/Q на radar grid; відмінність від GRD |
| S31 | https://pypi.org/project/asf-search/ | Версія ASF SDK 14.0.3 для запланованої мережевої перевірки |
| S32 | https://pypi.org/project/burst2safe/ | Версія burst2safe 2.0.3 для запланованої перевірки завантаження |

Числові policy thresholds, оцінки ресурсів і структура власних сервісів у цьому проєкті є запропонованими інженерними рішеннями. Вони не є опублікованими нормативами точності або результатами benchmark.
