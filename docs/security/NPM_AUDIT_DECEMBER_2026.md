# npm audit remediation — December 2026

Локальная проверка worktree `C:\ringoo-wt-npm-audit`, ветка `security/npm-audit-remediation`. Production, `.env.production` и контейнеры `/opt/ringo` не изменялись.

## Итог

После Next.js `16.5.3` и точечных обновлений зависимостей:

- `npm audit` — **0** уязвимостей
- `npm audit --omit=dev` — **0** уязвимостей
- `npm audit fix --force` не использовался
- Next.js остаётся на `16.5.3`, React / React DOM — `19.2.3`

## Исходное состояние после Next 16.5.3

Полный audit: 16 (11 moderate, 3 high, 2 critical). Production audit: 6.

Затронутые пакеты: axios, cross-spawn, glob, minimatch, semver, terser, parse5, jsdom, vite, ws, цепочка typescript-eslint.

## Что изменено

Родительские пакеты:

| Пакет | Версия |
|---|---|
| `next` | `16.5.3` |
| `react` / `react-dom` | `19.2.3` |
| `axios` | `1.23.0` |
| `@sentry/nextjs` | `10.78.3` |
| `eslint` | `9.39.5` |
| `eslint-config-next` | `16.5.3` |

`overrides` в `frontend/package.json`:

| Override | Версия |
|---|---|
| `cross-spawn` | `7.1.2` |
| `glob` | `14.0.9` |
| `minimatch@10` | `11.0.31` |
| `parse5` | `8.1.1` |
| `semver@6` | `6.3.2` |
| `semver@7` | `7.8.6` |
| `terser` | `5.51.4` |
| `vite` | `8.3.8` |
| `webpack-bundle-analyzer` → `ws` | `7.5.16` |
| `jsdom` → `ws` | `8.23.4` |

`minimatch@3.1.5`, который использует ESLint, оставлен без изменений. Обновлён только `minimatch@10`.

## Совместимость Node

- Локально: Node `v22.20.0`, npm `10.9.3`
- Docker-образ frontend: `node:20-bookworm-slim`, Node `v20.20.2`
- Next.js `16.5.3` требует Node `>=20.9.0`
- Предупреждение EBADENGINE: `camera-controls@3.1.2` указывает Node `>=22`. Сборка и `/api/health` на Node 20 прошли.

ESLint `9.39.5` сообщает, что линейка 9 больше не поддерживается. ESLint 10 не брали: это major.

## Проверки frontend

- `npm ci`
- unit-тесты: 72 файла, 245 тестов
- `npm run type-check`
- `npm run lint`: 0 ошибок, 133 предупреждения
- `npm run build` на Next `16.5.3`
- Docker-образ `ringoo-frontend:npm-audit-local`: Node `v20.20.2`, Next `16.5.3`, `GET /api/health` → `{"status":"ok","service":"ringoo-frontend"}`
