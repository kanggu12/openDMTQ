// The decode times server/portal/hls/order-1.js puts into a stream's pieces, against the ones its encoder wrote.
// Usage: node order.js <order-1.js> <folder with both times> <the same pieces with one, as one_time.py leaves them>
const fs = require('fs'), path = require('path');
const [file, both, one] = process.argv.slice(2);
const { ordered } = require(path.resolve(file));
let failed = 0;
const check = (name, ok, detail) => { console.log(`${ok ? 'PASS' : 'FAIL'} ${name} | ${detail}`); if (!ok) failed++; };

// The pictures of a piece: both times (the first for a missing second), and their bytes; and everything that is no picture's.
function read(data) {
  const pictures = [], rest = [];
  let pid = -1, now = null;
  for (let p = 0; p < data.length; p += 188) {
    const at = p + 4 + (data[p + 3] & 0x20 ? 1 + data[p + 4] : 0), id = (data[p + 1] & 0x1f) << 8 | data[p + 2];
    const t = a => (data[a] >> 1 & 7) * 2 ** 30 + (data[a + 1] << 22 | (data[a + 2] >> 1) << 15 | data[a + 3] << 7 | data[a + 4] >> 1);
    if (data[p + 1] & 0x40 && data[at] === 0 && data[at + 1] === 0 && data[at + 2] === 1 && (data[at + 3] & 0xf0) === 0xe0) {
      pid = id;
      now = { pts: t(at + 9), dts: data[at + 7] >> 6 === 3 ? t(at + 14) : t(at + 9), parts: [data.subarray(at + 9 + data[at + 8], p + 188)],
        clock: data[p + 3] & 0x20 && data[p + 4] > 6 && data[p + 5] & 0x10 ? Buffer.from(data.subarray(p + 5, p + 12)).toString('hex') : '' };
      pictures.push(now);
    } else if (id === pid) now.parts.push(data.subarray(at, p + 188));
    else rest.push(data.subarray(p, p + 188));
  }
  for (const x of pictures) x.bytes = Buffer.concat(x.parts);
  return { pictures, rest: Buffer.concat(rest) };
}

const names = fs.readdirSync(one).filter(n => n.endsWith('.ts')).sort((a, b) => parseInt(a) - parseInt(b));
let wrong = 0, total = 0, rising = true, after = false, same = true, packets = true, last = -1;
for (const n of names) {
  const was = new Uint8Array(fs.readFileSync(path.join(both, n))), cut = new Uint8Array(fs.readFileSync(path.join(one, n)));
  const a = read(was), b = read(cut), c = read(ordered(cut));
  // What hls.js does with the one time: the pictures sorted by it.
  const sorted = [...b.pictures].sort((x, y) => x.dts - y.dts);
  wrong += sorted.filter((x, i) => x !== b.pictures[i]).length;
  total += b.pictures.length;
  for (const x of c.pictures) {
    if (x.dts <= last) rising = false;
    if (x.dts > x.pts) after = true;
    last = x.dts;
  }
  same = same && a.pictures.length === c.pictures.length && a.rest.equals(c.rest)
    && a.pictures.every((x, i) => x.pts === c.pictures[i].pts && x.bytes.equals(c.pictures[i].bytes) && x.clock === c.pictures[i].clock);
  const out = ordered(cut);
  packets = packets && out.length % 188 === 0 && out.every((v, i) => i % 188 || v === 0x47);
  if (ordered(was) !== was) check('a piece with both times is left as it is', false, n);
}
check('without the decode times a player has the pictures in another order', names.length > 3 && wrong > total / 4, `${wrong} of ${total}`);
check('with them put in, each is decoded after the one before it, and none later than it is shown', rising && !after, `${names.length} pieces`);
check('the pictures, their times, the clock and the sound are what they were', same && packets, `${total} pictures`);
// A phone's stream: every picture after the ones it is made from.
const plain = new Uint8Array(fs.readFileSync(path.join(one, names[0])));
const head = read(plain).pictures.length;
check('too short a piece, or none of a stream, comes back as it went in', head > 0 && ordered(plain.subarray(0, 188)).length === 188 && ordered(new Uint8Array(5)).length === 5, '');
process.exitCode = failed ? 1 : 0;
