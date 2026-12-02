// Serves a one-event calendar file built from the query string, so iPhone Safari shows its own
// "Add to Calendar" sheet: a file made in the page (blob) only downloads. Nothing is stored.
const clip = (v, n) => String(v || '').slice(0, n);
const esc = t => t.replace(/[\;,]/g, m => '\\' + m).replace(/\r?\n/g, '\\n');
const stamp = d => d.toISOString().replace(/[-:]/g, '').replace(/\.\d+/, '');

module.exports = (req, res) => {
  const q = req.query || {};
  const end = new Date(Number(q.e));
  if (!Number.isFinite(end.getTime())) { res.status(400).send('bad time'); return; }
  const start = new Date(end.getTime() - 30 * 60000);
  const url = /^https:\/\/[a-z0-9.-]+\/[^\s]*$/i.test(q.u || '') ? clip(q.u, 300) : 'https://mapa.ballbox.app/';
  const ics = [
    'BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//mapa.ballbox.app//estacione//ES', 'METHOD:PUBLISH', 'BEGIN:VEVENT',
    `UID:${clip(q.id, 40).replace(/[^0-9a-z]/gi, '') || Date.now()}@mapa.ballbox.app`,
    `DTSTAMP:${stamp(new Date())}`, `DTSTART:${stamp(start)}`, `DTEND:${stamp(end)}`,
    `SUMMARY:${esc(clip(q.t, 120) || 'Mover el auto')}`,
    `DESCRIPTION:${esc(clip(q.d, 400))} ${url}`, `URL:${url}`,
    'BEGIN:VALARM', 'ACTION:DISPLAY', 'DESCRIPTION:Mover el auto', 'TRIGGER:PT0M', 'END:VALARM',
    'END:VEVENT', 'END:VCALENDAR', ''].join('\r\n');
  res.setHeader('Content-Type', 'text/calendar; charset=utf-8');
  res.setHeader('Content-Disposition', 'inline; filename="mover-el-auto.ics"');
  res.setHeader('Cache-Control', 'no-store');
  res.status(200).send(ics);
};
