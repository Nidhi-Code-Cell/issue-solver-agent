# Issue Solver web UI

React + TypeScript + Tailwind front end for the Issue Solver API.

```bash
npm install        # needs Node 22.22+ (CI uses 24)
npm run dev        # http://localhost:5173 (the API must be running on http://127.0.0.1:8000)
npm run lint
npm run typecheck
npm test
npm run build
```

Configuration (optional, in `web/.env.local`):

| Variable | Default | Meaning |
| :--- | :--- | :--- |
| `VITE_API_BASE_URL` | `http://127.0.0.1:8000` | Where the API is. It must list this UI's origin in `CORS_ALLOWED_ORIGINS`. |

Layout: `src/api` (typed client, error handling), `src/lib` (status mapping, validation, time),
`src/hooks` (self-refreshing data), `src/components`, `src/pages`. Tests sit next to the code.
