// Serves a one-event calendar file built from the query string, so iPhone Safari shows its own
// "Add to Calendar" sheet: a file made in the page (blob) only downloads. Nothing is stored.
const clip = (v, n) => String(v || '').slice(0, n);
// text values: no control characters (a raw line break would start a new calendar field), escaped per RFC 5545
const esc = t => t.replace(/\r\n?|\n/g, ' ').replace(/[\x00-\x1f\x7f]/g, '').replace(/[\\;,]/g, m => '\\' + m);
// lines longer than 75 bytes continue on the next line after a space
const fold = l => { const out = []; let cur = '', n = 0; for (const ch of l) { const b = Buffer.byteLength(ch); if (n + b > 74) { out.push(cur); cur = ' '; n = 1; } cur += ch; n += b; } out.push(cur); return out.join('\r\n'); };
const stamp = d => d.toISOString().replace(/[-:]/g, '').replace(/\.\d+/, '');

module.exports = (req, res) => {
  const q = req.query || {};
  const end = new Date(Number(q.e));
  if (!Number.isFinite(end.getTime())) { res.status(400).send('bad time'); return; }
  const start = new Date(end.getTime() - 30 * 60000);
  // the link and the title always point back to this map: the endpoint cannot be used to serve someone else's event
  let url = 'https://mapa.ballbox.app/';
  try { const u = new URL(clip(q.u, 300)); if (u.protocol === 'https:' && u.host === req.headers.host) url = u.href; } catch (e) {}
  const t = esc(clip(q.t, 120)), title = t.startsWith('Mover el auto') ? t : `Mover el auto${t ? ': ' + t : ''}`;
  const ics = [
    'BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//mapa.ballbox.app//estacione//ES', 'METHOD:PUBLISH', 'BEGIN:VEVENT',
    `UID:${clip(q.id, 40).replace(/[^0-9a-z]/gi, '') || Date.now()}@mapa.ballbox.app`,
    `DTSTAMP:${stamp(new Date())}`, `DTSTART:${stamp(start)}`, `DTEND:${stamp(end)}`,
    `SUMMARY:${title}`,
    `DESCRIPTION:${esc(clip(q.d, 200))} ${esc(url)}`, `URL:${url.replace(/[\x00-\x20\x7f]/g, '')}`,
    'BEGIN:VALARM', 'ACTION:DISPLAY', 'DESCRIPTION:Mover el auto', 'TRIGGER:PT0M', 'END:VALARM',
    'END:VEVENT', 'END:VCALENDAR'].map(fold).join('\r\n') + '\r\n';
  res.setHeader('Content-Type', 'text/calendar; charset=utf-8');
  res.setHeader('Content-Disposition', 'inline; filename="mover-el-auto.ics"');
  res.setHeader('Cache-Control', 'no-store');
  res.status(200).send(ics);
};
