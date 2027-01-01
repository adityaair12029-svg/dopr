import express from 'express';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const app = express();
const PORT = Number(process.env.PORT) || 3000;
const HOST = '0.0.0.0';
const docsDir = path.join(__dirname, 'docs');

app.disable('x-powered-by');

app.get('/api/health', (_req, res) => {
  res.json({ ok: true });
});

app.use(
  express.static(docsDir, {
    extensions: ['html'],
    dotfiles: 'ignore',
    redirect: true,
  }),
);

app.use((_req, res) => {
  res.status(404).sendFile(path.join(docsDir, '404.html'));
});

app.listen(PORT, HOST, () => {
  console.log(`Freefall web server listening on http://${HOST}:${PORT}`);
});
