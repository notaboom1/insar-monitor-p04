# Погоджений frontend: TODO, не готовий другий UI

Погоджений напрям: React / Next.js, інтерактивна карта, AOI, run review, layers/time series.
Джерело: docs/ARCHITECTURE_APPROVED_UK.md, A1/G1; задача TODO.md P2.3.

**Поточний робочий metadata UI** залишається в src/insar_monitor/web/ і відкривається
через FastAPI `/ui/`. Не переносити його до завершення acquisition gate.

Файли src/ нижче містять тільки TODO та `export {}`. Тут немає fake components,
API-відповідей, карт деформацій, React dependencies або вигаданого build toolchain.
`npm run dev` / `npm run build` навмисно завершуються ненульовим кодом із поясненням.

Після окремого дозволу на P2.3 реалізувати погоджений React/Next.js client, визначити
і перевірити dependencies/lockfile та тести. Не обирати замість нього інший framework
і не створювати числову InSAR-логіку у браузері. Чинний CSP/credential boundary зберегти.
