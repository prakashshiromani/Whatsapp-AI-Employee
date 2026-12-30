// Customer phone dikhane ka ek hi format: +91 7309772423
// Call/WhatsApp link asal digits hi use karte hain, ye sirf display hai.
export function formatPhone(raw?: string | null): string {
  const d = (raw ?? '').replace(/\D/g, '');
  if (!d) return '—';
  if (d.length === 12 && d.startsWith('91')) return `+91 ${d.slice(2)}`;
  if (d.length === 10) return `+91 ${d}`;
  if (d.length > 10) return `+${d.slice(0, d.length - 10)} ${d.slice(-10)}`;
  return d;
}
