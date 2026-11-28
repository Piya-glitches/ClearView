# ClearView frontend

React + Vite. Onboarding (whiteboard-style guided flow) and a calm dashboard (Today, Operations, Ask ClearView, Decisions). Runs on synthetic polymer-packaging demo data in `src/data.js`.

```
npm install
npm run dev      # http://localhost:5173
npm run build
```

Onboarding answers are kept in localStorage; "Restart setup" in the sidebar clears them.
Backend hooks (file parsing, local LLM chat, external feed) are not wired yet. Demo data is in `src/data.js`; the stub chat replies are in `Ask` (`src/Dashboard.jsx`).
